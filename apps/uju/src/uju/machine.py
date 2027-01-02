"""이 컴퓨터의 메모리와, 그 메모리로 실행할 수 있는 워커 수입니다."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import NamedTuple

#: 워커 하나가 계약 자료 외에 쓰는 메모리입니다. 모델, 표 풀, 엔진 라이브러리이고 큰 모델에서도 1 GiB 보다 작습니다.
BASE_BYTES_PER_JOB = int(0.7 * 1024**3)

#: 계약 하나의 자료가 쓰는 메모리를 모를 때의 값입니다. 더하면 워커 하나가 1 GiB 입니다.
DEFAULT_DATA_BYTES = 1024**3 - BASE_BYTES_PER_JOB

#: 가용 메모리 가운데 워커에 쓰는 비율입니다. 나머지는 운영체제와 부모 프로세스가 씁니다.
MEMORY_HEADROOM = 0.9

#: 가용 메모리를 알 수 없는 플랫폼에서 자동으로 정하는 워커 수의 상한입니다.
MAX_DEFAULT_JOBS = 8


def bytes_per_job(data_bytes: int | None = None) -> int:
    """워커 하나가 쓰는 메모리의 추정값입니다.

    `data_bytes` 는 계약 하나의 자료이며 시간 축과 시나리오 수에 비례합니다.
    """
    return BASE_BYTES_PER_JOB + (DEFAULT_DATA_BYTES if data_bytes is None else data_bytes)


def describe_per_job(data_bytes: int | None) -> str:
    total = bytes_per_job(data_bytes) / 1024**3
    if data_bytes is None:
        return f"~{total:.1f} GiB per worker"
    return f"~{total:.1f} GiB per worker (base {BASE_BYTES_PER_JOB / 1024**3:.1f} + data {data_bytes / 1024**3:.2f})"


class Memory(NamedTuple):
    """물리 메모리의 크기입니다(바이트)."""

    total: int
    #: 다른 프로그램을 밀어내지 않고 지금 쓸 수 있는 크기입니다.
    available: int


def physical_memory() -> Memory | None:
    """이 컴퓨터의 물리 메모리입니다. 알 수 없으면 `None` 입니다."""
    if sys.platform == "win32":
        return _windows_memory()
    if sys.platform == "darwin":
        return _macos_memory()
    try:
        lines = Path("/proc/meminfo").read_text(encoding="ascii").splitlines()
        kilobytes = {name: int(value.split()[0]) for name, value in (line.split(":", 1) for line in lines)}
        return Memory(kilobytes["MemTotal"] * 1024, kilobytes["MemAvailable"] * 1024)
    except (OSError, KeyError):
        # Linux 가 아니거나, WSL 1 처럼 `MemAvailable` 이 없는 컴퓨터입니다.
        return None


def _macos_memory() -> Memory | None:
    """macOS 의 `vm_stat` 이 출력하는 페이지 수로 계산합니다. 파일 캐시처럼 최근에 쓰지 않은 페이지도 쓸 수 있는 것으로 셉니다."""
    try:
        output = subprocess.run(["/usr/bin/vm_stat"], capture_output=True, text=True, check=True).stdout
        pages = {name: int(count) for name, count in re.findall(r"^Pages ([a-z ]+): +(\d+)\.$", output, re.MULTILINE)}
        page_size = os.sysconf("SC_PAGE_SIZE")
        total = os.sysconf("SC_PHYS_PAGES") * page_size
        return Memory(total, (pages["free"] + pages["speculative"] + pages["inactive"]) * page_size)
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError):
        return None


def _windows_memory() -> Memory | None:
    import ctypes

    class _MemoryStatusEx(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = _MemoryStatusEx()
    status.dwLength = ctypes.sizeof(_MemoryStatusEx)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return Memory(status.ullTotalPhys, status.ullAvailPhys)


def available_memory_bytes() -> int | None:
    """지금 쓸 수 있는 물리 메모리입니다. 알 수 없으면 `None` 입니다.

    전체 크기가 아니라 가용 크기를 봅니다. 다른 사람이 쓰고 있는 컴퓨터에서 메모리를 모두 차지하지 않게 합니다.
    """
    memory = physical_memory()
    return memory.available if memory else None


def memory_budget_jobs(data_bytes: int | None = None) -> int | None:
    """가용 메모리로 실행할 수 있는 워커 수입니다. 가용 메모리를 알 수 없으면 `None` 입니다."""
    available = available_memory_bytes()
    if available is None:
        return None
    return max(1, int(available * MEMORY_HEADROOM) // bytes_per_job(data_bytes))


def default_jobs(data_bytes: int | None = None) -> tuple[int, str]:
    """`-j` 에 수를 주지 않았을 때의 워커 수와 그렇게 정한 이유입니다.

    코어 수를 넘지 않는 범위에서 메모리가 허용하는 만큼 씁니다. 이유는 출력에 적습니다. 워커가 적어 느린 것은 오류로
    드러나지 않기 때문입니다.
    """
    cores = os.cpu_count() or 1
    budget = memory_budget_jobs(data_bytes)
    if budget is None:
        workers = max(1, min(cores, MAX_DEFAULT_JOBS))
        return workers, f"{cores} cores; available memory cannot be read, so it stops at {MAX_DEFAULT_JOBS}"
    workers = max(1, min(cores, budget))
    gib = (available_memory_bytes() or 0) / 1024**3
    limit = "cores" if workers < budget else "memory"
    return (
        workers,
        f"{cores} cores, {gib:.1f} GiB available memory ({describe_per_job(data_bytes)}) → limited by {limit}",
    )


def human_bytes(size: float) -> str:
    """크기를 사람이 읽는 단위로 적습니다. 1024 배마다 단위가 바뀝니다."""
    if size < 1024:
        return f"{size:.0f} B"
    for unit in ("KB", "MB", "GB"):
        size /= 1024
        if size < 1024:
            return f"{size:.1f} {unit}"
    return f"{size / 1024:.1f} TB"
