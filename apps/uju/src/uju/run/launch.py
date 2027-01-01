"""빌드 폴더의 `main.py` 를 하위 프로세스로 실행합니다."""

from __future__ import annotations

import json
import signal
import subprocess
import sys
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import IO

from uju import config, console

#: OpenBLAS 의 스레드 수를 정하는 환경 변수입니다.
BLAS_THREADS_ENV = "OPENBLAS_NUM_THREADS"

#: 이 프로세스를 끝내는 신호들입니다. `kill <pid>` 가 SIGTERM, 터미널을 닫으면 SIGHUP, Windows 의 Ctrl+Break 가 SIGBREAK
#: 입니다.
TERMINATION_SIGNALS: tuple[signal.Signals, ...] = tuple(
    getattr(signal, name) for name in ("SIGTERM", "SIGHUP", "SIGBREAK") if hasattr(signal, name)
)

#: 하위 프로세스에 종료를 요청한 뒤 강제로 끝내기까지 기다리는 시간(초)입니다.
STOP_SECONDS = 10.0


def runner_env() -> dict[str, str]:
    """`main.py` 를 실행할 환경 변수입니다. 출력 인코딩은 이 프로세스와 같게 하고 OpenBLAS 는 스레드를 하나만 쓰게
    합니다.

    OpenBLAS 는 numpy 를 임포트할 때 코어마다 스레드를 만들고 스레드마다 버퍼를 커밋합니다. 코어가 많은 컴퓨터에서 워커
    여럿이 동시에 임포트하면 커밋 한도에 닿아 오류 메시지 없이 끝날 수 있습니다. `main.py` 는 BLAS 를 쓰지 않으므로
    하나면 충분합니다. 사용자가 정한 값이 있으면 그 값을 씁니다. OpenBLAS 는 빈 값을 정하지 않은 것으로 읽습니다.
    """
    env = console.child_io_env()
    if not env.get(BLAS_THREADS_ENV, "").strip():
        env[BLAS_THREADS_ENV] = "1"
    return env


def start_runner(
    script: Path, *args: str, stdout: int | None = None, stderr: IO[bytes] | None = None
) -> subprocess.Popen:
    """`main.py` 를 시작하고 프로세스를 반환합니다. 실행 입력은 부른 쪽이 stdin 에 씁니다.

    `uju -C <폴더>` 와 `cd <폴더>` 의 결과가 같도록 작업 폴더에서 시작합니다.
    """
    return subprocess.Popen(
        [sys.executable, str(script), *args],
        cwd=config.app_root(),
        env=runner_env(),
        stdin=subprocess.PIPE,
        stdout=stdout,
        stderr=stderr,
    )


def run_script(script: Path, job: Mapping[str, object]) -> int:
    """`main.py` 를 실행해 끝날 때까지 기다리고 종료 코드를 반환합니다. 이 프로세스가 중단되면 `main.py` 도 끝냅니다."""
    with termination_as_exit():
        child = start_runner(script)
        try:
            child.communicate(json.dumps(job, ensure_ascii=False).encode("utf-8"))
        except BaseException:
            stop(child)
            raise
    return child.returncode


def stop(child: subprocess.Popen) -> None:
    """하위 프로세스에 종료를 요청하고, :data:`STOP_SECONDS` 안에 끝나지 않으면 강제로 끝냅니다."""
    child.terminate()
    try:
        child.wait(timeout=STOP_SECONDS)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()


@contextmanager
def termination_as_exit() -> Iterator[None]:
    """블록을 실행하는 동안 종료 신호를 `SystemExit` 로 바꿉니다.

    파이썬은 SIGTERM 을 받으면 `finally` 를 실행하지 않고 끝나므로 하위 프로세스가 남아 계산을 계속합니다. 신호 처리기는
    주 스레드에서만 바꿀 수 있어, 다른 스레드에서는 아무것도 바꾸지 않습니다.
    """

    def raise_exit(signum: int, _frame: object) -> None:
        # 셸은 신호로 끝난 프로세스의 종료 코드를 128 + 신호 번호로 표시합니다.
        raise SystemExit(128 + signum)

    signals = TERMINATION_SIGNALS if threading.current_thread() is threading.main_thread() else ()
    previous = {signum: signal.signal(signum, raise_exit) for signum in signals}
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
