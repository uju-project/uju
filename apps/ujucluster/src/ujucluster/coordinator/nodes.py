"""연산 노드의 등록, 승인, 상태입니다."""

from __future__ import annotations

import sqlite3

from cryptography.exceptions import UnsupportedAlgorithm

from .. import __version__
from ..crypto import encrypt_for
from ..errors import ClusterError, NotFoundError
from ..states import NODE_LABELS, HpcLease, NodeAdminState, NodeStatus
from . import credentials
from .leases import Lease, is_ours, load_leases
from .policy import Policy, account_key
from .progress import IS_ACTIVE, release_tasks
from .store import Store, Transaction

#: HPC Pack 과 주고받는 중인 노드의 표시 상태입니다.
_LEASE_STATUS = {HpcLease.REQUESTED: NodeStatus.BORROWING, HpcLease.RETURNING: NodeStatus.RETURNING}


class Nodes:
    """관리자가 노드를 승인하고 상태를 바꿉니다."""

    def __init__(self, store: Store, policy: Policy) -> None:
        self._store = store
        self._policy = policy

    def all(self) -> list[dict]:
        """모든 노드와 화면에 표시할 상태를 이름 순서로 반환합니다."""
        with self._store.tx() as tx:
            return self._views(tx)

    def set_state(self, account: str, name: str, state: str) -> dict:
        """노드를 온라인, 드레인, 오프라인으로 바꿉니다(관리자).

        드레인과 오프라인 노드는 새 태스크를 받지 않고, 실행 중인 태스크는 끝까지 실행합니다. 드레인 노드는 실행 중인
        태스크가 끝나면 오프라인이 됩니다.
        """
        self._policy.require_admin(account)
        if state not in NodeAdminState:
            raise ClusterError(f"The node state must be online, draining or offline: {state}")
        with self._store.tx() as tx:
            name = _enrolled_name(tx, name)
            tx.execute("UPDATE nodes SET admin_state = ? WHERE name = ?", (state, name))
            tx.audit("node_state", actor=account_key(account), node=name, detail=state)
            settle_drain(tx, name)
            return self._view(tx, name)

    def approve(self, account: str, name: str) -> dict:
        """등록을 요청한 노드의 공개 키를 승인합니다(관리자).

        이미 있는 자격 증명을 이 노드용으로도 암호화하게 합니다.
        """
        self._policy.require_admin(account)
        with self._store.tx() as tx:
            name = _enrolled_name(tx, name)
            tx.execute("UPDATE nodes SET approved = 1 WHERE name = ?", (name,))
            credentials.request_rewraps(tx, name)
            tx.audit("node_approve", actor=account_key(account), node=name)
            return self._view(tx, name)

    def remove(self, account: str, name: str) -> None:
        """노드를 목록에서 지웁니다(관리자). 그 노드의 태스크를 정리하고 그 노드용 암호문도 지웁니다."""
        self._policy.require_admin(account)
        with self._store.tx() as tx:
            name = _enrolled_name(tx, name)
            release_tasks(tx, name, "Removed the node from the list.")
            tx.execute("DELETE FROM nodes WHERE name = ?", (name,))
            tx.audit("node_remove", actor=account_key(account), node=name)
            credentials.drop_node(tx, name)

    def enroll(self, name: str, *, public_key: str, key_storage: str, oaep_hash: str = "sha256") -> dict:
        """에이전트가 노드의 공개 키를 등록합니다. 새 노드와 키가 바뀐 노드는 관리자가 승인해야 태스크를 받습니다.

        쓸 수 없는 키는 거절합니다. 그런 키를 승인하면 자격 증명을 모든 노드용으로 암호화할 수 없습니다.
        """
        name = name.upper()
        try:
            encrypt_for(public_key, b"", oaep_hash)
        except (ValueError, UnsupportedAlgorithm) as error:
            raise ClusterError(f"Cannot use the public key of node {name}: {error}") from None
        key = {"public_key": public_key, "key_storage": key_storage, "oaep_hash": oaep_hash}
        with self._store.tx() as tx:
            node = tx.one("SELECT * FROM nodes WHERE name = ?", (name,))
            if node is None:
                tx.insert(
                    "nodes",
                    name=name,
                    admin_state=NodeAdminState.ONLINE,
                    enrolled_at=tx.now,
                    last_seen=tx.now,
                    **key,
                )
                tx.audit("node_enroll", node=name, detail=key_storage)
            elif (node["public_key"], node["oaep_hash"]) != (public_key, oaep_hash):
                tx.execute(
                    "UPDATE nodes SET public_key = :public_key, key_storage = :key_storage, oaep_hash = :oaep_hash, "
                    "approved = 0, enrolled_at = :now WHERE name = :name",
                    {**key, "now": tx.now, "name": name},
                )
                tx.audit("node_key_changed", node=name, detail=key_storage, alert=bool(node["approved"]))
                credentials.drop_node(tx, name)
            return self._view(tx, name)

    def _view(self, tx: Transaction, name: str) -> dict:
        return next(view for view in self._views(tx) if view["name"] == name)

    def _views(self, tx: Transaction) -> list[dict]:
        leases = load_leases(tx)
        rows = tx.all(
            "SELECT nodes.*, tasks.kind, tasks.idx, tasks.job_id, jobs.name AS job_name, jobs.owner AS job_owner "
            f"FROM nodes LEFT JOIN (SELECT * FROM tasks WHERE {IS_ACTIVE}) AS tasks ON tasks.node = nodes.name "
            "LEFT JOIN jobs ON jobs.id = tasks.job_id ORDER BY nodes.name"
        )
        return [_node_view(row, self._status(row, leases, tx.now)) for row in rows]

    def _status(self, node: sqlite3.Row, leases: dict[str, Lease], now: float) -> NodeStatus:
        if not node["approved"]:
            return NodeStatus.PENDING
        if not self._policy.is_connected(node, now):
            return NodeStatus.UNREACHABLE
        if node["admin_state"] != NodeAdminState.ONLINE:
            return NodeStatus(node["admin_state"])
        if node["agent_version"] != __version__:
            return NodeStatus.MISMATCH
        if node["job_id"] is not None:
            return NodeStatus.BUSY
        if is_ours(self._policy, leases, node["name"]):
            return NodeStatus.AVAILABLE
        lease = leases.get(node["name"])
        return _LEASE_STATUS[lease.state] if lease else NodeStatus.HPCPACK


def _node_view(node: sqlite3.Row, status: NodeStatus) -> dict:
    label = NODE_LABELS[status]
    return {
        "name": node["name"],
        "status": status,
        "label": label.text,
        "hpc_label": label.hpcpack,
        "admin_state": node["admin_state"],
        "approved": bool(node["approved"]),
        "key_storage": node["key_storage"],
        "cores": node["cores"],
        "memory_total": node["memory_total"],
        "memory_available": node["memory_available"],
        "uju_version": node["uju_version"],
        "agent_version": node["agent_version"],
        "last_seen": node["last_seen"],
        "job_id": node["job_id"],
        "job_name": node["job_name"] or "",
        "job_owner": node["job_owner"] or "",
        "task": f"{node['kind']} {node['idx']}" if node["job_id"] else "",
    }


def _enrolled_name(tx: Transaction, name: str) -> str:
    """등록된 노드의 이름입니다. 등록되지 않은 노드면 `NotFoundError` 입니다."""
    if tx.one("SELECT 1 FROM nodes WHERE name = ?", (name.upper(),)) is None:
        raise NotFoundError(f"Node {name} is not enrolled.")
    return name.upper()


def settle_drain(tx: Transaction, name: str) -> None:
    """드레인 중인 노드가 비었으면 오프라인으로 바꿉니다."""
    tx.execute(
        "UPDATE nodes SET admin_state = ? WHERE name = ? AND admin_state = ? "
        f"AND NOT EXISTS (SELECT 1 FROM tasks WHERE tasks.node = nodes.name AND {IS_ACTIVE})",
        (NodeAdminState.OFFLINE, name, NodeAdminState.DRAINING),
    )
