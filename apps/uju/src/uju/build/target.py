"""모델 폴더를 고르고, 그 모델의 빌드를 정하는 키를 만듭니다.

모델 폴더는 다음 순서로 고릅니다. 모든 명령이 같은 순서를 씁니다(:func:`resolve_model_source`).

1. `--model MODEL_DIR`
2. 작업 폴더 `uju.toml` 의 `[model] path`
3. 작업 폴더. 바로 아래에 모델 패키지가 있을 때입니다(`uju init` 이 만드는 구성).

`uju publish` 와 `uju format` 은 `[model] path` 를 보지 않습니다(:func:`resolve_project_source`).

이 모듈은 모델을 임포트하지 않습니다. 파일의 내용과 설정만 읽으므로, 캐시에 빌드가 있으면 `uju run` 은 모델을 열지 않고
시작합니다.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from uju import config, publish
from uju.build.vars import VARS_FROM_EITHER
from uju.modelpackage import Sources, detect_model_packages, hash_sources

from . import cache as buildcache
from . import layout

#: 모델 폴더를 무엇으로 골랐는지 출력할 때 쓰는 이름입니다.
SOURCE_OPTION = "--model"
SOURCE_CONFIG = "[model] path"
SOURCE_WORK_DIR = "found in the work folder"

#: 모델 폴더와 그것을 고른 방법입니다.
ModelSource = tuple[Path, str]


def resolve_model_source(given: str | Path | None = None) -> ModelSource | None:
    """모델 폴더를 고릅니다.

    고를 수 없으면 `None` 입니다. `given` 은 CLI 가 아닌 스크립트가 `--model` 대신 넘기는 폴더입니다.
    """
    return _option_source(given) or _config_source() or _work_dir_source()


def resolve_project_source(given: str | Path | None = None) -> ModelSource | None:
    """고칠 수 있는 모델 소스의 폴더를 고릅니다. 고를 수 없으면 `None` 입니다.

    `[model] path` 는 보통 발행한 버전 폴더를 가리킵니다. 버전 폴더는 바꾸면 안 되므로 여기서는 보지 않습니다.
    """
    return _option_source(given) or _work_dir_source()


def _option_source(given: str | Path | None) -> ModelSource | None:
    if given is not None and str(given).strip():
        return Path(str(given).strip()).expanduser().resolve(), SOURCE_OPTION
    folder = config.model_dir_override()
    return (folder, SOURCE_OPTION) if folder is not None else None


def _config_source() -> ModelSource | None:
    path = config.get_settings().model_path
    return (config.resolve_path(path), SOURCE_CONFIG) if path else None


def _work_dir_source() -> ModelSource | None:
    folder = config.app_root()
    return (folder, SOURCE_WORK_DIR) if detect_model_packages(folder) else None


def package_dir_in(model_root: Path) -> Path:
    """모델 폴더 바로 아래에 있는 모델 패키지의 폴더입니다. 하나로 정할 수 없으면 이유를 출력하고 종료합니다."""
    if not model_root.is_dir():
        raise SystemExit(f"Model folder not found: {model_root}")
    # 빌드 폴더에는 모델 패키지의 사본이 있습니다. 확인하지 않으면 그 사본을 모델로 읽어 다시 빌드합니다.
    if layout.looks_like_build_dir(model_root):
        raise SystemExit(
            f"This is a build folder: {model_root}\n"
            "  → Pass the folder that holds the model package, or use `--build-dir` to run this folder as it is."
        )
    names = detect_model_packages(model_root)
    if not names:
        raise SystemExit(
            f"Model package not found: {model_root}\n"
            "  → A package that exports `Model` must be **directly under** that folder."
        )
    if len(names) > 1:
        raise SystemExit(
            f"More than one model package: {model_root}: {', '.join(names)}\n"
            "  → One work folder holds one model. Split them into separate folders."
        )
    return model_root / names[0]


def verified_sources(model_root: Path) -> tuple[Path, Sources, publish.Publication | None]:
    """모델 패키지의 폴더, 파일마다의 해시, 발행 명세를 반환합니다. 발행하지 않은 폴더면 명세는 `None` 입니다.

    발행한 폴더의 내용이 명세와 다르면 중단합니다. 그대로 실행하면 버전 번호와 다른 모델로 계산합니다.
    """
    package = package_dir_in(model_root)
    sources = hash_sources(package)
    return package, sources, publish.verify(model_root, package, sources)


def resolve_products(given: Iterable[str] = ()) -> tuple[str, ...]:
    """빌드할 상품의 이름입니다. `given` 이 비어 있으면 `[build] products` 를 씁니다.

    이름은 소문자로 바꿉니다. 상품의 이름은 대소문자를 구분하지 않으므로, 바꾸지 않으면 같은 빌드의 지문이 달라집니다.
    순서는 생성물의 상품 순서가 되므로 그대로 둡니다.
    """
    names = [name.strip().lower() for name in given or config.get_settings().build_products]
    return tuple(name for name in names if name)


def build_key(model_root: Path, names: Iterable[str], sources: Sources | None = None) -> buildcache.BuildKey:
    """작업 폴더의 설정으로 이 모델을 실행할 때 필요한 빌드의 키입니다. `names` 는 기록 변수의 이름입니다.

    모델이 선언한 출력 목록(`ModelSpec.outputs`)은 모델을 열어야 알 수 있어 넣지 않습니다. 부르는 쪽이
    :func:`uju.build.cache.known_catalog` 로 찾아 더합니다. `sources` 는 :func:`verified_sources` 가 이미 계산한
    해시입니다.
    """
    package = package_dir_in(model_root)
    return buildcache.BuildKey(
        package=package.name,
        sources=sources if sources is not None else hash_sources(package),
        products=resolve_products(),
        axes=tuple(sorted(config.run_axes().items())),
        num_scenarios=config.run_num_scenarios(),
    ).with_outputs(names)


def bake_document(
    model_root: Path, build_dir: Path, key: buildcache.BuildKey, vars_source: str = VARS_FROM_EITHER
) -> dict[str, object]:
    """하위 빌드(:mod:`uju.cli._bake`)의 stdin 에 쓰는 문서입니다. `vars_source` 는 오류 메시지에만 씁니다."""
    return {
        "model_root": str(model_root),
        "build_dir": str(build_dir),
        "key": key.payload(),
        "vars_source": vars_source,
    }
