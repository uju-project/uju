"""HPC Pack 에서 빌린 노드의 기록입니다. `meta` 테이블의 한 행에 두므로 조정자를 다시 시작해도 이어집니다."""

from __future__ import annotations

import json
from typing import NamedTuple

from ..states import HpcLease
from .policy import Policy
from .store import Transaction

#: 기록을 담는 `meta` 테이블의 키입니다.
_KEY = "hpcpack_leases"


class Lease(NamedTuple):
    """빌린 노드 하나입니다."""

    state: str
    #: HPC Pack 에 오프라인을 요청한 시각(유닉스 초)입니다.
    since: float


def load_leases(tx: Transaction) -> dict[str, Lease]:
    """노드 이름 → 빌림 기록입니다. 빌리지 않은 노드는 없습니다."""
    row = tx.one("SELECT value FROM meta WHERE key = ?", (_KEY,))
    return {name: Lease(**lease) for name, lease in json.loads(row["value"]).items()} if row else {}


def save_leases(tx: Transaction, leases: dict[str, Lease]) -> None:
    """빌림 기록을 모두 바꿔 적습니다."""
    value = json.dumps({name: lease._asdict() for name, lease in leases.items()}, sort_keys=True)
    tx.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (_KEY, value))


def is_ours(policy: Policy, leases: dict[str, Lease], name: str) -> bool:
    """HPC Pack 이 아니라 ujucluster 가 쓰는 노드인지 확인합니다. 함께 쓰지 않는 노드와, 빌린 노드입니다."""
    if name not in policy.hpcpack_nodes:
        return True
    return name in leases and leases[name].state == HpcLease.HELD
