"""태스크 상태에서 작업 상태를 정하는 규칙입니다.

작업은 구간을 나누는 `plan` 하나로 시작하고, 그 결과로 `run` 을 구간마다 하나씩 만들고, 모두 끝나면 `merge` 하나로
합칩니다. 일부 계약이 실패해 끝난 작업은 `retry` 로 그 계약만 다시 계산합니다. 작업 상태는 태스크 상태에서 정하므로,
태스크를 바꾼 뒤에는 언제나 :func:`advance` 를 호출합니다.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import asdict, dataclass, fields

from uju.run.manifest import EXIT_PARTIAL

from .. import __version__
from ..errors import NotFoundError
from ..states import JOB_ENDED, TASK_ACTIVE, TASK_ENDED, JobState, TaskKind, TaskState
from .store import Transaction, one_of

#: 노드에서 실행하고 있는 태스크라는 SQL 조건입니다.
IS_ACTIVE = one_of("state", TASK_ACTIVE)

#: 노드가 끊겨 태스크를 잃었을 때 다른 노드에서 다시 실행하는 횟수입니다.
MAX_AUTO_RETRIES = 1


@dataclass(frozen=True)
class Plan:
    """`plan` 태스크의 결과입니다. 노드의 실행 래퍼(`ujucluster.agent.taskrun`)가 정합니다."""

    #: 구간을 나눈 축(`policies` 또는 `scenarios`)입니다.
    axis: str
    #: 구간마다의 `[시작, 끝]` 입니다.
    slices: list[list[int]]
    #: `uju.toml` 의 `[run]` 이 정한 실행 구간입니다. 병합이 이 구간을 덮는지 확인합니다.
    policies: list[int]
    scenarios: list[int]
    #: 모든 구간이 함께 쓸 빌드 폴더입니다.
    build_dir: str

    @classmethod
    def parse(cls, document: dict) -> Plan | None:
        """실행 래퍼가 보낸 문서를 읽습니다. 모양이 다르면 `None` 입니다."""
        plan = cls(**{field.name: document.get(field.name) for field in fields(cls)})
        well_formed = (
            plan.axis in ("policies", "scenarios")
            and isinstance(plan.slices, list)
            and len(plan.slices) > 0
            and all(is_pair(span) for span in (*plan.slices, plan.policies, plan.scenarios))
            and isinstance(plan.build_dir, str)
        )
        return plan if well_formed else None


def is_pair(value: object) -> bool:
    """0 이상의 정수 둘을 담은 목록인지 확인합니다. 태스크의 출력에서 읽은 값이라 지나치게 큰 수도 거절합니다."""
    return (
        isinstance(value, list) and len(value) == 2 and all(type(item) is int and 0 <= item < 2**53 for item in value)
    )


def find_job(tx: Transaction, job_id: int) -> sqlite3.Row:
    """작업 하나의 행입니다. 없으면 `NotFoundError` 입니다."""
    job = tx.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
    if job is None:
        raise NotFoundError(f"Job {job_id} does not exist.")
    return job


def add_task(
    tx: Transaction,
    job_id: int,
    kind: TaskKind,
    index: int = 0,
    *,
    span: Sequence[int | None] = (None, None),
    target: str = "",
) -> None:
    """태스크 하나를 대기열에 넣습니다."""
    start, stop = span
    tx.insert(
        "tasks",
        job_id=job_id,
        kind=kind,
        idx=index,
        slice_start=start,
        slice_stop=stop,
        target=target,
        state=TaskState.QUEUED,
    )


# =============================================================================
# 작업 상태
# =============================================================================


def advance(tx: Transaction, job_id: int) -> None:
    """태스크 상태에 맞춰 작업을 다음 단계로 옮기거나 끝냅니다."""
    job = find_job(tx, job_id)
    if job["state"] in JOB_ENDED:
        return
    tasks = tx.all("SELECT * FROM tasks WHERE job_id = ? ORDER BY id", (job_id,))
    if job["state"] == JobState.CANCELING:
        if not any(task["state"] in TASK_ACTIVE for task in tasks):
            _finish(tx, job, JobState.CANCELED, job["message"])
        return
    by_kind = {kind: [task for task in tasks if task["kind"] == kind] for kind in TaskKind}
    if by_kind[TaskKind.RETRY]:
        _after_retries(tx, job, by_kind[TaskKind.RETRY])
        return
    [plan] = by_kind[TaskKind.PLAN]
    if plan["state"] == TaskState.FAILED:
        _finish(tx, job, JobState.FAILED, f"Splitting into pieces failed: {plan['message']}")
    elif plan["state"] == TaskState.FINISHED:
        _after_runs(tx, job, by_kind[TaskKind.RUN], by_kind[TaskKind.MERGE])


def _after_retries(tx: Transaction, job: sqlite3.Row, retries: list[sqlite3.Row]) -> None:
    """실패한 계약을 다시 계산하는 태스크가 모두 끝났으면 작업을 끝냅니다."""
    if not _all_ended(retries):
        return
    failed = next((task for task in retries if task["state"] != TaskState.FINISHED), None)
    if failed is None:
        _finish(tx, job, _success_state(retries))
    else:
        _finish(tx, job, JobState.FAILED, f"Recomputing failed policies failed: {failed['message']}")


def _after_runs(tx: Transaction, job: sqlite3.Row, runs: list[sqlite3.Row], merges: list[sqlite3.Row]) -> None:
    """모든 구간이 끝났으면 병합을 시작하고, 병합까지 끝났으면 작업을 끝냅니다."""
    if not _all_ended(runs):
        return
    failed = [str(task["idx"]) for task in runs if task["state"] != TaskState.FINISHED]
    if failed:
        _finish(tx, job, JobState.FAILED, f"Failed pieces: {', '.join(failed)}.")
        return
    if not job["merge"]:
        _finish(tx, job, _success_state(runs))
        return
    if not merges:
        problem = merge_problem(tx, job["id"])
        if problem:
            _finish(tx, job, JobState.FAILED, f"Merge failed: {problem}")
            return
        add_task(tx, job["id"], TaskKind.MERGE)
    elif merges[0]["state"] == TaskState.FINISHED:
        _finish(tx, job, _success_state([*runs, *merges]))
        return
    elif merges[0]["state"] in TASK_ENDED:
        _finish(tx, job, JobState.FAILED, f"Merge failed: {merges[0]['message']}")
        return
    if job["state"] != JobState.CREDENTIAL_REQUIRED:
        tx.update("jobs", job["id"], state=JobState.MERGING)


def _all_ended(tasks: list[sqlite3.Row]) -> bool:
    return all(task["state"] in TASK_ENDED for task in tasks)


def _success_state(tasks: list[sqlite3.Row]) -> JobState:
    """성공한 태스크들로 작업의 마지막 상태를 정합니다. 계산하지 못한 계약이 있으면 일부 실패입니다."""
    partial = any(task["exit_code"] == EXIT_PARTIAL for task in tasks)
    return JobState.PARTIAL if partial else JobState.FINISHED


def _finish(tx: Transaction, job: sqlite3.Row, state: JobState, message: str = "") -> None:
    """작업을 끝내고, 알림을 받기로 한 작업이면 보낼 알림을 적습니다."""
    tx.execute(
        "UPDATE tasks SET state = ?, ended_at = ? WHERE job_id = ? AND state = ?",
        (TaskState.CANCELED, tx.now, job["id"], TaskState.QUEUED),
    )
    tx.update("jobs", job["id"], state=state, message=message, ended_at=tx.now)
    tx.audit("job_end", job_id=job["id"], detail=f"{state} {message}".strip())
    if job["notify"]:
        tx.insert("notifications", job_id=job["id"], created_at=tx.now, next_try_at=tx.now)


# =============================================================================
# 구간 나누기
# =============================================================================


def record_plan(tx: Transaction, task: sqlite3.Row, document: object) -> str:
    """`plan` 의 결과로 `run` 태스크를 만듭니다. 결과를 쓸 수 없으면 그 사유를, 있으면 빈 문자열을 반환합니다."""
    if not isinstance(document, dict):
        return "There is no split result."
    plan = Plan.parse(document)
    if plan is None:
        return (
            f"The plan result has an unexpected shape: {json.dumps(document, ensure_ascii=False)[:200]} → Check in "
            "the Agent column of `ujucluster nodes` that the ujucluster version of this node's agent is the same "
            f"as the coordinator's ({__version__})."
        )
    job_id = task["job_id"]
    for index, span in enumerate(plan.slices):
        add_task(tx, job_id, TaskKind.RUN, index, span=span)
    tx.update("tasks", task["id"], result=json.dumps(asdict(plan)))
    tx.update("jobs", job_id, axis=plan.axis, pieces=len(plan.slices), build_dir=plan.build_dir)
    # 한 작업의 구간들을 서로 다른 코드로 계산하지 않도록, 구간을 나눈 노드의 uju 버전으로 고정합니다. 실패한 계획은
    # 고정하지 않으므로 노드의 uju 를 고친 뒤 다시 실행할 수 있습니다.
    tx.execute(
        "UPDATE jobs SET uju_version = (SELECT uju_version FROM nodes WHERE name = ?) "
        "WHERE id = ? AND uju_version = ''",
        (task["node"], job_id),
    )
    return ""


def stored_plan(tx: Transaction, job_id: int) -> Plan | None:
    """작업의 끝난 `plan` 이 정한 결과입니다. 다른 버전이 남긴 모양이면 `None` 입니다."""
    result = tx.one(
        "SELECT result FROM tasks WHERE job_id = ? AND kind = ? AND state = ?",
        (job_id, TaskKind.PLAN, TaskState.FINISHED),
    )["result"]
    return Plan.parse(json.loads(result))


def merge_problem(tx: Transaction, job_id: int) -> str:
    """저장된 계획으로는 병합할 수 없는 사유입니다. 병합할 수 있으면 빈 문자열입니다."""
    if stored_plan(tx, job_id) is not None:
        return ""
    return (
        f"The split result of job {job_id} has no run pieces (policies or scenarios) to merge. It was split by another "
        "version of ujucluster.\n"
        f"  → Compute from the start on the current version with `ujucluster resubmit {job_id} --force`."
    )


# =============================================================================
# 노드가 잃은 태스크
# =============================================================================


def release_tasks(tx: Transaction, node: str, reason: str) -> None:
    """더 쓸 수 없는 노드의 태스크를 정리합니다.

    처음 잃은 태스크는 다른 노드에서 다시 실행하고, 그 뒤로는 실패입니다.
    """
    tasks = tx.all(f"SELECT * FROM tasks WHERE node = ? AND {IS_ACTIVE}", (node,))
    for task in tasks:
        if task["cancel_requested"]:
            tx.update("tasks", task["id"], state=TaskState.CANCELED, message=reason, ended_at=tx.now)
        elif task["auto_retries"] < MAX_AUTO_RETRIES:
            tx.update(
                "tasks",
                task["id"],
                state=TaskState.QUEUED,
                node="",
                auto_retries=task["auto_retries"] + 1,
                dispatched_at=None,
                message=f"{reason} Running it again on another node.",
            )
        else:
            tx.update("tasks", task["id"], state=TaskState.FAILED, message=reason, ended_at=tx.now)
        advance(tx, task["job_id"])
