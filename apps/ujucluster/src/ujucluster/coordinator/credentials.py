"""사용자 자격 증명의 보관과 노드 사이의 재암호화입니다(README 「Credentials」).

비밀번호는 노드마다 그 노드의 공개 키로 암호화한 암호문만 보관합니다. 조정자는 복호화하지 못합니다. 원문은
:meth:`Credentials.register` 안에서만 메모리에 있습니다. 새로 승인한 노드용 암호문은 이미 암호문을 가진 노드가 복호화해
다시 암호화합니다.
"""

from __future__ import annotations

import base64
from collections.abc import Callable

from ..crypto import encrypt_for
from ..errors import ClusterError, ConflictError
from ..states import JOB_ASSIGNABLE, JobState
from .policy import Policy, account_key
from .progress import advance
from .store import Store, Transaction, one_of
from .views import audit_view

#: 비밀번호가 맞는지 확인하는 함수입니다(계정, 비밀번호). 틀리면 `UnauthorizedError` 를 발생시킵니다.
Verifier = Callable[[str, str], None]

#: 암호문을 가진 승인 노드가 하나도 남지 않은 자격 증명의 무효 사유입니다.
NO_SEALED_NODE = (
    "No approved node holds the ciphertext of this credential (the last node was removed or the node key changed)"
)


class Credentials:
    """사용자가 자기 자격 증명을 등록하고 지우고 조회합니다."""

    def __init__(self, store: Store, policy: Policy, verify: Verifier | None = None) -> None:
        self._store = store
        self._policy = policy
        self._verify = verify

    def register(self, account: str, password: str) -> dict:
        """비밀번호를 승인된 노드마다 그 노드의 공개 키로 암호화해 저장합니다. 원문은 저장하지 않습니다.

        확인할 수 있으면(`[coordinator] ldap_url`) 먼저 비밀번호를 확인합니다. 틀린 비밀번호를 저장하면 노드들이 그
        비밀번호로 로그온하다 계정이 잠길 수 있습니다.
        """
        owner = account_key(account)
        if not password:
            raise ClusterError("The password is empty.")
        if self._verify is not None:
            self._verify(account, password)
        with self._store.tx() as tx:
            nodes = tx.all("SELECT name, public_key, oaep_hash FROM nodes WHERE approved = 1")
            if not nodes:
                raise ConflictError(
                    "No node is approved, so the credential cannot be encrypted.\n  → An admin must approve a node "
                    "first."
                )
            _forget(tx, owner)
            tx.insert("credential_status", owner=owner, valid=True, registered_at=tx.now, last_used=tx.now)
            for node in nodes:
                sealed = encrypt_for(node["public_key"], password.encode("utf-8"), node["oaep_hash"])
                tx.insert("credentials", owner=owner, node=node["name"], ciphertext=sealed, created_at=tx.now)
            _resume_jobs(tx, owner)
            tx.audit("credential_set", actor=owner, owner=owner, detail=f"{len(nodes)} nodes")
        return self.info(account)

    def delete(self, account: str, owner: str = "") -> None:
        """자격 증명을 지웁니다. 다른 사람의 것은 관리자만 지웁니다."""
        actor = account_key(account)
        target = account_key(owner) or actor
        if target != actor:
            self._policy.require_admin(account)
        with self._store.tx() as tx:
            _forget(tx, target)
            _hold_jobs(tx, target, "The credential was deleted.")
            tx.audit("credential_delete", actor=actor, owner=target)

    def info(self, account: str) -> dict:
        """자격 증명의 상태와, 노드가 그것을 복호화한 최근 기록 50건입니다."""
        owner = account_key(account)
        with self._store.tx() as tx:
            status = tx.one("SELECT * FROM credential_status WHERE owner = ?", (owner,))
            nodes = tx.all("SELECT node FROM credentials WHERE owner = ? ORDER BY node", (owner,))
            events = tx.all(
                "SELECT * FROM audit WHERE owner = ? AND event IN ('decrypt', 'rewrap') ORDER BY id DESC LIMIT 50",
                (owner,),
            )
        return {
            "owner": owner,
            "registered": status is not None,
            "valid": bool(status and status["valid"]),
            "reason": status["reason"] if status else "",
            "registered_at": status["registered_at"] if status else None,
            "last_used": status["last_used"] if status else None,
            "nodes": [row["node"] for row in nodes],
            "decrypts": [audit_view(row) for row in events],
        }


def first_state(tx: Transaction, owner: str) -> tuple[JobState, str]:
    """새로 제출한 작업의 상태와 메시지입니다. 쓸 수 있는 자격 증명이 없으면 등록할 때까지 기다립니다."""
    status = tx.one("SELECT valid, reason FROM credential_status WHERE owner = ?", (owner,))
    if status is None:
        return JobState.CREDENTIAL_REQUIRED, "Assignment starts once the credential is registered."
    if not status["valid"]:
        return JobState.CREDENTIAL_REQUIRED, (
            f"Waiting because the credential is invalid: {status['reason']}. Assignment starts once it is registered "
            "again."
        )
    return JobState.QUEUED, ""


def is_valid(tx: Transaction, owner: str) -> bool:
    """쓸 수 있는 자격 증명이 있는지 확인합니다."""
    return tx.one("SELECT 1 FROM credential_status WHERE owner = ? AND valid = 1", (owner,)) is not None


def invalidate(tx: Transaction, owner: str, *, node: str, reason: str) -> None:
    """로그온에 실패한 자격 증명을 무효로 바꿉니다. 다른 노드가 같은 비밀번호로 로그온하다 계정이 잠기지 않게 합니다."""
    tx.execute("UPDATE credential_status SET valid = 0, reason = ? WHERE owner = ?", (reason, owner))
    _hold_jobs(tx, owner, "Logon failed. Register the credential again.")
    tx.audit("credential_invalid", node=node, owner=owner, detail=reason)


def drop_node(tx: Transaction, node: str) -> None:
    """지웠거나 키가 바뀐 노드의 암호문을 지웁니다. 이 노드에 맡겼던 재암호화는 다른 노드가 이어받습니다.

    암호문을 가진 승인 노드가 하나도 남지 않은 자격 증명은 아무 노드도 복호화하지 못합니다. 무효로 바꾸고 소유자에게
    다시 등록하라고 안내합니다.
    """
    tx.execute("DELETE FROM credentials WHERE node = ?", (node,))
    tx.execute("DELETE FROM rewraps WHERE target_node = ?", (node,))
    tx.execute("UPDATE rewraps SET source_node = '' WHERE source_node = ?", (node,))
    unsealed = tx.all(
        "SELECT owner FROM credential_status AS status WHERE valid = 1 AND NOT EXISTS ("
        "SELECT 1 FROM credentials JOIN nodes ON nodes.name = credentials.node AND nodes.approved = 1 "
        "WHERE credentials.owner = status.owner)"
    )
    for row in unsealed:
        owner = row["owner"]
        tx.execute("UPDATE credential_status SET valid = 0, reason = ? WHERE owner = ?", (NO_SEALED_NODE, owner))
        tx.execute("DELETE FROM rewraps WHERE owner = ?", (owner,))
        _hold_jobs(tx, owner, f"{NO_SEALED_NODE}. Register it again with `ujucluster creds set`.")
        tx.audit("credential_invalid", node=node, owner=owner, detail=NO_SEALED_NODE)


def expire(tx: Transaction, retention: float) -> None:
    """`retention` 초 동안 쓰지 않은 자격 증명을 지웁니다."""
    for row in tx.all("SELECT owner FROM credential_status WHERE last_used < ?", (tx.now - retention,)):
        _forget(tx, row["owner"])
        _hold_jobs(tx, row["owner"], "Deleted a credential that was unused for a long time.")
        tx.audit("credential_expired", owner=row["owner"])


def _forget(tx: Transaction, owner: str) -> None:
    for table in ("credentials", "rewraps", "credential_status"):
        tx.execute(f"DELETE FROM {table} WHERE owner = ?", (owner,))


def _hold_jobs(tx: Transaction, owner: str, reason: str) -> None:
    """그 사람의 작업에 새 태스크를 배정하지 않게 합니다. 실행 중인 태스크는 그대로 둡니다."""
    tx.execute(
        f"UPDATE jobs SET state = ?, message = ? WHERE owner = ? AND {one_of('state', JOB_ASSIGNABLE)}",
        (JobState.CREDENTIAL_REQUIRED, reason, owner),
    )


def _resume_jobs(tx: Transaction, owner: str) -> None:
    """자격 증명을 기다리던 작업을 이어서 배정합니다."""
    waiting = tx.all("SELECT * FROM jobs WHERE owner = ? AND state = ?", (owner, JobState.CREDENTIAL_REQUIRED))
    for job in waiting:
        state = JobState.RUNNING if job["started_at"] else JobState.QUEUED
        tx.update("jobs", job["id"], state=state, message="")
        advance(tx, job["id"])


# =============================================================================
# 재암호화
# =============================================================================


def request_rewraps(tx: Transaction, node: str) -> None:
    """새로 승인한 노드용 암호문을 만들도록 예약합니다."""
    tx.execute(
        "INSERT OR IGNORE INTO rewraps (target_node, owner) SELECT ?, owner FROM credential_status WHERE valid = 1",
        (node,),
    )


def assign_rewraps(tx: Transaction, node: str, *, resend_after: float) -> list[dict]:
    """이 노드가 복호화해 새 노드용으로 다시 암호화할 자격 증명입니다.

    다른 노드에 이미 맡긴 것은 `resend_after` 초가 지나도 결과가 없을 때만 넘겨받습니다.
    """
    rows = tx.all(
        "SELECT rewraps.target_node, rewraps.owner, sealed.ciphertext, target.public_key, target.oaep_hash "
        "FROM rewraps "
        "JOIN credentials AS sealed ON sealed.owner = rewraps.owner AND sealed.node = :node "
        "JOIN nodes AS target ON target.name = rewraps.target_node AND target.approved = 1 "
        "WHERE rewraps.target_node != :node "
        "AND (rewraps.source_node IN ('', :node) OR rewraps.sent_at < :expired)",
        {"node": node, "expired": tx.now - resend_after},
    )
    for row in rows:
        tx.execute(
            "UPDATE rewraps SET source_node = ?, sent_at = ? WHERE target_node = ? AND owner = ?",
            (node, tx.now, row["target_node"], row["owner"]),
        )
    return [
        {
            "owner": row["owner"],
            "ciphertext": base64.b64encode(row["ciphertext"]).decode("ascii"),
            "target_node": row["target_node"],
            "target_public_key": row["public_key"],
            "oaep_hash": row["oaep_hash"],
        }
        for row in rows
    ]


def store_rewrap(tx: Transaction, source: str, item: dict) -> None:
    """노드가 다시 암호화한 암호문을 저장합니다. 맡기지 않은 것은 저장하지 않고 경고로 기록합니다."""
    owner, target = account_key(item["owner"]), item["target_node"].upper()
    requested = tx.execute(
        "DELETE FROM rewraps WHERE target_node = ? AND owner = ? AND source_node = ?", (target, owner, source)
    ).rowcount
    if not requested:
        tx.audit("rewrap", node=source, owner=owner, detail=f"Unrequested re-encryption → {target}", alert=True)
        return
    tx.execute("DELETE FROM credentials WHERE owner = ? AND node = ?", (owner, target))
    ciphertext = base64.b64decode(item["ciphertext"])
    tx.insert("credentials", owner=owner, node=target, ciphertext=ciphertext, created_at=tx.now)
    tx.audit("rewrap", node=source, owner=owner, detail=f"→ {target}")


def record_decrypt(tx: Transaction, node: str, item: dict) -> None:
    """노드가 자격 증명을 복호화했다는 보고를 기록합니다. 배정하지 않은 태스크의 것이면 경고로 기록합니다."""
    task = tx.one(
        "SELECT tasks.node, tasks.attempt, tasks.job_id, jobs.owner FROM tasks JOIN jobs ON jobs.id = tasks.job_id "
        "WHERE tasks.id = ?",
        (item["task_id"],),
    )
    assigned = task is not None and (task["node"], task["attempt"]) == (node, item["attempt"])
    tx.audit(
        "decrypt",
        node=node,
        owner=task["owner"] if task else "",
        job_id=task["job_id"] if task else None,
        task_id=item["task_id"],
        detail="" if assigned else "Decryption that does not match an assignment",
        alert=not assigned,
    )
