"""에이전트가 맡은 태스크의 시도 하나입니다. 프로세스를 지켜보고 조정자에 보낼 보고를 만듭니다."""

from __future__ import annotations

import json
import logging
import re

from ..states import TaskError
from .launcher import Handle
from .taskrun import RESULT_PREFIX

#: `uju run -j` 가 출력하는 진행 상황입니다(:class:`uju.run.pool.Pool`). 끝난 샤드의 수와 전체 샤드의 수를 읽습니다.
_PROGRESS = re.compile(r"progress: (\d+)/(\d+) shards done")

log = logging.getLogger("ujucluster.agent")


class Attempt:
    """태스크 하나를 한 번 실행한 것입니다. 조정자가 같은 태스크를 다시 맡기면 시도 번호가 달라집니다."""

    def __init__(self, task_id: int, number: int) -> None:
        self.task_id = task_id
        self.number = number
        #: 실행 중인 프로세스입니다. 시작하지 못한 시도는 `None` 입니다.
        self.handle: Handle | None = None
        #: 끝난 시도의 결과입니다. 보고에 그대로 넣습니다. 실행 중이면 `None` 입니다.
        self.outcome: dict | None = None

    def fail(self, error: TaskError, message: str) -> None:
        """시작하거나 지켜보지 못한 시도를 실패로 끝냅니다."""
        self.outcome = {"exit_code": None, "error": error, "message": message, "result": None}

    def has_ended(self) -> bool:
        """지금 끝났는지 확인합니다."""
        if self.outcome is None:
            self._check_exit()
        return self.outcome is not None

    def report(self) -> dict:
        """하트비트의 `tasks` 항목입니다."""
        report = {"id": self.task_id, "attempt": self.number}
        report |= {"state": "exited", **self.outcome} if self.has_ended() else {"state": "running"}
        if self.handle is not None:
            lines = self.handle.lines()
            report["log_tail"] = "".join(lines)
            if progress := _progress_in(lines):
                report["progress"] = progress
        return report

    def _check_exit(self) -> None:
        """프로세스가 끝났으면 결과를 적습니다.

        핸들을 쓸 수 없게 된 시도는 실패로 끝냅니다(Windows 오류 6 등). 예외를 그대로 올리면 이 시도 하나 때문에
        하트비트를 보내지 못해, 노드가 끊긴 것으로 보이고 다른 태스크의 결과도 보고하지 못합니다.
        """
        try:
            code = self.handle.poll()
        except Exception as error:
            log.exception(
                "Cannot check the state of task %s. Reporting it as failed and trying to terminate it."
                " → If the same error repeats, restart the agent scheduled task on this node.",
                self.task_id,
            )
            self.kill()
            self.handle.abandon()
            self.fail(
                TaskError.LAUNCH_FAILED,
                f"The agent could not check the state of the running task process: {error}."
                " If the process is still there, terminate it on the node and run again.",
            )
            return
        if code is not None:
            self.handle.wait_output(timeout=5)
            self.outcome = {"exit_code": code, "error": "", "message": "", "result": _result_in(self.handle.lines())}

    def kill(self) -> None:
        """프로세스와 그 자식을 종료합니다. 종료하지 못하면 로그에 남깁니다."""
        if self.handle is None:
            return
        try:
            self.handle.kill()
        except Exception:
            log.exception(
                "Cannot terminate the process of task %s. → Check for leftover uju processes in Task Manager on "
                "the node.",
                self.task_id,
            )


def _progress_in(lines: list[str]) -> list[int] | None:
    """출력에서 마지막 진행 상황 `[끝난 샤드 수, 전체 샤드 수]` 를 찾습니다. 없으면 `None` 입니다."""
    for line in reversed(lines):
        if found := _PROGRESS.search(line):
            return [int(found[1]), int(found[2])]
    return None


def _result_in(lines: list[str]) -> object:
    """`plan` 이 출력한 결과를 찾습니다. 없거나 읽을 수 없으면 `None` 입니다."""
    line = next((line for line in reversed(lines) if line.startswith(RESULT_PREFIX)), None)
    if line is None:
        return None
    try:
        return json.loads(line.removeprefix(RESULT_PREFIX))
    except ValueError:
        return None
