"""배정되지 않는 작업에 그 이유를 적습니다.

받을 노드가 없는 작업을 실패로 끝내지 않습니다. 관리자가 노드를 다시 승인하거나 맞는 버전을 다시 배포하면 이어서 배정할
수 있기 때문입니다.
"""

from __future__ import annotations

import sqlite3

from .. import __version__
from ..states import TaskState
from .leases import is_ours, load_leases
from .placement import approved_nodes, assignable_jobs, candidates
from .policy import Policy
from .store import Transaction
from .views import listed_nodes


def note_waits(tx: Transaction, policy: Policy, borrow_blocker: str) -> None:
    """대기 태스크가 있는 작업마다 기다리는 이유를 메시지에 적습니다. 받을 노드가 생긴 작업의 메시지는 지웁니다.

    배정할 수 있는 상태의 작업에는 다른 메시지가 없으므로 그대로 바꿔 적습니다. `borrow_blocker` 는 HPC Pack 에서 노드를
    빌리지 못한 이유입니다(`ujucluster.coordinator.sharing`).
    """
    for job in assignable_jobs(tx):
        waiting = tx.one("SELECT 1 FROM tasks WHERE job_id = ? AND state = ?", (job["id"], TaskState.QUEUED))
        reason = _wait_reason(tx, policy, job, borrow_blocker) if waiting else ""
        if job["message"] != reason:
            tx.update("jobs", job["id"], message=reason)


def _wait_reason(tx: Transaction, policy: Policy, job: sqlite3.Row, borrow_blocker: str) -> str:
    """이 작업의 태스크를 받을 수 있는 노드가 하나도 없으면 그 이유를, 있으면 빈 문자열을 반환합니다."""
    nodes = candidates(tx, job)
    if not nodes:
        listed = listed_nodes(job)
        if listed and not set(listed).intersection(approved_nodes(tx)):
            return _listed_nodes_gone(job)
        return _pinned_version_gone(job) if job["uju_version"] else ""
    if all(node["agent_version"] != __version__ for node in nodes):
        return _AGENTS_DIFFER
    leases = load_leases(tx)
    if not any(is_ours(policy, leases, node["name"]) for node in nodes):
        return _in_use_by_hpcpack(borrow_blocker)
    return ""


def _listed_nodes_gone(job: sqlite3.Row) -> str:
    return (
        f"None of the given nodes ({job['nodes']}) is approved, so the remaining tasks cannot be assigned → Approve "
        "those nodes again, or cancel the job and submit it again with other nodes."
    )


def _pinned_version_gone(job: sqlite3.Row) -> str:
    pin = job["uju_version"]
    return (
        f"No approved node reports uju {pin}, so the remaining tasks cannot be assigned → Deploy uju {pin} to the "
        "nodes again, or cancel the job and compute from the start on the current version with "
        f"`ujucluster resubmit {job['id']} --force`."
    )


#: 노드를 조정자보다 먼저 올린 경우도 있으므로 두 방향을 모두 안내합니다.
_AGENTS_DIFFER = (
    f"No node agent runs the same ujucluster {__version__} as the coordinator, so the remaining tasks cannot be "
    "assigned → Bring the coordinator and the node agents to the same version. If the agents are newer than the "
    "coordinator, deploy the coordinator again at that version; if they are older, deploy ujucluster "
    f"{__version__} to the nodes again (the Agent column of `ujucluster nodes`)."
)


def _in_use_by_hpcpack(borrow_blocker: str) -> str:
    message = (
        "All nodes that could take the remaining tasks are in use by HPC Pack → When HPC Pack has no queued jobs and "
        "a node is idle, the coordinator takes that node offline in HPC Pack and assigns to it (states 'HPC Pack' and "
        "'Borrowing' in `ujucluster nodes`)."
    )
    return f"{message}\n  Why no node is borrowed now: {borrow_blocker}" if borrow_blocker else message
