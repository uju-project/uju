"""작업이 끝났을 때 보내는 알림입니다."""

from __future__ import annotations

from collections.abc import Callable

from .jobs import Jobs
from .store import Store

#: 알림 하나를 보내 보는 최대 횟수입니다. 실패할 때마다 1분, 2분, 4분으로 간격을 늘려 다시 보냅니다.
MAX_ATTEMPTS = 7


class Notices:
    """`ujucluster.coordinator.progress` 가 적어 둔 알림을 보냅니다."""

    def __init__(self, store: Store, jobs: Jobs) -> None:
        self._store = store
        self._jobs = jobs

    def deliver(self, send: Callable[[dict], None]) -> int:
        """보낼 때가 된 알림을 `send(작업)` 으로 보내고 보낸 수를 반환합니다. 조정자가 주기적으로 호출합니다.

        `send` 는 메일 서버와 통신하므로 트랜잭션 밖에서 호출합니다. 계속 실패하면 포기하고 감사 기록에 남깁니다.
        """
        with self._store.tx() as tx:
            due = tx.all(
                "SELECT * FROM notifications WHERE sent_at IS NULL AND attempts < ? AND next_try_at <= ? ORDER BY id",
                (MAX_ATTEMPTS, tx.now),
            )
        sent = 0
        for notice in due:
            job = self._jobs.get(notice["job_id"])
            try:
                send(job)
            except Exception as error:  # 메일 서버의 어떤 실패도 다음 시도로 넘깁니다.
                self._record_failure(notice["id"], notice["attempts"] + 1, job, error)
                continue
            with self._store.tx() as tx:
                tx.update("notifications", notice["id"], sent_at=tx.now)
                tx.audit("notify_sent", owner=job["owner"], job_id=job["id"], detail=job["state"])
            sent += 1
        return sent

    def _record_failure(self, notice_id: int, attempts: int, job: dict, error: Exception) -> None:
        with self._store.tx() as tx:
            next_try_at = tx.now + 60 * 2 ** (attempts - 1)
            tx.update("notifications", notice_id, attempts=attempts, next_try_at=next_try_at, error=str(error))
            if attempts == MAX_ATTEMPTS:
                detail = f"Gave up after {attempts} failures: {error}"
                tx.audit("notify_failed", owner=job["owner"], job_id=job["id"], detail=detail)
