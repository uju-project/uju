"""빌드 캐시입니다. 빌드의 결과를 정하는 입력으로 지문을 만들고, 지문이 같은 빌드를 다시 하지 않습니다.

항목은 캐시 루트 아래에 지문을 이름으로 쓰는 폴더이고, 만든 뒤에는 바꾸지 않습니다. 지문이 같으면 생성물도 같으므로 여러
계정과 노드가 항목을 나눠 써도 됩니다.

지문에 들어가는 입력은 :class:`BuildKey` 의 필드입니다. 빌드의 결과에 영향을 주는 값을 빠뜨리면 오래된 빌드로 다른 값을
계산하고, 영향이 없는 값을 넣으면 필요 없는 빌드를 한 번 더 할 뿐입니다. 그래서 확실하지 않으면 넣습니다.
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import hashlib
import json
import os
import re
import shutil
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import uju
from uju import __version__ as UJU_VERSION
from uju import cacheroot, modelpackage
from uju.compiler.toolchain import platform_tag
from uju.fileformat import check_format_version, read_document, write_document
from uju.lanes import DEFAULT_LANES

#: 완성된 항목에 있는 마커입니다. 다른 파일을 모두 쓴 뒤에 쓰므로, 도중에 중단한 빌드의 폴더를 항목으로 읽지 않습니다.
ENTRY_MARKER = "cache.entry.json"

#: 마커의 `format_version` 입니다. 이 버전이 아닌 항목은 지우고 다시 빌드합니다.
ENTRY_FORMAT_VERSION = 1

#: 마커에 적는 모델의 출력 목록(`ModelSpec.outputs`)의 이름입니다.
CATALOG_FIELD = "catalog"

#: 지문의 길이입니다(16진수 문자 수). 폴더 이름이 길면 Windows 의 경로 길이 제한(260자)을 넘기 쉬워 짧게 잡습니다.
FINGERPRINT_LENGTH = 16

#: 완성된 항목의 폴더 이름입니다(지문).
ENTRY_NAME = re.compile(rf"[0-9a-f]{{{FINGERPRINT_LENGTH}}}")

#: 항목을 만드는 임시 폴더의 이름입니다(:func:`_staging_folder`). 프로세스가 도중에 종료되면 남습니다.
STAGING_NAME = re.compile(rf"{ENTRY_NAME.pattern}\.tmp-\d+")

#: 패키지 폴더에 있지만 wheel 에는 넣지 않는 파일입니다(`pyproject.toml` 의 `exclude`). 지문에서도 뺍니다. 넣으면
#: 저장소에서 바로 실행한 uju 와 같은 커밋의 wheel 이 다른 지문을 만들어 서로의 빌드를 쓰지 못합니다.
UNSHIPPED_FILENAMES = frozenset({"AGENTS.md"})


# =============================================================================
# 지문
# =============================================================================
def uju_package_dir() -> Path:
    """uju 패키지의 폴더입니다."""
    return Path(uju.__file__).resolve().parent


def uju_source_files() -> list[tuple[str, Path]]:
    """wheel 에 들어가는 uju 의 파일을 `(상대 경로, 경로)` 로 반환합니다. 어느 운영체제에서나 순서가 같습니다."""
    package_dir = uju_package_dir()
    return sorted(
        (path.relative_to(package_dir).as_posix(), path)
        for path in package_dir.rglob("*")
        if path.is_file()
        and "__pycache__" not in path.parts
        and path.suffix != ".pyc"
        and path.name not in UNSHIPPED_FILENAMES
    )


def files_digest(files: Iterable[tuple[str, Path]]) -> str:
    """파일들의 이름과 내용을 적은 순서대로 해시합니다."""
    digest = hashlib.sha256()
    for name, path in files:
        # 이름과 내용의 경계를 구분합니다. 이어 붙이기만 하면 경계가 다른 파일들이 같은 해시를 만들 수 있습니다.
        digest.update(name.encode("utf-8") + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()[:FINGERPRINT_LENGTH]


@functools.lru_cache(maxsize=1)
def uju_source_digest() -> str:
    """실행 중인 uju 의 소스 전체를 해시합니다.

    버전은 릴리스할 때만 올리므로 버전만 비교하면 그 사이에 바뀐 컴파일러로 만든 빌드를 구분하지 못합니다.
    """
    return files_digest(uju_source_files())


@dataclass(frozen=True)
class BuildKey:
    """빌드의 결과를 정하는 입력입니다. 값이 같으면 생성물도 같습니다.

    캐시에 항목이 없으면 하위 빌드(:mod:`uju.cli._bake`)가 이 값만으로 빌드합니다. 설정 파일을 다시 읽지 않으므로 지문과
    생성물이 서로 다를 수 없습니다.

    계산 구간(`ModelSpec.calc_origin`, `calc_end`)과 출력 목록은 모델 소스에 있어 `sources` 에 이미 들어 있습니다. 실행
    입력의 구간, 평가 시점, 표 폴더는 빌드에 영향을 주지 않으므로 넣지 않습니다.
    """

    package: str
    #: 모델 패키지의 파일마다 이름과 내용의 해시입니다(:func:`uju.modelpackage.hash_sources`).
    sources: modelpackage.Sources
    products: tuple[str, ...] = ()
    #: 엔진이 계산하는 출력의 이름입니다. 모델의 출력 목록과 실행이 고른 기록 변수를 합친 것입니다. 시점은 실행
    #: 입력입니다.
    outputs: tuple[str, ...] = ()
    #: `[run.axes]` 의 이름과 값입니다. 엔진의 배열 크기가 이 값으로 정해집니다.
    axes: tuple[tuple[str, int], ...] = ()
    #: 전체 시나리오 수입니다. 나눠 실행하는 구간은 실행 입력이라 노드마다 구간이 달라도 같은 빌드를 씁니다.
    num_scenarios: int = DEFAULT_LANES
    platform: str = field(default_factory=platform_tag)
    uju_version: str = UJU_VERSION
    uju_source: str = field(default_factory=uju_source_digest)

    def payload(self) -> dict[str, object]:
        """JSON 으로 쓸 수 있는 값입니다. 마커와 하위 빌드에 넘기는 문서에 씁니다."""
        return {
            "uju_version": self.uju_version,
            "uju_source": self.uju_source,
            "package": self.package,
            "products": list(self.products),
            "outputs": list(self.outputs),
            "axes": [[name, value] for name, value in self.axes],
            "num_scenarios": self.num_scenarios,
            "platform": self.platform,
            "sources": [[name, digest] for name, digest in self.sources],
        }

    @classmethod
    def from_payload(cls, payload: Mapping[str, object]) -> BuildKey:
        """:meth:`payload` 를 다시 읽습니다. 빠진 값이 있으면 `KeyError` 입니다."""
        return cls(
            package=str(payload["package"]),
            sources=tuple((str(name), str(digest)) for name, digest in payload["sources"]),
            products=tuple(str(name) for name in payload["products"]),
            outputs=tuple(str(name) for name in payload["outputs"]),
            axes=tuple((str(name), int(value)) for name, value in payload["axes"]),
            num_scenarios=int(payload["num_scenarios"]),
            platform=str(payload["platform"]),
            uju_version=str(payload["uju_version"]),
            uju_source=str(payload["uju_source"]),
        )

    def with_outputs(self, names: Iterable[str]) -> BuildKey:
        """출력만 바꾼 것을 반환합니다. 이름의 순서는 지문에 영향을 주지 않습니다."""
        return dataclasses.replace(self, outputs=tuple(sorted(set(names))))

    def fingerprint(self) -> str:
        text = json.dumps(self.payload(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:FINGERPRINT_LENGTH]


# =============================================================================
# 항목 읽기
# =============================================================================
def entry_path(root: Path, fingerprint: str) -> Path:
    return Path(root) / fingerprint


def read_marker(entry: Path) -> dict[str, object]:
    """항목의 마커를 읽습니다. 없거나 읽을 수 없으면 빈 dict 입니다."""
    return read_document(Path(entry) / ENTRY_MARKER)


def is_entry(folder: Path) -> bool:
    """캐시 항목의 폴더인지 확인합니다. 다른 버전의 uju 가 만든 항목도 포함합니다."""
    return (Path(folder) / ENTRY_MARKER).is_file()


def is_complete(entry: Path) -> bool:
    """이 uju 가 쓸 수 있는 완성된 항목인지 확인합니다."""
    return check_format_version(read_marker(entry), ENTRY_FORMAT_VERSION, Path(entry) / ENTRY_MARKER) is None


def used_at(entry: Path) -> float:
    """항목을 마지막으로 쓴 시각입니다. 마커의 수정 시각입니다.

    마커가 없는 폴더는 만드는 중이거나 만들다 중단한 것이고, 그 폴더의 수정 시각입니다. 0 으로 두면 다른 프로세스가 지금
    만들고 있는 폴더가 가장 오래된 항목으로 보여 `uju cache prune` 이 지웁니다.
    """
    for path in (Path(entry) / ENTRY_MARKER, Path(entry)):
        with contextlib.suppress(OSError):
            return path.stat().st_mtime
    return 0.0


def touch_entry(entry: Path) -> None:
    """항목을 지금 썼다고 기록합니다. 읽기 전용 폴더의 캐시도 쓸 수 있게 실패는 무시합니다."""
    with contextlib.suppress(OSError):
        (Path(entry) / ENTRY_MARKER).touch()


def entries(root: Path) -> list[Path]:
    """캐시 루트에 있는 빌드 항목의 폴더입니다. 만드는 중이거나 만들다 중단한 폴더도 포함합니다.

    마커가 있거나 이름이 항목의 것인 폴더만 항목입니다. 캐시 루트로 정한 폴더에 다른 폴더가 있어도 `uju cache` 는 그
    폴더를 보이지도 지우지도 않습니다.
    """
    root = Path(root)
    if not root.is_dir():
        return []
    return sorted(
        child
        for child in root.iterdir()
        if child.is_dir() and child.name not in cacheroot.OTHER_CACHES and _is_entry_folder(child)
    )


def _is_entry_folder(folder: Path) -> bool:
    named = ENTRY_NAME.fullmatch(folder.name) or STAGING_NAME.fullmatch(folder.name)
    return named is not None or is_entry(folder)


def known_catalog(root: Path, key: BuildKey) -> tuple[str, ...] | None:
    """같은 모델과 설정으로 만든 항목의 마커에서 모델의 출력 목록을 읽습니다. 그런 항목이 없으면 `None` 입니다.

    출력 목록은 모델 소스에 있어 소스가 같으면 목록도 같습니다. 이 함수 덕분에 두 번째 실행부터는 모델을 열지 않고
    지문을 만듭니다.
    """
    wanted = key.with_outputs(())
    for entry in entries(root):
        marker = read_marker(entry)
        if not is_complete(entry) or CATALOG_FIELD not in marker:
            continue
        # 필드가 없거나 다른 마커의 항목은 다시 쓸 수 없을 뿐이므로 건너뜁니다.
        with contextlib.suppress(KeyError, TypeError, ValueError):
            if BuildKey.from_payload(marker).with_outputs(()) == wanted:
                return tuple(marker[CATALOG_FIELD])
    return None


# =============================================================================
# 항목 만들기
# =============================================================================
def write_marker(entry: Path, key: BuildKey, extra: Mapping[str, object]) -> None:
    """마커를 써서 항목을 완성합니다. 다른 파일을 모두 쓴 뒤에 부릅니다."""
    fields = {**key.payload(), **extra, "fingerprint": key.fingerprint()}
    write_document(Path(entry) / ENTRY_MARKER, ENTRY_FORMAT_VERSION, fields)


def bake_entry(root: Path, key: BuildKey, build: Callable[[Path], tuple[BuildKey, Mapping[str, object]]]) -> Path:
    """항목을 빌드해 캐시에 추가하고 그 폴더를 반환합니다.

    `build` 는 받은 폴더에 빌드하고 `(완성된 항목의 키, 마커에 더 적을 값)` 을 반환합니다. 모델이 출력 목록을 선언했으면
    빌드한 뒤에야 전체 출력을 알 수 있어, 완성된 항목의 키가 요청한 `key` 와 다를 수 있습니다.
    """
    with _staging_folder(root, key.fingerprint()) as staging:
        built, extra = build(staging)
        write_marker(staging, built, extra)
        return _install(staging, entry_path(root, built.fingerprint()))


def adopt_entry(root: Path, source: Path) -> Path:
    """다른 캐시의 완성된 항목을 이 루트로 복사하고 그 폴더를 반환합니다. 이미 있으면 복사하지 않습니다."""
    fingerprint = str(read_marker(source)["fingerprint"])
    entry = entry_path(root, fingerprint)
    if is_complete(entry):
        return entry
    with _staging_folder(root, fingerprint) as staging:
        shutil.copytree(source, staging, dirs_exist_ok=True)
        return _install(staging, entry)


@contextlib.contextmanager
def _staging_folder(root: Path, fingerprint: str) -> Iterator[Path]:
    """항목을 만들 임시 폴더입니다. 블록이 끝나면 지웁니다."""
    folder = Path(root) / f"{fingerprint}.tmp-{os.getpid()}"
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _install(staging: Path, entry: Path) -> Path:
    """완성한 임시 폴더를 항목의 경로로 옮깁니다. 다른 프로세스가 먼저 만든 항목이 있으면 그 항목을 씁니다.

    잠금은 쓰지 않습니다. 폴더의 이름을 바꾸는 일은 같은 이름의 폴더가 있으면 실패하므로, 여러 프로세스가 동시에 옮겨도
    하나만 성공합니다.
    """
    if is_complete(entry):
        return entry
    # 마커가 없거나 형식 버전이 다른 폴더입니다. 어디까지 썼는지 알 수 없어 지웁니다.
    shutil.rmtree(entry, ignore_errors=True)
    try:
        os.replace(staging, entry)
    except OSError:
        if not is_complete(entry):
            raise
    return entry
