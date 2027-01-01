"""사용자의 신원으로 실행하는 래퍼의 `exec` 가 명령을 끝까지 실행하고 출력을 남기는지 확인합니다."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from uju.console import child_io_env

#: 줄 40 개를 0.8 초 동안 출력하고 종료 코드 3 으로 끝나는 명령입니다.
SLOW_LINES = (
    "import sys, time\nfor i in range(40):\n    print('line', i, flush=True)\n    time.sleep(0.02)\nsys.exit(3)"
)


def start(log: str | Path, *command: str) -> subprocess.Popen:
    """에이전트처럼 표준 입출력을 UTF-8 로 정한 환경에서 래퍼를 실행합니다."""
    wrapper = [sys.executable, "-m", "ujucluster.agent.taskrun", "exec", "--log", str(log), "--"]
    return subprocess.Popen([*wrapper, *command], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=child_io_env())


def test_exec_writes_the_output_to_the_log_and_the_agent(tmp_path: Path) -> None:
    log = tmp_path / "parts" / "0" / "task.out.log"
    code = "import sys; print('out'); sys.stdout.flush(); print('한글', file=sys.stderr); sys.exit(3)"
    process = start(log, sys.executable, "-c", code)
    output, _ = process.communicate(timeout=60)
    assert process.returncode == 3
    assert output.decode("utf-8").splitlines() == ["out", "한글"]
    assert log.read_text(encoding="utf-8").splitlines() == ["out", "한글"]


def test_exec_continues_when_the_agent_stops_reading(tmp_path: Path) -> None:
    log = tmp_path / "task.out.log"
    process = start(log, sys.executable, "-c", SLOW_LINES)
    assert process.stdout.readline().startswith(b"line 0")
    process.stdout.close()
    assert process.wait(timeout=60) == 3
    assert log.read_text(encoding="utf-8").splitlines() == [f"line {index}" for index in range(40)]


@pytest.mark.skipif(not os.path.exists("/dev/full"), reason="/dev/full 로 디스크가 가득 찬 상태를 만듭니다")
def test_exec_continues_when_the_log_cannot_be_written() -> None:
    process = start("/dev/full", sys.executable, "-c", SLOW_LINES)
    output, _ = process.communicate(timeout=60)
    lines = output.decode("utf-8").splitlines()
    assert process.returncode == 3
    assert [line for line in lines if line.startswith("line")] == [f"line {index}" for index in range(40)]
    assert sum(line.startswith("[warning] Cannot write to the log file any more") for line in lines) == 1


def test_exec_says_why_it_could_not_start(tmp_path: Path) -> None:
    log = tmp_path / "task.out.log"
    process = start(log, str(tmp_path / "missing"))
    output, _ = process.communicate(timeout=60)
    assert process.returncode == 1
    assert output.startswith(b"[failed] Cannot run the command: ")
    assert log.read_bytes() == output

    (tmp_path / "file").touch()
    process = start(tmp_path / "file" / "task.out.log", sys.executable, "-c", "print('not reached')")
    output, _ = process.communicate(timeout=60)
    assert process.returncode == 1
    assert output.startswith(b"[failed] Cannot open the log file: ") and b"not reached" not in output
