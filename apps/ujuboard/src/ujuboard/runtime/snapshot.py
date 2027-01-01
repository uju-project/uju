"""모델 폴더를 사용자 캐시에 복사하고 색인과 좌표를 만듭니다. 이 폴더를 모델 사본이라고 부릅니다.

보드는 모델 폴더 대신 사본을 엽니다.

- 색인, 좌표, 계산이 같은 코드를 씁니다. 보드가 열려 있는 동안 모델 폴더의 파일이 바뀌어도 코드가 섞이지 않습니다.
- 네트워크 폴더의 모듈을 import 하면 느리고, 중간에 네트워크가 끊기면 실패합니다.
- 발행한 모델 폴더는 바꾸지 않으므로 색인과 좌표를 모델 폴더에 쓸 수 없습니다.

사본의 이름은 `<패키지>-<버전>-<지문 8자>` 입니다. 지문은 소스의 다이제스트, 색인에 영향을 주는 설정, uju 의 버전으로
만듭니다. 같은 이름의 사본이 있으면 다시 만들지 않습니다. 임시 폴더에서 다 만든 뒤 이름을 바꾸므로 만들다 만 사본을 열지
않습니다.
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from uju import __version__ as UJU_VERSION
from uju import config as uju_config
from uju import publish
from uju.build import layout as buildlayout
from uju.build.target import resolve_model_source, resolve_products
from uju.modelpackage import (
    Sources,
    detect_model_packages,
    hash_sources,
    model_copy_ignore,
    model_version_literal,
    sources_digest,
)

from .. import settings as board_settings
from ..errors import BoardError

if TYPE_CHECKING:
    from uju.analysis.analyzer import ModelAnalyzer

#: 사본을 다 만든 뒤 마지막에 쓰는 파일입니다. 이 파일이 있으면 완성한 사본입니다.
MARKER_NAME = "snapshot.json"
#: 사본의 형식 번호입니다. 다르면 다시 만듭니다.
FORMAT = 3
#: 지금 연 사본 말고 남겨 두는 사본의 수입니다.
KEEP_RECENT = 5
#: 이 시간(초)이 지난 임시 폴더는 만들다 실패하고 남은 것으로 봅니다.
_STALE_STAGING_SECONDS = 24 * 3600


@dataclass(frozen=True)
class ModelSnapshot:
    """보드가 연 모델입니다."""

    #: 사용자가 정한 모델 폴더입니다. 모델 패키지가 있는 폴더입니다.
    model_dir: Path
    package: str
    #: 발행 명세의 버전이거나 패키지의 `__version__` 입니다. 둘 다 없으면 `None` 입니다.
    version: str | None
    #: 모델 소스의 다이제스트입니다.
    digest: str
    #: 사본 폴더입니다. 모델 패키지와 `index/`, `board/` 가 있습니다.
    folder: Path
    #: 사본을 새로 만들었을 때 색인을 만든 분석기입니다. 있던 사본이면 비어 있습니다. 임시 폴더에서 import 한 모델의
    #: 분석기이므로 계산에는 쓰지 않고, 같은 모델을 다시 분석할 때 결과만 다시 씁니다.
    analyzers: Sequence[ModelAnalyzer] = field(default=(), compare=False, repr=False)


# =============================================================================
# 모델 폴더
# =============================================================================
def resolve_model_folder() -> Path:
    """열 모델 폴더입니다. `uju` 와 같이 `--model`, `uju.toml` 의 `[model] path`, 작업 폴더의 모델 패키지 순서로
    찾습니다.

    없으면 `BoardError` 입니다.
    """
    found = resolve_model_source()
    if found is None:
        raise BoardError(
            f"There is no model to open: no --model, no [model] path in {uju_config.config_path()}, and no model "
            "package under the work folder.\n"
            "  → Pass the parent folder of the model package, as in `ujuboard --model <model folder>`."
        )
    folder, _source = found
    if not folder.is_dir():
        raise BoardError(f"Model folder not found: {folder}")
    return folder.resolve()


def _find_package(model_dir: Path) -> Path:
    """모델 폴더에 있는 모델 패키지의 폴더입니다. 없거나 여럿이거나 빌드 폴더이면 `BoardError` 입니다."""
    if not model_dir.is_dir():
        raise BoardError(f"Model folder not found: {model_dir}")
    if buildlayout.looks_like_build_dir(model_dir):
        raise BoardError(
            f"This is a build folder: {model_dir}\n  → Pass the folder that holds the model package (the package's "
            f"parent)."
        )
    names = detect_model_packages(model_dir)
    if not names:
        raise BoardError(
            f"Model package not found: {model_dir}\n"
            "  → A package that exports `Model` must be **directly under** that folder. Pass the parent of the "
            "package folder, not the package folder."
        )
    if len(names) > 1:
        raise BoardError(
            f"More than one model package: {model_dir}: {', '.join(names)}\n  → Split them into separate folders."
        )
    return model_dir / names[0]


def is_outdated(model: ModelSnapshot) -> bool:
    """사본을 만든 뒤 모델 폴더의 소스가 바뀌었는지 확인합니다."""
    return sources_digest(hash_sources(model.model_dir / model.package)) != model.digest


# =============================================================================
# 사본 만들기
# =============================================================================
def prepare(
    model_dir: Path,
    *,
    run_inputs: Mapping[str, Any] | None = None,
    previous: ModelSnapshot | None = None,
    reuse: Sequence[ModelAnalyzer] = (),
    check_model: Callable[[type, Sequence[str]], None] | None = None,
    on_build: Callable[[Path], None] | None = None,
) -> ModelSnapshot:
    """모델 폴더의 사본을 준비합니다. 모델 코드의 예외는 그대로 발생시킵니다.

    `run_inputs` 는 보드의 실행 입력입니다. 그 `num_scenarios` 와 `axes` 로 모델을 import 하고, 생략하면 `uju.toml` 의
    값을 씁니다. 모델 코드를 고친 뒤에는 앞의 사본(`previous`)과 분석기(`reuse`)를 주어 소스가 같은 정의의 분석과 좌표를
    다시 씁니다.

    `check_model` 은 사본을 새로 만들 때 모델 클래스와 색인할 상품으로 부르고, `on_build` 는 만들기 전에 사본의 폴더로
    부릅니다.
    """
    model_dir = Path(model_dir).resolve()
    package_dir = _find_package(model_dir) if previous is None else model_dir / previous.package
    if not package_dir.is_dir():
        # 보드를 연 뒤 패키지의 이름을 바꾸었습니다.
        package_dir = _find_package(model_dir)
    sources = hash_sources(package_dir)
    version = _version(model_dir, package_dir, sources)
    digest = sources_digest(sources)
    settings = _index_settings(run_inputs)
    entry = board_settings.cache_root() / _entry_name(package_dir.name, version, digest, settings)
    analyzers: Sequence[ModelAnalyzer] = ()
    if not _is_complete(entry):
        from ..graph.placement import write_positions

        if on_build is not None:
            on_build(entry)
        with _staged(entry) as staging:
            shutil.copytree(package_dir, staging / package_dir.name, ignore=model_copy_ignore)
            if previous is not None:
                _copy_bytecode(previous.folder, staging)
            analyzers = _write_index(staging, package_dir.name, settings, reuse, check_model)
            write_positions(staging, previous.folder if previous is not None else None)
            _write_marker(staging, model_dir, digest, settings)
    with contextlib.suppress(OSError):
        (entry / MARKER_NAME).touch()
    prune(entry.parent, keep=entry)
    return ModelSnapshot(model_dir, package_dir.name, version, digest, entry, analyzers)


def _version(model_dir: Path, package_dir: Path, sources: Sources) -> str | None:
    """모델의 버전입니다. 발행한 폴더의 파일이 발행 명세와 다르면 `BoardError` 입니다."""
    try:
        publication = publish.verify(model_dir, package_dir, sources)
    except publish.PublishError as error:
        raise BoardError(str(error)) from None
    if publication is not None:
        return publication.version
    try:
        return model_version_literal(package_dir)
    except SyntaxError as error:
        # 파일 이름 없이 파싱하므로 「문제」가 틀린 줄을 가리키도록 이름을 채웁니다.
        error.filename = str(package_dir / "__init__.py")
        raise


def _index_settings(run_inputs: Mapping[str, Any] | None) -> dict[str, Any]:
    """색인의 내용에 영향을 주는 설정입니다."""
    if run_inputs is None:
        run_inputs = {"num_scenarios": uju_config.get_settings().run_num_scenarios, "axes": uju_config.run_axes()}
    return {
        "products": list(resolve_products()),
        "num_scenarios": run_inputs.get("num_scenarios"),
        "axes": dict(run_inputs.get("axes") or {}),
    }


def _entry_name(package: str, version: str | None, digest: str, settings: Mapping[str, Any]) -> str:
    material = json.dumps({"digest": digest, "uju": UJU_VERSION, **settings}, sort_keys=True, ensure_ascii=False)
    fingerprint = hashlib.sha256(material.encode("utf-8")).hexdigest()[:8]
    label = re.sub(r"[^\w.]+", "_", version) if version else "nover"
    return f"{package}-{label}-{fingerprint}"


def _is_complete(entry: Path) -> bool:
    try:
        return json.loads((entry / MARKER_NAME).read_text(encoding="utf-8"))["format"] == FORMAT
    except (OSError, ValueError, LookupError, TypeError):
        return False


@contextlib.contextmanager
def _staged(entry: Path) -> Iterator[Path]:
    """임시 폴더를 만들어 주고, 블록이 끝나면 `entry` 로 이름을 바꿉니다. 실패하면 지웁니다."""
    shutil.rmtree(entry, ignore_errors=True)
    staging = entry.with_name(f"{entry.name}.tmp-{os.getpid()}")
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    try:
        yield staging
        try:
            staging.replace(entry)
        except OSError:
            # 다른 보드가 같은 사본을 먼저 완성했으면 그 사본을 씁니다.
            if not _is_complete(entry):
                raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _copy_bytecode(before: Path, after: Path) -> None:
    """앞 사본의 `__pycache__` 를 복사합니다. 수정 시각과 크기가 같은 소스는 import 할 때 다시 컴파일하지 않습니다."""
    with contextlib.suppress(OSError):
        for cache in before.rglob("__pycache__"):
            target = after / cache.relative_to(before)
            if target.parent.is_dir():
                shutil.copytree(cache, target, dirs_exist_ok=True)


def _write_index(
    staging: Path,
    package: str,
    settings: Mapping[str, Any],
    reuse: Sequence[ModelAnalyzer],
    check_model: Callable[[type, Sequence[str]], None] | None,
) -> Sequence[ModelAnalyzer]:
    """사본의 모델을 import 해 색인을 만들고, 분석기를 반환합니다."""
    from uju.build import builder

    from . import modelload

    products = settings["products"]
    modelload.apply_import_axes(settings["num_scenarios"], settings["axes"])
    with modelload.without_model(package):
        try:
            model_cls = modelload.load_model(staging, package)
            if check_model is not None:
                check_model(model_cls, products)
            # `builder.index` 가 출력하는 진행 상황은 버립니다.
            with contextlib.redirect_stdout(io.StringIO()):
                return builder.index(model_cls, staging, products, gates=False, reuse=reuse)
        finally:
            # 사본의 이름을 바꾸면 임시 폴더에서 import 한 모듈의 경로가 없어지므로 남기지 않습니다.
            modelload.unload_model(staging, package)


def _write_marker(staging: Path, model_dir: Path, digest: str, settings: Mapping[str, Any]) -> None:
    marker = {"format": FORMAT, "source": str(model_dir), "digest": digest, "uju_version": UJU_VERSION, **settings}
    text = json.dumps(marker, ensure_ascii=False, indent=2, sort_keys=True)
    (staging / MARKER_NAME).write_text(text + "\n", encoding="utf-8")


# =============================================================================
# 오래된 사본 지우기
# =============================================================================
def prune(cache: Path, *, keep: Path) -> list[Path]:
    """오래 쓰지 않은 사본과 만들다 실패한 임시 폴더를 지우고, 지운 폴더를 반환합니다.

    `keep` 말고 마지막으로 연 순서로 `KEEP_RECENT` 개를 남깁니다. 다른 보드가 연 사본을 지워도 그 보드는 이미 import 한
    모듈과 읽은 색인을 씁니다.
    """
    folders = [child for child in cache.iterdir() if child.is_dir() and child != keep]
    staged = [folder for folder in folders if ".tmp-" in folder.name]
    entries = sorted((folder for folder in folders if folder not in staged), key=_last_used, reverse=True)
    stale = [folder for folder in staged if time.time() - _modified(folder) > _STALE_STAGING_SECONDS]
    removed = [*stale, *entries[KEEP_RECENT:]]
    for folder in removed:
        shutil.rmtree(folder, ignore_errors=True)
    return removed


def _last_used(entry: Path) -> float:
    return _modified(entry / MARKER_NAME)


def _modified(path: Path) -> float:
    """수정 시각입니다. 읽을 수 없으면 0 입니다."""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0
