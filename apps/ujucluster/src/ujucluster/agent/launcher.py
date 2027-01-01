"""태스크의 프로세스를 시작하고, 출력을 읽고, 자식 프로세스까지 함께 종료합니다.

- :class:`LocalLauncher` 는 에이전트의 계정으로 실행합니다. 개발용입니다(`[agent] logon_type = "none"`).
- :class:`ujucluster.agent.winlaunch.WindowsUserLauncher` 는 사용자로 로그온해 실행합니다. 연산 노드에서 씁니다.
"""

from __future__ import annotations

import collections
import contextlib
import logging
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path
from typing import IO, Protocol

from uju.console import child_io_env

from ..settings import AgentSettings

#: 메모리에 보관하는 출력 끝부분의 줄 수입니다.
TAIL_LINES = 400

log = logging.getLogger("ujucluster.agent")


class LogonError(Exception):
    """사용자로 로그온해 실행하지 못했습니다.

    `credential_problem` 은 자격 증명이 틀렸거나 잠긴 계정인지입니다. 거짓이면 로그온 권한처럼 노드 설정의 문제이므로
    조정자가 자격 증명을 무효로 만들지 않습니다.
    """

    def __init__(self, message: str, *, credential_problem: bool) -> None:
        super().__init__(message)
        self.credential_problem = credential_problem


class Launcher(Protocol):
    """태스크의 프로세스를 시작합니다."""

    def start(self, argv: list[str], *, account: str, password: str, local_log: Path) -> Handle:
        """`account` 로 명령을 실행합니다. 로그온하지 못하면 `LogonError` 를 발생시킵니다."""
        ...


def make_launcher(settings: AgentSettings) -> Launcher:
    """설정의 `logon_type` 에 맞는 실행기를 만듭니다."""
    if settings.logon_type == "none":
        return LocalLauncher()
    from .winlaunch import WindowsUserLauncher

    return WindowsUserLauncher(settings.logon_type)


# =============================================================================
# 실행 중인 프로세스
# =============================================================================


class Handle:
    """실행 중인 태스크의 프로세스 하나입니다. 출력은 스레드 하나가 읽습니다."""

    def __init__(self, output: IO[bytes], local_log: Path) -> None:
        self._tail: collections.deque[str] = collections.deque(maxlen=TAIL_LINES)
        self._lock = threading.Lock()
        self._reader = threading.Thread(
            target=self._read, args=(output, _LocalLog(local_log)), name="ujucluster-output", daemon=True
        )
        self._reader.start()

    def _read(self, output: IO[bytes], local_log: _LocalLog) -> None:
        with output, contextlib.closing(local_log):
            for line in output:
                text = line.decode("utf-8", errors="replace")
                with self._lock:
                    self._tail.append(text)
                local_log.write(text)

    def lines(self) -> list[str]:
        """지금까지 읽은 출력의 끝부분입니다."""
        with self._lock:
            return list(self._tail)

    def wait_output(self, timeout: float) -> None:
        """출력을 끝까지 읽을 때까지 `timeout` 초까지 기다립니다. 프로세스가 끝난 뒤에 부릅니다."""
        self._reader.join(timeout)

    def poll(self) -> int | None:
        """프로세스가 끝났으면 종료 코드이고, 아니면 `None` 입니다."""
        raise NotImplementedError

    def kill(self) -> None:
        """프로세스와 그 자식을 모두 종료합니다."""
        raise NotImplementedError

    def abandon(self) -> None:
        """운영체제의 핸들을 닫지 않고 버립니다. 핸들 번호를 믿을 수 없을 때 부릅니다.

        닫으면 그 번호를 다시 쓰고 있는 다른 태스크의 파이프나 Job 이 닫힐 수 있습니다. 핸들 몇 개를 남기는 편이
        안전합니다.
        """


class _LocalLog:
    """태스크 출력의 진단용 사본입니다. 노드의 로컬 디스크에 씁니다.

    쓰지 못하면 경고를 남기고 사본만 그만둡니다. 이 오류로 출력을 읽는 스레드가 끝나면, 파이프가 닫혀 태스크가
    종료됩니다.
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._file: IO[str] | None = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            # 태스크의 출력은 이미 그 운영체제의 줄 끝을 가지고 있으므로 다시 바꾸지 않습니다.
            self._file = path.open("a", encoding="utf-8", newline="")
        except OSError as error:
            self._give_up(error)

    def write(self, text: str) -> None:
        if self._file is None:
            return
        try:
            self._file.write(text)
            self._file.flush()
        except OSError as error:
            self._give_up(error)

    def close(self) -> None:
        if self._file is not None:
            with contextlib.suppress(OSError):
                self._file.close()
            self._file = None

    def _give_up(self, error: OSError) -> None:
        self.close()
        log.warning(
            "Cannot write the local task log, so it stops here: %s (%s) → Check free disk space on the node and the "
            "permissions of [agent] state_dir. The task keeps running.",
            self._path,
            error,
        )


# =============================================================================
# 에이전트의 계정으로 실행
# =============================================================================


class LocalLauncher:
    """에이전트의 계정으로 실행합니다. 사용자를 바꾸지 않으므로 연산 노드에서는 쓰지 않습니다."""

    def start(self, argv: list[str], *, account: str, password: str, local_log: Path) -> Handle:
        if sys.platform == "win32":
            options = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
        else:
            options = {"start_new_session": True}
        process = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            env=child_io_env(),
            **options,
        )
        return _LocalHandle(process, local_log)


class _LocalHandle(Handle):
    def __init__(self, process: subprocess.Popen, local_log: Path) -> None:
        self._process = process
        super().__init__(process.stdout, local_log)

    def poll(self) -> int | None:
        return self._process.poll()

    def kill(self) -> None:
        if self._process.poll() is not None:
            return
        if sys.platform == "win32":
            command = ["taskkill", "/T", "/F", "/PID", str(self._process.pid)]
            subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        else:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self._process.pid, signal.SIGKILL)
