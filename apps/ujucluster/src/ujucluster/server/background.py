"""조정자가 요청과 따로 되풀이하는 일입니다.

일마다 스레드 하나를 씁니다. 메일 서버나 HPC Pack 이 느려도 노드 정리가 늦어지지 않게 하기 위해서입니다.
"""

from __future__ import annotations

import contextlib
import logging
import threading
from collections.abc import Callable, Iterator, Mapping

from ..coordinator.hpcpack import HpcPack
from ..coordinator.sharing import Sharing
from ..errors import ClusterError

#: 되풀이하는 간격(초)입니다.
INTERVAL = 15.0

log = logging.getLogger(__name__)


class RecurringWarning:
    """되풀이되는 문제 하나의 경고입니다. 문제가 바뀌거나 사라질 때만 로그에 남깁니다."""

    def __init__(self, warning: str, solved: str) -> None:
        self._warning = warning
        self._solved = solved
        self._problem = ""

    def update(self, problem: str, *, error: Exception | None = None) -> None:
        """지금의 문제를 알립니다. 문제가 없으면 빈 문자열입니다. `error` 를 주면 그 호출 스택도 남깁니다."""
        if problem == self._problem:
            return
        self._problem = problem
        if problem:
            log.warning(self._warning, problem, exc_info=error)
        else:
            log.info(self._solved)


@contextlib.contextmanager
def repeating(tasks: Mapping[str, Callable[[], object]]) -> Iterator[None]:
    """블록 안에 있는 동안 `tasks` 의 일을 :data:`INTERVAL` 마다 실행합니다. 키는 로그에 적을 이름입니다."""
    stop = threading.Event()
    threads = [
        threading.Thread(target=_repeat, args=(name, task, stop), name=f"ujucluster-{name}", daemon=True)
        for name, task in tasks.items()
    ]
    for thread in threads:
        thread.start()
    try:
        yield
    finally:
        stop.set()
        for thread in threads:
            thread.join(timeout=5)


def _repeat(name: str, task: Callable[[], object], stop: threading.Event) -> None:
    """`task` 를 되풀이합니다. 실패하면 로그에 남기고 다음 번에 다시 시도합니다."""
    failure = RecurringWarning(f"{name} failed. Trying again in {INTERVAL:.0f} seconds: %s", f"{name} works again.")
    while not stop.wait(INTERVAL):
        try:
            task()
        except ClusterError as error:
            failure.update(str(error))
        except Exception as error:
            failure.update(repr(error), error=error)
        else:
            failure.update("")


class HpcPackExchange:
    """HPC Pack 과 노드를 주고받고 그 결과를 로그에 남깁니다."""

    def __init__(self, sharing: Sharing, hpc: HpcPack) -> None:
        self._sharing = sharing
        self._hpc = hpc
        self._refused = RecurringWarning(
            "Cannot change the node state in HPC Pack. Trying again: %s", "HPC Pack changes node states again."
        )
        self._missing = RecurringWarning(
            "These [hpcpack] nodes are not in HPC Pack. Nothing is assigned to them: %s",
            "All [hpcpack] nodes are in HPC Pack now.",
        )
        self._blocked = RecurringWarning(
            "Cannot borrow the missing nodes from HPC Pack: %s",
            "Nothing keeps the coordinator from borrowing HPC Pack nodes now.",
        )

    def __call__(self) -> None:
        """노드를 한 번 주고받습니다."""
        exchange = self._sharing.sync(self._hpc)
        for name in exchange.requested:
            log.info("Asked HPC Pack to take node %s offline.", name)
        for name in exchange.returned:
            log.info("Returned node %s to HPC Pack.", name)
        self._refused.update("; ".join(f"{name}: {error}" for name, error in sorted(exchange.errors.items())))
        self._missing.update(", ".join(exchange.missing))
        self._blocked.update(self._sharing.blocker)
