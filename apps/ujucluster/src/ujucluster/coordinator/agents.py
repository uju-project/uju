"""노드 에이전트의 하트비트를 처리합니다.

에이전트는 몇 초마다 노드의 사실과 태스크의 상태를 보고하고, 응답으로 할 일을 받습니다. 두 메시지의 모양은 같은
ujucluster 버전끼리만 맞춥니다. 버전이 다른 노드에는 태스크를 배정하지 않습니다.
"""

from __future__ import annotations

import sqlite3

from uju.cli.output import FAIL
from uju.run.manifest import EXIT_PARTIAL

from ..errors import NotFoundError
from ..states import TaskError, TaskKind, TaskState
from . import credentials
from .nodes import settle_drain
from .placement import assign
from .policy import Policy
from .progress import IS_ACTIVE, advance, find_job, is_pair, record_plan
from .store import Store, Transaction

#: 태스크마다 보관하는 출력 끝부분의 최대 글자 수입니다.
LOG_TAIL_CHARS = 64 * 1024

#: 하트비트의 `facts` 에서 `nodes` 테이블에 적는 항목입니다. 읽지 못한 항목은 보고에 없고, 앞서 적은 값을 둡니다.
_FACTS = ("cores", "memory_total", "memory_available", "uju_version", "agent_version")


class Agents:
    """에이전트의 보고를 반영하고 할 일을 정합니다."""

    def __init__(self, store: Store, policy: Policy) -> None:
        self._store = store
        self._policy = policy

    def heartbeat(self, name: str, report: dict) -> dict:
        """하트비트 하나를 처리하고, 그 노드가 할 일을 반환합니다.

        `report` 의 모양::

            {"facts": {...},
             "tasks": [{"id", "attempt", "state", "exit_code", "error", "message", "result", "log_tail", "progress"}],
             "decrypts": [{"task_id", "attempt"}],
             "rewraps": [{"owner", "target_node", "ciphertext"}]}

        `tasks` 의 `state` 는 실행 중이면 `running`, 끝났으면 `exited` 입니다. 에이전트는 맡은 태스크를 모두 보고합니다.
        보고에 없는 태스크는 에이전트가 잃은 것으로 봅니다.

        응답의 `start` 는 시작할 태스크, `cancel` 은 종료할 태스크, `stale` 은 다른 노드로 넘어가 종료할 지난 시도,
        `rewrap` 은 다시 암호화할 자격 증명입니다. 승인하지 않은 노드에는 `stale` 만 보냅니다.
        """
        name = name.upper()
        with self._store.tx() as tx:
            if tx.one("SELECT 1 FROM nodes WHERE name = ?", (name,)) is None:
                raise NotFoundError(f"Node {name} is not enrolled. The agent must enroll first.")
            _record_facts(tx, name, report["facts"])
            stale = self._record_tasks(tx, name, report["tasks"])
            for item in report["decrypts"]:
                credentials.record_decrypt(tx, name, item)
            for item in report["rewraps"]:
                credentials.store_rewrap(tx, name, item)
            settle_drain(tx, name)
            response = {"approved": False, "start": [], "cancel": [], "stale": stale, "rewrap": []}
            node = tx.one("SELECT * FROM nodes WHERE name = ?", (name,))
            if node["approved"]:
                canceled = tx.all(
                    f"SELECT id FROM tasks WHERE node = ? AND cancel_requested = 1 AND {IS_ACTIVE}", (name,)
                )
                spec = assign(tx, self._policy, node)
                response |= {
                    "approved": True,
                    "start": [spec] if spec else [],
                    "cancel": [row["id"] for row in canceled],
                    "rewrap": credentials.assign_rewraps(tx, name, resend_after=self._policy.node_loss_timeout),
                }
        return response

    def _record_tasks(self, tx: Transaction, node: str, reports: list[dict]) -> list[dict]:
        """태스크 보고를 반영하고, 종료시켜야 할 지난 시도를 반환합니다.

        노드가 끊긴 동안 다른 노드로 넘어간 태스크입니다. 같은 산출물 폴더에 두 프로세스가 쓰지 않도록 종료를
        요청합니다.
        """
        tasks = {
            (task["id"], task["attempt"]): task
            for task in tx.all(f"SELECT * FROM tasks WHERE node = ? AND {IS_ACTIVE}", (node,))
        }
        stale = []
        for report in reports:
            task = tasks.pop((report["id"], report["attempt"]), None)
            if task is not None:
                _record_output(tx, task, report)
                if report["state"] == "exited":
                    _record_exit(tx, node, task, report)
                elif task["state"] == TaskState.DISPATCHED:
                    tx.update("tasks", task["id"], state=TaskState.RUNNING, started_at=tx.now)
            elif report["state"] == "running":
                stale.append({"id": report["id"], "attempt": report["attempt"]})
        for task in tasks.values():
            self._record_missing(tx, task)
        return stale

    def _record_missing(self, tx: Transaction, task: sqlite3.Row) -> None:
        """에이전트가 보고하지 않은 태스크를 정리합니다. 배정 응답을 받지 못했을 수 있는 태스크는 다시 배정합니다."""
        if task["state"] == TaskState.RUNNING:
            tx.update(
                "tasks",
                task["id"],
                state=TaskState.FAILED,
                message="The agent does not have this task (agent restart or node reboot).",
                ended_at=tx.now,
            )
        elif tx.now - task["dispatched_at"] > self._policy.dispatch_timeout:
            tx.update("tasks", task["id"], state=TaskState.QUEUED, node="", dispatched_at=None)
        advance(tx, task["job_id"])


def _record_facts(tx: Transaction, node: str, facts: dict) -> None:
    columns = ", ".join(f"{fact} = COALESCE(:{fact}, {fact})" for fact in _FACTS)
    tx.execute(
        f"UPDATE nodes SET last_seen = :now, {columns} WHERE name = :node",
        {**{fact: facts.get(fact) for fact in _FACTS}, "now": tx.now, "node": node},
    )


def _record_output(tx: Transaction, task: sqlite3.Row, report: dict) -> None:
    """태스크 출력의 끝부분과, 실행 중인 구간의 진행 상황(끝난 샤드 수 / 전체 샤드 수)을 적습니다."""
    if report.get("log_tail"):
        tx.update("tasks", task["id"], log_tail=report["log_tail"][-LOG_TAIL_CHARS:])
    if is_pair(report.get("progress")):
        done, total = report["progress"]
        tx.update("tasks", task["id"], progress=f"{done}/{total}")


def _record_exit(tx: Transaction, node: str, task: sqlite3.Row, report: dict) -> None:
    """끝난 태스크의 결과를 적고 작업을 다음 단계로 옮깁니다."""
    if report.get("error") == TaskError.LOGON_FAILED:
        # 태스크의 잘못이 아니므로 대기열로 돌립니다. 소유자가 자격 증명을 다시 등록하면 이어서 배정합니다.
        reason = report["message"] or "Logon failed"
        tx.update("tasks", task["id"], state=TaskState.QUEUED, node="", dispatched_at=None, message=reason)
        credentials.invalidate(tx, find_job(tx, task["job_id"])["owner"], node=node, reason=reason)
    else:
        state, message = _judge_exit(tx, task, report)
        tx.update("tasks", task["id"], state=state, exit_code=report.get("exit_code"), message=message, ended_at=tx.now)
    advance(tx, task["job_id"])


def _judge_exit(tx: Transaction, task: sqlite3.Row, report: dict) -> tuple[TaskState, str]:
    """끝난 태스크의 상태와 메시지입니다. 끝난 `plan` 은 결과로 `run` 태스크를 만듭니다."""
    if task["cancel_requested"]:
        return TaskState.CANCELED, "Canceled."
    if report.get("error"):
        return TaskState.FAILED, report["message"] or report["error"]
    code = report["exit_code"]
    if code == EXIT_PARTIAL and task["kind"] != TaskKind.PLAN:
        return TaskState.FINISHED, "Some policies failed (failed_policies in shard.json)."
    if code != 0:
        return TaskState.FAILED, _failure_line(report.get("log_tail") or "") or f"exit code {code}"
    if task["kind"] == TaskKind.PLAN:
        problem = record_plan(tx, task, report.get("result"))
        if problem:
            return TaskState.FAILED, problem
    return TaskState.FINISHED, ""


def _failure_line(output: str) -> str:
    """출력의 마지막 `[failed]` 줄과 그 아래 들여 쓴 안내를 한 줄로 이어 반환합니다. 없으면 빈 문자열입니다."""
    lines = output.splitlines()
    start = max((number for number, line in enumerate(lines) if line.startswith(FAIL)), default=None)
    if start is None:
        return ""
    reason = [lines[start].removeprefix(FAIL)]
    for line in lines[start + 1 :]:
        if not line.strip() or not line[0].isspace():
            break
        reason.append(line)
    return " ".join(line.strip() for line in reason).strip()
