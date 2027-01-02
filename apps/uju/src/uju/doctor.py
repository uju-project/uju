"""이 머신에서 uju 를 실행할 수 있는지 점검합니다. `uju doctor` 가 씁니다.

설정과 모델을 읽지 않으므로 `uju.toml` 이 없는 폴더에서도 실행됩니다. 실행할 수 없는 것이 확실한 문제만 오류이고,
느려지거나 새로 빌드하지 못할 뿐인 문제는 경고입니다.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import os
import platform
import shutil
import sys
from dataclasses import dataclass, field

from uju.plural import counted

from . import __version__, cacheroot, machine
from .build import cache as buildcache
from .compiler import toolchain

#: 캐시 폴더가 있는 볼륨의 여유 공간이 이보다 적으면 경고합니다. 빌드 하나가 수백 MB 입니다.
LOW_DISK_BYTES = 5 * 1024**3

#: 점검 결과의 상태입니다. `--json` 문서의 ``status`` 가 됩니다.
OK, INFO, WARNING, ERROR = "ok", "info", "warning", "error"


@dataclass(frozen=True)
class Check:
    """점검 하나의 결과입니다. 스크립트는 문구 대신 ``name`` 과 ``status`` 로 찾으므로 이름을 바꾸지 않습니다."""

    name: str
    status: str
    message: str
    #: `--json` 문서의 항목에 넣는 값입니다. ``None`` 이면 넣지 않습니다.
    fields: dict[str, object] = field(default_factory=dict)
    #: `--json` 문서의 ``facts`` 에 넣는 값입니다.
    facts: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        given = {key: value for key, value in self.fields.items() if value is not None}
        return {"name": self.name, "status": self.status, "message": self.message, **given}


@dataclass(frozen=True)
class Report:
    checks: tuple[Check, ...]

    @property
    def facts(self) -> dict[str, object]:
        return {key: value for check in self.checks for key, value in check.facts.items()}

    @property
    def exit_code(self) -> int:
        return 1 if self.count(ERROR) else 0

    def count(self, status: str) -> int:
        return sum(check.status == status for check in self.checks)


def report(cache_dir: str | None = None) -> Report:
    """이 머신을 점검합니다. `cache_dir` 은 `--cache-dir` 이고, 캐시 폴더를 정하는 순서는 `uju run` 과 같습니다."""
    root = cacheroot.cache_root(cache_dir)
    return Report(
        (
            _check_python(),
            _check_uju(),
            _check_compiler(),
            _check_cache_root(root),
            _check_cache_root_length(root),
            _check_memory(),
            _check_disk(root),
        )
    )


# =============================================================================
# 점검
# =============================================================================
def _check_python() -> Check:
    version = platform.python_version()
    return Check(
        "python",
        OK,
        f"python {version}, {sys.executable}",
        fields={"version": version, "executable": sys.executable},
        facts={"python": version, "python_executable": sys.executable},
    )


def _check_uju() -> Check:
    """uju 의 버전과 소스의 지문입니다. 버전이 같아도 소스가 바뀌면 지문이 달라져 빌드 캐시를 다시 쓰지 못합니다."""
    digest = buildcache.uju_source_digest()
    return Check(
        "uju",
        OK,
        f"uju {__version__}, source fingerprint {digest}",
        fields={"version": __version__, "source_digest": digest},
        facts={"uju": __version__, "uju_source_digest": digest},
    )


def _check_compiler() -> Check:
    """엔진을 빌드하는 컴파일러(ziglang)입니다. 없어도 이미 빌드한 것은 실행할 수 있으므로 경고입니다.

    엔진을 빌드할 수 없는 운영체제나 프로세서이면 오류입니다. 다른 곳에서 빌드한 엔진도 여기서는 읽지 못합니다.
    """
    installed = importlib.util.find_spec("ziglang") is not None
    versions: dict[str, object] = {
        "ziglang": importlib.metadata.version("ziglang") if installed else None,
        "numpy": importlib.metadata.version("numpy"),
    }
    try:
        toolchain.host_target()
    except toolchain.ToolchainError as error:
        status = ERROR
        message = (
            f"{error}. The engine is built and run on Windows, Linux and macOS with an x86-64 "
            "processor (AVX2), and on macOS with Apple silicon."
        )
        return Check("compiler", status, message, fields=versions, facts=versions)
    if installed:
        status, message = OK, f"ziglang {versions['ziglang']}, numpy {versions['numpy']}"
    else:
        status = WARNING
        message = (
            "The compiler that builds the engine (ziglang) is missing. Builds in the cache and --build-dir still "
            "compute, but a combination that runs for the first time cannot be built. This installation is "
            "missing a uju dependency; install uju again."
        )
    return Check("compiler", status, message, fields=versions, facts=versions)


def _check_cache_root(root: cacheroot.CacheRoot) -> Check:
    """캐시 폴더를 쓸 수 있는지, 어디에서 정했는지입니다. 쓸 수 없으면 빌드할 수 없으므로 오류입니다."""
    path, pools, fallback = str(root.path), str(root.pools), root.fallback_reason or None
    where = f"{path} ({root.source}), table pools {pools}"
    if not root.writable:
        status, message = ERROR, f"Cannot write to the cache root: {path}: {fallback}"
    elif fallback:
        status = WARNING
        message = f"Cache root: {where}; fell back to a later entry in the precedence: {fallback}"
    else:
        status, message = OK, f"Cache root: {where}"
    return Check(
        "cache_root",
        status,
        message,
        fields={
            "path": path,
            "source": root.source,
            "writable": root.writable,
            "table_pool": pools,
            "fallback_reason": fallback,
        },
        facts={
            "cache_root": path,
            "cache_source": root.source,
            "writable": root.writable,
            "fallback_reason": fallback,
            "table_pool_root": pools,
        },
    )


def _check_cache_root_length(root: cacheroot.CacheRoot) -> Check:
    """캐시 폴더의 경로가 너무 길면 Windows 에서 빌드가 `FileNotFoundError` 로 실패합니다."""
    length = len(str(root.path))
    warning = cacheroot.long_path_warning(root.path)
    if warning:
        message = warning
    elif sys.platform != "win32":
        message = f"Cache root length {counted(length, 'character')}; this platform has no MAX_PATH"
    else:
        message = (
            f"Cache root length {counted(length, 'character')}; with {cacheroot.ENTRY_PATH_BUDGET} more characters "
            f"inside an entry it stays within MAX_PATH ({cacheroot.WINDOWS_MAX_PATH})"
        )
    return Check(
        "cache_root_length",
        WARNING if warning else OK,
        message,
        fields={"path": str(root.path), "length": length, "budget": cacheroot.ENTRY_PATH_BUDGET},
        facts={"long_path_warning": warning or None},
    )


def _check_memory() -> Check:
    """코어 수, 가용 메모리, 자동 `-j` 입니다. `uju run` 은 빌드의 상태 크기까지 읽어 `-j` 를 다시 계산합니다."""
    cores = os.cpu_count() or 1
    available = machine.available_memory_bytes()
    jobs, reason = machine.default_jobs()
    if available is None:
        status = WARNING
        message = (
            f"This platform cannot report available memory, so the automatic -j stops at {machine.MAX_DEFAULT_JOBS} "
            f"({cores} cores → {jobs}). If you know the node's specs, pass -j N yourself."
        )
    else:
        measured = f"{cores} cores, {available / 1024**3:.1f} GiB available memory → the automatic -j is"
        if jobs == 1 and cores > 1:
            status, message = WARNING, f"{measured} 1; free some memory or pass -j N yourself"
        else:
            status, message = OK, f"{measured} {jobs} ({reason})"
    return Check(
        "memory",
        status,
        message,
        fields={"cores": cores, "available_bytes": available, "default_jobs": jobs, "reason": reason},
        facts={
            "cores": cores,
            "available_bytes": available,
            "default_jobs": jobs,
            "default_jobs_reason": reason,
        },
    )


def _check_disk(root: cacheroot.CacheRoot) -> Check:
    """캐시 폴더가 있는 볼륨의 여유 공간입니다.

    캐시 폴더를 아직 만들지 않았으면 가장 가까운 상위 폴더의 볼륨을 봅니다.
    """
    path = next((folder for folder in (root.path, *root.path.parents) if folder.exists()), root.path)
    try:
        usage = shutil.disk_usage(path)
    except OSError as error:
        return Check(
            "disk",
            INFO,
            f"Cannot read the free space of the cache root volume: {path} ({error})",
            fields={"path": str(path)},
            facts={"free_bytes": None, "total_bytes": None},
        )
    space = f"{machine.human_bytes(usage.free)} / {machine.human_bytes(usage.total)} ({path})"
    if usage.free < LOW_DISK_BYTES:
        status = WARNING
        message = (
            f"The cache root volume is low on free space: {space}. One build entry takes hundreds of MB, so a build "
            "can stop midway"
        )
    else:
        status, message = OK, f"Cache root volume free space {space}"
    return Check(
        "disk",
        status,
        message,
        fields={
            "path": str(path),
            "free_bytes": usage.free,
            "total_bytes": usage.total,
            "threshold_bytes": LOW_DISK_BYTES,
        },
        facts={"free_bytes": usage.free, "total_bytes": usage.total},
    )
