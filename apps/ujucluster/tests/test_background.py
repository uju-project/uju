"""조정자가 되풀이하는 일과 그 로그를 확인합니다."""

from __future__ import annotations

import logging
import threading

import pytest

from ujucluster.coordinator.hpcpack import Outcome, Snapshot
from ujucluster.errors import ClusterError
from ujucluster.server import background
from ujucluster.server.background import HpcPackExchange, RecurringWarning, repeating


@pytest.fixture(autouse=True)
def _record_every_level(caplog) -> None:
    caplog.set_level(logging.INFO, logger=background.log.name)


def test_a_recurring_problem_is_logged_only_when_it_changes(caplog) -> None:
    warning = RecurringWarning("Problem: %s", "Solved.")
    for problem in ["", "slow", "slow", "down", "", ""]:
        warning.update(problem)
    assert caplog.messages == ["Problem: slow", "Problem: down", "Solved."]


def test_a_failed_task_is_logged_and_tried_again(monkeypatch, caplog) -> None:
    monkeypatch.setattr(background, "INTERVAL", 0.001)
    outcomes = iter([ClusterError("mail server is down"), ClusterError("mail server is down"), ZeroDivisionError("x")])
    done = threading.Event()

    def task() -> None:
        failure = next(outcomes, None)
        if failure is not None:
            raise failure
        done.set()

    with repeating({"Sending mail": task}):
        assert done.wait(5)
    [expected, bug, works] = caplog.records
    assert "Sending mail failed" in expected.message and "mail server is down" in expected.message
    assert expected.exc_info is None
    assert "ZeroDivisionError" in bug.message and bug.exc_info is not None, "예상하지 못한 예외는 호출 스택도 남깁니다."
    assert works.message == "Sending mail works again."


class _EmptyHpcPack:
    """노드가 하나도 없는 HPC Pack 입니다."""

    def snapshot(self, _nodes: list[str]) -> Snapshot:
        return Snapshot({}, queued=0)

    def take(self, nodes: list[str]) -> Outcome:
        raise AssertionError(f"HPC Pack 에 없는 노드를 요청했습니다: {nodes}")

    give_back = take


def test_nodes_that_cannot_be_borrowed_are_logged_once(one_node, caplog) -> None:
    one_node.configure(hpcpack_nodes=frozenset({"NODE01"}))
    one_node.submit()
    exchange = HpcPackExchange(one_node.coordinator.sharing, _EmptyHpcPack())
    exchange()
    exchange()
    [missing, blocked] = caplog.messages
    assert missing == "These [hpcpack] nodes are not in HPC Pack. Nothing is assigned to them: NODE01"
    assert blocked.startswith("Cannot borrow the missing nodes from HPC Pack")
