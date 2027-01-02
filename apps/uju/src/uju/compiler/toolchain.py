"""C 소스를 zig 의 clang(`ziglang` 패키지)으로 컴파일해 공유 라이브러리를 만듭니다.

같은 소스는 Windows 의 `.dll`, Linux 의 `.so`, macOS 의 `.dylib` 에서 같은 값을 냅니다. 커널의 실수 함수는 런타임에 들어
있어(`runtime/uju_pow.h`, `runtime/uju_libm.h`) 플랫폼의 수학 라이브러리를 부르지 않습니다. 해석기와 값을 비교하는 검사
모드(`check=True`)만 수학 라이브러리를 부릅니다.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.metadata
import os
import platform
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path
from typing import NamedTuple

#: 생성한 C 소스가 포함하는 헤더 파일의 폴더입니다.
RUNTIME_DIR = Path(__file__).resolve().parent / "runtime"

FLAGS = (
    "-O2",
    "-fno-fast-math",
    # clang 은 곱셈과 덧셈을 FMA 하나로 합칩니다. 그러면 같은 식의 값이 CPU 마다 다릅니다.
    "-ffp-contract=off",
    # 저장소를 0 으로 채우거나 복사할 때는 `uint64_t` 로 쓰고, 값은 `double` 이나 `int64_t` 로 읽습니다. 이 플래그가
    # 없으면 clang 이 `double` 읽기를 그 앞의 `uint64_t` 쓰기보다 먼저 실행할 수 있습니다.
    "-fno-strict-aliasing",
    "-fwrapv",
    # 0 으로 채우는 루프를 `memset` 호출로 바꾸지 않습니다. zig 가 Windows 에 쓰는 `memset` 은 한 바이트씩 채웁니다.
    # `memcpy` 는 막지 않습니다. 막으면 8바이트를 옮기는 코드(`uju_pow.h`)까지 함수 호출이 됩니다.
    "-fno-builtin-memset",
    "-std=gnu11",
    "-Wno-incompatible-pointer-types-discards-qualifiers",
)


class ToolchainError(RuntimeError):
    """C 컴파일러가 없거나 컴파일이 실패했습니다."""


class Target(NamedTuple):
    """엔진을 컴파일하는 대상입니다. 이름은 zig 의 것입니다."""

    triple: str
    cpu: str
    suffix: str


#: AVX2 가 있는 x86-64 CPU 입니다.
_AVX2 = "x86_64_v3"

#: 엔진을 빌드하는 운영체제(`sys.platform`)와 아키텍처입니다.
_TARGETS = {
    ("win32", "x86_64"): Target("x86_64-windows-gnu", _AVX2, ".dll"),
    ("linux", "x86_64"): Target("x86_64-linux-gnu", _AVX2, ".so"),
    ("darwin", "arm64"): Target("aarch64-macos", "apple_m1", ".dylib"),
    ("darwin", "x86_64"): Target("x86_64-macos", _AVX2, ".dylib"),
}


def build_library(
    source: str,
    out_dir: Path,
    *,
    name: str = "uju_kernel",
    cache_dir: Path | None = None,
    extra_flags: tuple[str, ...] = (),
) -> Path:
    """소스를 컴파일해 `out_dir/<name>-<지문>.<so|dll|dylib>` 을 만듭니다. 이미 있으면 컴파일하지 않습니다.

    `cache_dir` 는 빌드 폴더들이 함께 쓰는 캐시입니다. 기록 변수를 바꿨다가 되돌리면 빌드 폴더는 새로 생기지만 C 소스는
    같으므로, 컴파일하지 않고 캐시에서 복사합니다. 캐시에 쓰지 못해도 빌드는 성공합니다. `extra_flags` 는 속도를 잴 때
    더하는 플래그입니다.
    """
    triple, cpu, suffix = host_target()
    flags = [*FLAGS, *extra_flags, f"-march={cpu}", "-target", triple, "-shared"]
    if sys.platform != "win32":
        flags.append("-fPIC")
    key = _fingerprint(source, flags)
    library = out_dir / f"{name}-{key}{suffix}"
    if library.is_file():
        return library
    out_dir.mkdir(parents=True, exist_ok=True)
    cached = None if cache_dir is None else cache_dir / f"{key}{suffix}"
    if cached is not None and cached.is_file():
        _copy(cached, library)
        # `uju cache prune` 은 마지막으로 쓴 시각을 봅니다. 다른 계정이 만든 파일이면 시각을 바꾸지 못합니다.
        with contextlib.suppress(OSError):
            os.utime(cached)
        return library
    _compile(source, library, flags)
    if cached is not None:
        with contextlib.suppress(OSError):
            _copy(library, cached)
    return library


def platform_tag() -> str:
    """컴파일하는 플랫폼의 이름입니다(`x86_64-windows-gnu:x86_64_v3`). 빌드 캐시의 지문에 들어갑니다.

    컴파일할 수 없는 플랫폼에도 이름이 있습니다. 지문을 계산하다 실패하면 원인을 알리는 오류가 나지 않습니다.
    """
    try:
        target = host_target()
    except ToolchainError:
        return f"{sys.platform}:{_architecture()}"
    return f"{target.triple}:{target.cpu}"


def zig_command() -> list[str]:
    """C 컴파일러를 부르는 명령입니다."""
    try:
        import ziglang  # noqa: F401
    except ImportError:
        raise ToolchainError(
            "ziglang is needed to build artifacts. This installation is missing a uju dependency; install uju again"
        ) from None
    return [sys.executable, "-m", "ziglang", "cc"]


def zig_version() -> str:
    return importlib.metadata.version("ziglang")


def host_target() -> Target:
    """이 Python 에서 실행할 엔진의 컴파일 대상입니다. 엔진을 빌드하지 않는 플랫폼이면 중단합니다."""
    target = _TARGETS.get((sys.platform, _architecture()))
    if target is None:
        raise ToolchainError(f"Artifacts cannot be built for this Python: {sys.platform}, {_architecture()}")
    return target


def _architecture() -> str:
    """이 Python 의 아키텍처입니다.

    엔진은 이 프로세스에 올리므로 컴퓨터의 프로세서가 아니라 Python 의 아키텍처를 봅니다. ARM 컴퓨터에서 도는 x64 Python 은
    x86-64 입니다.
    """
    if sys.platform == "darwin":
        # macOS 의 Python 은 파일 하나에 두 아키텍처를 담기도 합니다(`universal2`). 이 값은 지금 실행 중인 쪽입니다.
        return platform.machine()
    name = sysconfig.get_platform().rpartition("-")[2]
    return "x86_64" if name == "amd64" else name


def _fingerprint(source: str, flags: list[str]) -> str:
    """컴파일 결과를 정하는 것의 지문입니다. 소스, 플래그, 헤더 파일, 컴파일러 버전입니다.

    헤더 파일의 경로는 넣지 않습니다. 파일 이름이 `BUILD_DIGEST` 에 들어가므로, 경로를 넣으면 uju 를 설치한 폴더가 다른
    두 컴퓨터의 결과를 `uju merge` 가 합치지 못합니다.
    """
    headers = hashlib.sha256()
    for path in sorted(RUNTIME_DIR.glob("*.h")):
        headers.update(path.name.encode())
        headers.update(path.read_bytes())
    parts = [source, *flags, headers.hexdigest(), zig_version()]
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()[:20]


def _compile(source: str, library: Path, flags: list[str]) -> None:
    """소스를 컴파일해 `library` 에 두고, 소스도 그 옆에 남깁니다.

    여러 프로세스가 같은 라이브러리를 함께 만들 수 있습니다. 그래서 프로세스마다 다른 이름으로 만든 뒤에 옮깁니다.
    """
    draft = library.with_name(f"{library.stem}.{os.getpid()}{library.suffix}")
    c_file = draft.with_suffix(".c")
    c_file.write_text(source, encoding="utf-8")
    result = subprocess.run(
        [*zig_command(), *flags, f"-I{RUNTIME_DIR}", "-o", str(draft), str(c_file)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        raise ToolchainError(f"The C build failed ({c_file}):\n{result.stderr[-4000:]}")
    _move(c_file, library.with_suffix(".c"))
    _move(draft, library)
    # Windows 에서는 컴파일러가 `.pdb` 와 `.lib` 도 만듭니다.
    for leftover in library.parent.glob(f"{draft.stem}.*"):
        leftover.unlink(missing_ok=True)


def _move(source: Path, destination: Path) -> None:
    """`source` 를 `destination` 으로 옮깁니다. 옮기지 못해도 `destination` 이 있으면 성공입니다.

    다른 프로세스가 같은 파일을 먼저 옮겼을 수 있고, 이름이 같으면 내용도 같습니다. Windows 는 다른 프로세스가 연 파일을
    바꾸지 못하고, 네트워크 파일 시스템은 `EBUSY` 같은 오류를 내기도 합니다.
    """
    try:
        os.replace(source, destination)
    except OSError:
        if not destination.is_file():
            raise


def _copy(source: Path, destination: Path) -> None:
    """`source` 를 복사합니다. 다른 이름으로 쓴 뒤에 옮기므로, 다른 프로세스가 쓰다 만 파일을 읽지 않습니다."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    draft = destination.with_name(f"{destination.name}.{os.getpid()}")
    try:
        shutil.copyfile(source, draft)
        _move(draft, destination)
    finally:
        draft.unlink(missing_ok=True)
