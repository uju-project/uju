"""조정자의 진입점입니다. HTTP 계층(`ujucluster.server`)은 요청을 이 객체의 메서드로 옮기기만 합니다.

조정자는 사용자의 UNC 를 읽을 수 없습니다. 작업 폴더를 읽는 일은 모두 노드가 사용자 신원으로 하고, 조정자는 태스크의
상태만 옮깁니다. 작업이 진행하는 순서는 README 「The order in which a job runs」 에 있습니다.
"""

from __future__ import annotations

from . import credentials
from .agents import Agents
from .credentials import Credentials, Verifier
from .jobs import Jobs
from .nodes import Nodes
from .notices import Notices
from .policy import Policy
from .progress import release_tasks
from .sharing import Sharing
from .store import Store
from .views import audit_view
from .waits import note_waits


class Coordinator:
    """저장소 하나와 그 위에서 상태를 바꾸는 규칙들입니다."""

    def __init__(self, store: Store, policy: Policy | None = None, *, verify: Verifier | None = None) -> None:
        self.policy = policy or Policy()
        self._store = store
        self.jobs = Jobs(store, self.policy)
        self.nodes = Nodes(store, self.policy)
        self.credentials = Credentials(store, self.policy, verify)
        self.agents = Agents(store, self.policy)
        self.sharing = Sharing(store, self.policy)
        self.notices = Notices(store, self.jobs)

    def sweep(self) -> None:
        """시간이 지나서 바뀌는 상태를 정리합니다. 서버가 주기적으로 호출합니다."""
        with self._store.tx() as tx:
            lost = tx.all("SELECT name FROM nodes WHERE last_seen < ?", (tx.now - self.policy.node_loss_timeout,))
            for node in lost:
                release_tasks(tx, node["name"], "The node disconnected.")
            note_waits(tx, self.policy, self.sharing.blocker)
            credentials.expire(tx, self.policy.credential_retention)

    def audit_events(self, account: str, *, alerts_only: bool = False, limit: int = 200) -> list[dict]:
        """감사 기록을 최근 것부터 반환합니다(관리자)."""
        self.policy.require_admin(account)
        with self._store.tx() as tx:
            rows = tx.all("SELECT * FROM audit WHERE alert >= ? ORDER BY id DESC LIMIT ?", (alerts_only, limit))
        return [audit_view(row) for row in rows]
