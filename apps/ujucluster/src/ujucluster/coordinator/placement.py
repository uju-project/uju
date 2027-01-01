"""어느 노드가 어느 작업의 태스크를 받는지 정하는 규칙입니다.

노드는 한 번에 태스크 하나만 실행합니다. 노드 안의 병렬 계산은 `uju run -j` 가 맡습니다.
"""

from __future__ import annotations

import base64
import sqlite3

from .. import __version__
from ..states import JOB_ASSIGNABLE, JobState, NodeAdminState, TaskKind, TaskState
from .leases import is_ours, load_leases
from .policy import Policy
from .progress import IS_ACTIVE, stored_plan
from .store import Transaction, one_of
from .views import listed_nodes, task_slice


def assignable_jobs(tx: Transaction) -> list[sqlite3.Row]:
    """태스크를 배정할 수 있는 작업을 배정하는 순서(우선순위, 제출 순서)로 반환합니다."""
    return tx.all(f"SELECT * FROM jobs WHERE {one_of('state', JOB_ASSIGNABLE)} ORDER BY priority DESC, id")


def approved_nodes(tx: Transaction) -> list[str]:
    """승인된 노드의 이름입니다."""
    return [row["name"] for row in tx.all("SELECT name FROM nodes WHERE approved = 1 ORDER BY name")]


def accepts(job: sqlite3.Row, node: sqlite3.Row) -> bool:
    """작업이 지정한 노드와 고정한 uju 버전에 이 노드가 맞는지 확인합니다."""
    listed = listed_nodes(job)
    return (not listed or node["name"] in listed) and job["uju_version"] in ("", node["uju_version"])


def candidates(tx: Transaction, job: sqlite3.Row) -> list[sqlite3.Row]:
    """이 작업의 태스크를 받을 수 있는 승인 노드입니다. 노드의 지금 상태는 보지 않습니다."""
    return [node for node in tx.all("SELECT * FROM nodes WHERE approved = 1") if accepts(job, node)]


def not_ready_reason(policy: Policy, node: sqlite3.Row, now: float) -> str:
    """노드가 지금 태스크를 받지 못하는 이유입니다. 받을 수 있으면 빈 문자열입니다.

    실행 중인 태스크가 있는지와 HPC Pack 이 쓰고 있는지는 보지 않습니다.
    """
    if not node["approved"]:
        return "not approved"
    if node["admin_state"] != NodeAdminState.ONLINE:
        return node["admin_state"]
    if not policy.is_connected(node, now):
        return "disconnected"
    if node["agent_version"] != __version__:
        return f"agent {node['agent_version'] or '?'}, coordinator {__version__}"
    return ""


def is_busy(tx: Transaction, node: str) -> bool:
    """노드가 태스크를 실행하고 있는지 확인합니다."""
    return tx.one(f"SELECT 1 FROM tasks WHERE node = ? AND {IS_ACTIVE}", (node,)) is not None


def next_task(tx: Transaction, job: sqlite3.Row, node: sqlite3.Row) -> sqlite3.Row | None:
    """이 작업에서 이 노드에 줄 태스크입니다. 줄 것이 없으면 `None` 입니다.

    한 작업의 대기 태스크는 언제나 한 종류입니다. 앞 단계가 모두 끝나야 다음 단계의 태스크를 만들기 때문입니다.
    """
    if not accepts(job, node) or _sealed_credential(tx, job, node) is None:
        return None
    if nodes_in_use(tx, job) >= job["node_count"]:
        return None
    return tx.one(
        "SELECT * FROM tasks WHERE job_id = ? AND state = ? ORDER BY idx LIMIT 1", (job["id"], TaskState.QUEUED)
    )


def nodes_in_use(tx: Transaction, job: sqlite3.Row) -> int:
    """작업의 태스크를 실행하고 있는 노드 수입니다."""
    return tx.one(f"SELECT COUNT(*) AS n FROM tasks WHERE job_id = ? AND {IS_ACTIVE}", (job["id"],))["n"]


def _sealed_credential(tx: Transaction, job: sqlite3.Row, node: sqlite3.Row) -> bytes | None:
    """이 노드의 공개 키로 암호화한 소유자의 자격 증명입니다. 유효한 것이 없으면 `None` 입니다."""
    row = tx.one(
        "SELECT ciphertext FROM credentials JOIN credential_status USING (owner) WHERE owner = ? AND node = ? "
        "AND valid = 1",
        (job["owner"], node["name"]),
    )
    return row["ciphertext"] if row else None


def assign(tx: Transaction, policy: Policy, node: sqlite3.Row) -> dict | None:
    """노드가 비어 있으면 태스크 하나를 배정하고 에이전트에 보낼 명세를 반환합니다."""
    name = node["name"]
    if not_ready_reason(policy, node, tx.now) or not is_ours(policy, load_leases(tx), name) or is_busy(tx, name):
        return None
    for job in assignable_jobs(tx):
        task = next_task(tx, job, node)
        if task is not None:
            return _dispatch(tx, job, task, node)
    return None


def _dispatch(tx: Transaction, job: sqlite3.Row, task: sqlite3.Row, node: sqlite3.Row) -> dict:
    """태스크를 노드에 배정한 것으로 적고, 에이전트가 명령행을 만들 값과 자격 증명을 반환합니다.

    명령행은 보내지 않습니다. 에이전트가 고정 템플릿(`ujucluster.agent.commands`)으로 만듭니다.
    """
    attempt = task["attempt"] + 1
    tx.update("tasks", task["id"], state=TaskState.DISPATCHED, node=node["name"], attempt=attempt, dispatched_at=tx.now)
    if job["state"] == JobState.QUEUED:
        tx.update("jobs", job["id"], state=JobState.RUNNING, started_at=tx.now)
    tx.execute("UPDATE credential_status SET last_used = ? WHERE owner = ?", (tx.now, job["owner"]))
    tx.audit(
        "dispatch",
        node=node["name"],
        owner=job["owner"],
        job_id=job["id"],
        task_id=task["id"],
        detail=f"{task['kind']} {task['idx']} attempt {attempt}",
    )
    spec = {
        "task_id": task["id"],
        "attempt": attempt,
        "job_id": job["id"],
        "kind": task["kind"],
        "index": task["idx"],
        "owner": job["owner"],
        "work_dir": job["work_dir"],
        "out_dir": job["out_dir"],
        "axis": job["axis"],
        "slice": task_slice(task),
        "build_dir": job["build_dir"],
        "pieces": job["pieces"],
        "retry_target": task["target"],
        "jobs": job["jobs_arg"],
        "force": bool(job["force"]),
        "credential": base64.b64encode(_sealed_credential(tx, job, node)).decode("ascii"),
    }
    if task["kind"] == TaskKind.MERGE:
        plan = stored_plan(tx, job["id"])
        spec |= {"policies": plan.policies, "scenarios": plan.scenarios}
    return spec
