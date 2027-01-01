"""조정자가 따르는 시간 한도와 권한입니다."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from ..errors import ForbiddenError


def account_key(account: str) -> str:
    """계정 이름을 비교용으로 맞춥니다. Windows 계정은 대소문자를 가리지 않습니다."""
    return account.strip().casefold()


@dataclass(frozen=True)
class Policy:
    """설정 파일의 `[coordinator]` 와 `[hpcpack]` 에서 읽은 값입니다. 시간의 단위는 초입니다."""

    #: 이 시간 동안 하트비트가 없으면 노드를 `unreachable`(Disconnected)로 표시합니다.
    heartbeat_timeout: float = 60.0
    #: 이 시간 동안 하트비트가 없으면 그 노드의 태스크를 다른 노드로 넘깁니다.
    node_loss_timeout: float = 300.0
    #: 배정한 태스크를 에이전트가 이 시간 안에 보고하지 않으면 다시 대기열에 넣습니다.
    dispatch_timeout: float = 30.0
    #: 이 기간 동안 쓰지 않은 자격 증명을 지웁니다.
    credential_retention: float = 90.0 * 86400
    #: 작업 폴더가 UNC 경로여야 하는지입니다.
    require_unc: bool = True
    #: 관리자 계정(`DOMAIN\\user`)입니다.
    admins: frozenset[str] = frozenset()
    #: 완료 알림 메일을 보낼 수 있는지입니다.
    notify: bool = False
    #: HPC Pack 과 함께 쓰는 노드의 이름(대문자)입니다. 비어 있으면 모든 노드를 ujucluster 만 씁니다.
    hpcpack_nodes: frozenset[str] = frozenset()
    #: 빌린 노드가 이 시간 동안 받을 태스크가 없으면 HPC Pack 에 돌려줍니다.
    hpcpack_idle: float = 300.0

    def is_admin(self, account: str) -> bool:
        """관리자 계정인지 확인합니다."""
        return account_key(account) in map(account_key, self.admins)

    def require_admin(self, account: str) -> None:
        """관리자가 아니면 거절합니다."""
        if not self.is_admin(account):
            raise ForbiddenError(f"Only an admin can do this: {account}")

    def require_owner(self, account: str, job: sqlite3.Row) -> None:
        """작업의 소유자도 관리자도 아니면 거절합니다."""
        if account_key(account) != job["owner"] and not self.is_admin(account):
            raise ForbiddenError(f"Only the owner of job {job['id']} ({job['owner']}) or an admin can do this.")

    def is_connected(self, node: sqlite3.Row, now: float) -> bool:
        """노드가 한도 안에 하트비트를 보냈는지 확인합니다."""
        return now - node["last_seen"] <= self.heartbeat_timeout
