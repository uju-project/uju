"""uju 의 캐시 폴더를 정합니다. 빌드 캐시, 표 풀, 엔진 아티팩트가 모두 이 폴더 아래에 있습니다.

우선순위는 `--cache-dir`, 환경변수 `UJU_CACHE_DIR`, 사용자 캐시 폴더입니다. 표 풀 모듈이 이 모듈을 임포트하므로 표준
라이브러리만 씁니다.
"""

from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from uju.plural import counted

#: 캐시 폴더를 정하는 환경변수입니다. uju 가 읽는 환경변수는 이것 하나이고, 계산에 쓰는 값은 `uju.toml` 과 CLI
#: 인자에서만 옵니다.
CACHE_DIR_ENV = "UJU_CACHE_DIR"

ENGINE_DIR = "engine"
POOL_DIR = "pools"
#: 캐시 폴더에서 빌드 캐시의 항목이 아닌 폴더입니다.
OTHER_CACHES = (ENGINE_DIR, POOL_DIR)

#: 긴 경로를 켜지 않은 Windows 의 경로 길이 상한(MAX_PATH)입니다. 더 긴 경로에 파일을 만들면 `FileNotFoundError` 가
#: 납니다.
WINDOWS_MAX_PATH = 260
#: 캐시 폴더 뒤에 붙는 경로의 최대 길이입니다. 가장 긴 것은 모델 패키지의 사본과 엔진 라이브러리의 경로이고, 여유를 두고
#: 정했습니다.
ENTRY_PATH_BUDGET = 134
#: 캐시 폴더의 경로가 이보다 길면 경고합니다. 기본 사용자 캐시 폴더는 약 40자입니다.
MAX_ROOT_LENGTH = 110


@dataclass(frozen=True)
class CacheRoot:
    """캐시 폴더와, 그 폴더를 정한 곳(`source`)입니다.

    먼저 고른 폴더를 쓸 수 없었으면 그 이유가 `fallback_reason` 에 있습니다.
    """

    path: Path
    source: str
    writable: bool = True
    fallback_reason: str = ""

    @property
    def engine(self) -> Path:
        """엔진 아티팩트의 폴더입니다."""
        return self.path / ENGINE_DIR

    @property
    def pools(self) -> Path:
        """표 풀의 폴더입니다."""
        return self.path / POOL_DIR


def cache_root(override: str | Path | None = None) -> CacheRoot:
    """캐시 폴더를 정합니다. `override` 는 `--cache-dir` 의 값입니다.

    쓸 수 없는 폴더는 건너뛰고 다음 순위의 폴더를 씁니다. 모두 쓸 수 없으면 사용자 캐시 폴더를 `writable=False` 로
    반환합니다.
    """
    candidates = [(_user_cache_dir(), "user cache (default)")]
    if env := os.environ.get(CACHE_DIR_ENV, "").strip():
        candidates.insert(0, (_absolute(env), CACHE_DIR_ENV))
    if override is not None and str(override).strip():
        candidates.insert(0, (_absolute(str(override)), "--cache-dir"))

    reasons: list[str] = []
    for path, source in candidates:
        if _is_writable(path):
            return CacheRoot(path, source, fallback_reason="; ".join(reasons))
        reasons.append(f"cannot write to {source} ({path})")
    path, source = candidates[-1]
    return CacheRoot(path, source, writable=False, fallback_reason="; ".join(reasons))


def export_root(root: CacheRoot) -> None:
    """이 프로세스가 시작하는 하위 프로세스도 같은 캐시 폴더를 쓰게 환경변수를 설정합니다.

    하위 프로세스는 `--cache-dir` 를 받지 않습니다.
    """
    os.environ[CACHE_DIR_ENV] = str(root.path)


def long_path_warning(root: Path) -> str:
    """Windows 에서 캐시 폴더의 경로가 너무 길면 경고를, 아니면 빈 문자열을 반환합니다."""
    if sys.platform != "win32":
        return ""
    length = len(str(Path(root).resolve()))
    if length <= MAX_ROOT_LENGTH:
        return ""
    return (
        f"The cache root is long ({counted(length, 'character')}). An entry adds up to {ENTRY_PATH_BUDGET} more "
        f"characters after the root, which can exceed Windows MAX_PATH ({WINDOWS_MAX_PATH}).\n"
        "       If it does, the build fails with FileNotFoundError while writing the entry. Use a short cache path "
        "(for example C:\\uju\\cache)."
    )


def _user_cache_dir() -> Path:
    """운영체제의 관례에 따른 사용자 캐시 폴더입니다. 여러 계정이 캐시를 함께 쓰려면 `UJU_CACHE_DIR` 를 설정합니다."""
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "uju" / "Cache"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "uju"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "uju"


def _absolute(value: str) -> Path:
    """`~` 를 펼치고 절대 경로로 바꿉니다. 심볼릭 링크와 연결된 드라이브는 풀지 않습니다.

    하위 프로세스는 다른 폴더에서 실행하므로, 상대 경로를 그대로 전달하면 서로 다른 폴더를 캐시로 씁니다.
    """
    return Path(os.path.abspath(os.path.expanduser(value)))


def _is_writable(path: Path) -> bool:
    """`path` 에 파일을 만들 수 있는지를 실제로 만들어 확인합니다.

    임시 파일의 이름은 부를 때마다 다릅니다. 이름이 같으면 여러 프로세스가 동시에 확인할 때 서로의 파일을 지워,
    쓸 수 있는 폴더를 쓸 수 없다고 판정합니다.
    """
    try:
        path.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=path):
            return True
    except OSError:
        return False
