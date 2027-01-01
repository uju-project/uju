"""에이전트의 계정으로 프로세스를 실행하고, 출력을 읽고, 자식까지 종료하는지 확인합니다."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from ujucluster.agent.launcher import TAIL_LINES, Handle, LocalLauncher


def start(code: str, local_log: Path) -> Handle:
    return LocalLauncher().start([sys.executable, "-c", code], account="", password="", local_log=local_log)


def test_the_output_is_kept_and_copied_to_the_local_log(tmp_path: Path) -> None:
    log = tmp_path / "logs" / "job-1" / "task-1.log"
    handle = start(f"for i in range({TAIL_LINES + 5}): print('line', i)", log)
    handle.wait_output(timeout=30)
    lines = [f"line {index}" for index in range(TAIL_LINES + 5)]
    assert [line.rstrip() for line in handle.lines()] == lines[5:]
    assert log.read_text(encoding="utf-8").splitlines() == lines


def test_the_output_is_read_even_if_the_local_log_cannot_be_written(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    (tmp_path / "file").touch()
    handle = start("for i in range(3): print('line', i)", tmp_path / "file" / "task.log")
    handle.wait_output(timeout=30)
    assert [line.rstrip() for line in handle.lines()] == ["line 0", "line 1", "line 2"]
    assert "Cannot write the local task log" in caplog.text


@pytest.mark.skipif(sys.platform == "win32", reason="/proc 로 자식 프로세스를 확인합니다")
def test_kill_ends_the_children_too(tmp_path: Path) -> None:
    code = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "print(child.pid, flush=True)\n"
        "time.sleep(60)\n"
    )
    handle = start(code, tmp_path / "task.log")
    child = int(_wait_for(handle.lines)[0])
    assert handle.poll() is None
    handle.kill()
    assert _wait_for(handle.poll) != 0
    _wait_for(lambda: not _is_running(child))
    handle.kill()


def _wait_for(read, timeout: float = 30.0):
    deadline = time.monotonic() + timeout
    while not (value := read()):
        assert time.monotonic() < deadline, "제한 시간 안에 끝나지 않았습니다"
        time.sleep(0.02)
    return value


def _is_running(pid: int) -> bool:
    try:
        return "State:\tZ" not in Path(f"/proc/{pid}/status").read_text()
    except FileNotFoundError:
        return False
