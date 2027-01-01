"""MS HPC Pack 과 연산 노드를 함께 쓰는 규칙입니다(README 「Sharing nodes with HPC Pack」).

함께 쓰는 노드(`[hpcpack] nodes`)는 다음 순서로 움직입니다.

1. 빌리기: 대기 태스크를 받을 노드가 모자라면 모자란 수만큼만 HPC Pack 에 오프라인을 요청합니다(`requested`). HPC Pack
   에서 `Online` 이고 HPC Pack 작업이 없는 노드만 빌립니다. HPC Pack 에 대기 작업이 있으면 그 작업이 먼저이므로 빌리지
   않습니다.
2. 배정: HPC Pack 이 노드를 `Offline` 으로 바꾸면 빌린 것입니다(`held`). 이때부터 태스크를 배정합니다.
3. 돌려주기: 받을 태스크 없이 정한 시간이 지나면 배정을 중단하고(`returning`) HPC Pack 에 온라인으로 돌려놓습니다.

빌린 노드를 누가 HPC Pack 에서 다시 온라인으로 바꾸면 빌리지 않은 것으로 봅니다. 새 태스크를 주지 않고, 실행 중인
태스크는 끝까지 실행합니다.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

from ..states import HpcLease, TaskState
from .hpcpack import HpcPack, HpcPackError, Snapshot
from .leases import Lease, load_leases, save_leases
from .placement import assignable_jobs, is_busy, next_task, nodes_in_use, not_ready_reason
from .policy import Policy
from .store import Store, Transaction

#: 오프라인을 요청한 노드를 기다리는 시간(초)입니다. 그 뒤로는 다른 노드를 빌리고, 아직 `Online` 인 노드의 요청은
#: 취소합니다.
REQUEST_GRACE = 120.0


@dataclass
class Exchange:
    """HPC Pack 과 노드를 한 번 주고받은 결과입니다."""

    #: HPC Pack 에 오프라인을 요청한 노드입니다.
    requested: list[str] = field(default_factory=list)
    #: HPC Pack 에 온라인으로 돌려준 노드입니다.
    returned: list[str] = field(default_factory=list)
    #: 설정에 있지만 HPC Pack 에 없는 노드입니다.
    missing: list[str] = field(default_factory=list)
    #: 상태를 바꾸지 못한 노드와 그 오류입니다. 기록을 그대로 두고 다음 번에 다시 시도합니다.
    errors: dict[str, str] = field(default_factory=dict)


@dataclass
class _Demand:
    """대기 태스크에 필요한 노드입니다."""

    #: 이미 빌린 노드 가운데 계속 쓸 것입니다.
    keep: set[str] = field(default_factory=set)
    #: 새로 빌릴 노드입니다.
    borrow: list[str] = field(default_factory=list)
    #: 빌려도 모자란지입니다.
    short: bool = False


class Sharing:
    """HPC Pack 에서 노드를 빌리고 돌려줍니다."""

    def __init__(self, store: Store, policy: Policy) -> None:
        self._store = store
        self._policy = policy
        #: 모자란 노드를 빌리지 못한 이유입니다. 배정을 기다리는 작업의 메시지에 덧붙입니다. 없으면 빈 문자열입니다.
        self.blocker = ""

    def sync(self, hpc: HpcPack) -> Exchange:
        """노드를 한 번 주고받습니다. 조정자가 주기적으로 호출합니다.

        HPC Pack 호출은 느리므로 트랜잭션 밖에서 합니다. 빌린 노드도 대기 태스크도 없으면 조회하지 않습니다. 조회가
        실패하면 `HpcPackError` 를 발생시킵니다.
        """
        with self._store.tx() as tx:
            leases = load_leases(tx)
            waiting = tx.one("SELECT 1 FROM tasks WHERE state = ? LIMIT 1", (TaskState.QUEUED,))
        if not leases and not waiting:
            self.blocker = ""
            return Exchange()
        shared = self._policy.hpcpack_nodes
        try:
            snapshot = hpc.snapshot(sorted(shared.union(leases)))
        except HpcPackError as error:
            self.blocker = str(error)
            raise
        with self._store.tx() as tx:
            demand = self._demand(tx, snapshot)
            blockers = self._blockers(tx, snapshot) if demand.short else []
            give = self._settle(tx, snapshot, demand)
        exchange = Exchange(missing=sorted(shared.difference(snapshot.states)))
        if give:
            self._give_back(hpc, give, exchange)
        if demand.borrow:
            blockers += self._take(hpc, demand.borrow, exchange)
        self.blocker = "; ".join(blockers)
        return exchange

    def forget(self) -> list[str]:
        """빌림 기록을 모두 지우고 그 노드를 반환합니다. `[hpcpack]` 을 끈 조정자가 시작할 때 호출합니다.

        기록을 남겨 두면 다시 켰을 때 오래된 기록을 지금 빌린 노드로 봅니다. 반환한 노드는 HPC Pack 에서 `Offline` 으로
        남아 있을 수 있습니다.
        """
        with self._store.tx() as tx:
            names = sorted(load_leases(tx))
            for name in names:
                detail = "[hpcpack] was turned off; the borrow record was deleted."
                tx.audit("hpcpack_forgotten", node=name, detail=detail)
            save_leases(tx, {})
        return names

    # ---- 필요한 노드 -----------------------------------------------------------------------------

    def _demand(self, tx: Transaction, snapshot: Snapshot) -> _Demand:
        """대기 태스크마다 쓸 노드를 정합니다. 배정하는 순서대로 비어 있는 노드부터 쓰고, 모자란 만큼만 빌립니다."""
        leases = load_leases(tx)
        shared = self._policy.hpcpack_nodes
        ready = [node for node in _nodes(tx) if not not_ready_reason(self._policy, node, tx.now)]
        free = [node for node in ready if self._is_free(tx, node["name"], leases)]
        online = [
            node
            for node in ready
            if node["name"] in shared
            and node["name"] not in leases
            and snapshot.states.get(node["name"]) == "Online"
            and snapshot.queued == 0
        ]
        demand = _Demand()
        for job in assignable_jobs(tx):
            queued = tx.one(
                "SELECT COUNT(*) AS n FROM tasks WHERE job_id = ? AND state = ?", (job["id"], TaskState.QUEUED)
            )["n"]
            wanted = min(queued, job["node_count"] - nodes_in_use(tx, job))
            reused = _claim(tx, free, job, wanted)
            borrowed = _claim(tx, online, job, wanted - len(reused))
            demand.keep.update(shared.intersection(reused))
            demand.borrow += borrowed
            demand.short = demand.short or len(reused) + len(borrowed) < wanted
        return demand

    def _is_free(self, tx: Transaction, name: str, leases: dict[str, Lease]) -> bool:
        """지금 비어 있거나 곧 비는 노드인지 확인합니다. 오프라인을 요청한 노드도 한동안은 곧 빌릴 노드로 셉니다."""
        if is_busy(tx, name):
            return False
        if name not in self._policy.hpcpack_nodes:
            return True
        if name not in leases:
            return False
        state, since = leases[name]
        return state == HpcLease.HELD or (state == HpcLease.REQUESTED and tx.now - since < REQUEST_GRACE)

    def _blockers(self, tx: Transaction, snapshot: Snapshot) -> list[str]:
        """HPC Pack 이 쓰는 노드를 빌리지 못한 이유입니다.

        이유가 없으면 사람은 노드가 비었는데도 배정하지 않는 까닭을 모릅니다.
        """
        leases = load_leases(tx)
        not_ready, not_online = [], []
        for node in _nodes(tx):
            name = node["name"]
            if name not in self._policy.hpcpack_nodes or name in leases or not node["approved"]:
                continue
            reason = not_ready_reason(self._policy, node, tx.now)
            state = snapshot.states.get(name, "missing")
            if reason:
                not_ready.append(f"{name} ({reason})")
            elif state != "Online":
                not_online.append(f"{name} {state}")
        blockers = []
        if snapshot.queued:
            blockers.append(f"HPC Pack has {snapshot.queued} queued jobs, and they get the nodes first")
        if not_ready:
            blockers.append(f"not ready in ujucluster: {', '.join(not_ready)}")
        if not_online:
            blockers.append(f"not Online in HPC Pack, so not borrowed: {', '.join(not_online)}")
        return blockers

    # ---- 빌림 기록 -------------------------------------------------------------------------------

    def _settle(self, tx: Transaction, snapshot: Snapshot, demand: _Demand) -> list[str]:
        """HPC Pack 의 지금 상태를 빌림 기록에 반영하고, 돌려줄 노드를 반환합니다. 새로 빌릴 노드도 기록합니다."""
        leases = load_leases(tx)
        give = []
        for name, lease in list(leases.items()):
            state = snapshot.states.get(name)
            waited = tx.now - lease.since
            if name not in self._policy.hpcpack_nodes:
                # 설정에서 뺀 노드는 ujucluster 만 쓰므로 돌려주지 않습니다.
                del leases[name]
                detail = "Removed from [hpcpack] nodes; the borrow record was deleted."
                tx.audit("hpcpack_forgotten", node=name, detail=detail)
            elif state is None:
                del leases[name]
                detail = "The node is not in HPC Pack. Deleting the borrow record."
                tx.audit("hpcpack_lost", node=name, detail=detail)
            elif lease.state == HpcLease.RETURNING:
                give.append(name)
            elif state == "Online" and (lease.state == HpcLease.HELD or waited >= REQUEST_GRACE):
                del leases[name]
                detail = "The node is online in HPC Pack. It is not treated as borrowed and gets no new tasks."
                tx.audit("hpcpack_lost", node=name, detail=detail)
            elif lease.state == HpcLease.REQUESTED and state == "Offline":
                leases[name] = lease._replace(state=HpcLease.HELD)
                tx.audit("hpcpack_held", node=name, detail="The node went offline in HPC Pack.")
            elif name not in demand.keep and _idle_seconds(tx, name, lease) >= self._policy.hpcpack_idle:
                leases[name] = lease._replace(state=HpcLease.RETURNING)
                give.append(name)
        for name in demand.borrow:
            leases[name] = Lease(HpcLease.REQUESTED, tx.now)
        save_leases(tx, leases)
        return give

    def _give_back(self, hpc: HpcPack, names: list[str], exchange: Exchange) -> None:
        """노드를 HPC Pack 에 온라인으로 돌려놓습니다."""
        outcome = hpc.give_back(names)
        with self._store.tx() as tx:
            leases = load_leases(tx)
            for name in outcome.done:
                del leases[name]
                tx.audit("hpcpack_returned", node=name, detail="Returned to HPC Pack as online.")
            save_leases(tx, leases)
        exchange.returned = outcome.done
        exchange.errors |= outcome.errors

    def _take(self, hpc: HpcPack, names: list[str], exchange: Exchange) -> list[str]:
        """HPC Pack 에 오프라인을 요청하고, 받아들이지 않은 이유를 반환합니다.

        실패한 노드의 기록은 남깁니다. 요청이 실제로는 받아들여졌으면 다음 번에 빌린 것이 되고, 아니면 `REQUEST_GRACE`
        뒤에 지워져 다시 요청합니다.
        """
        outcome = hpc.take(names)
        # 상태를 조회한 뒤에 HPC Pack 이 작업을 배정한 노드입니다. 다음 번에 다시 봅니다.
        running = [name for name in names if name not in outcome.done and name not in outcome.errors]
        with self._store.tx() as tx:
            leases = load_leases(tx)
            for name in running:
                del leases[name]
            save_leases(tx, leases)
            for name in outcome.done:
                tx.audit("hpcpack_requested", node=name, detail="Asked HPC Pack to take the node offline.")
        exchange.requested = outcome.done
        exchange.errors |= outcome.errors
        blockers = []
        if running:
            blockers.append(f"HPC Pack jobs are running on {', '.join(running)}")
        refused = [name for name in names if name in outcome.errors]
        if refused:
            blockers.append(f"HPC Pack refused to take {', '.join(refused)} offline (see coordinator.log)")
        return blockers


def _nodes(tx: Transaction) -> list[sqlite3.Row]:
    return tx.all("SELECT * FROM nodes ORDER BY name")


def _claim(tx: Transaction, pool: list[sqlite3.Row], job: sqlite3.Row, count: int) -> list[str]:
    """`pool` 에서 이 작업의 태스크를 받을 수 있는 노드를 `count` 대까지 꺼내고 그 이름을 반환합니다."""
    chosen = [node for node in pool if next_task(tx, job, node) is not None][: max(count, 0)]
    for node in chosen:
        pool.remove(node)
    return [node["name"] for node in chosen]


def _idle_seconds(tx: Transaction, name: str, lease: Lease) -> float:
    """빌린 노드가 태스크 없이 지낸 시간(초)입니다. 실행 중인 태스크가 있으면 0 입니다."""
    if is_busy(tx, name):
        return 0.0
    last = tx.one("SELECT MAX(COALESCE(ended_at, dispatched_at)) AS at FROM tasks WHERE node = ?", (name,))["at"]
    return tx.now - max(lease.since, last or 0.0)
