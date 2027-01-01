"""HPC Pack 에서 노드를 빌려 쓰고 돌려주는 규칙을 확인합니다."""

from __future__ import annotations

import pytest
from fakecluster import ADMIN, ALICE, Cluster, exited, running

from ujucluster.coordinator.hpcpack import HpcPackError, Outcome, Snapshot
from ujucluster.coordinator.sharing import REQUEST_GRACE


class FakeHpcPack:
    """HPC Pack 헤드노드를 흉내 냅니다."""

    def __init__(self, *nodes: str) -> None:
        self.states = dict.fromkeys(nodes, "Online")
        self.queued = 0
        #: HPC Pack 작업을 실행하고 있어 오프라인으로 바꾸지 않는 노드입니다.
        self.running: set[str] = set()
        #: 상태를 바꾸지 못하는 노드입니다.
        self.broken: set[str] = set()
        self.calls: list[tuple[str, list[str]]] = []

    def snapshot(self, nodes: list[str]) -> Snapshot:
        self.calls.append(("snapshot", nodes))
        return Snapshot({name: self.states[name] for name in nodes if name in self.states}, self.queued)

    def take(self, nodes: list[str]) -> Outcome:
        self.calls.append(("take", nodes))
        return self._change([name for name in nodes if name not in self.running], "Offline")

    def give_back(self, nodes: list[str]) -> Outcome:
        self.calls.append(("give_back", nodes))
        return self._change(nodes, "Online")

    def _change(self, nodes: list[str], state: str) -> Outcome:
        done = [name for name in nodes if name not in self.broken]
        self.states.update(dict.fromkeys(done, state))
        return Outcome(done, dict.fromkeys(self.broken.intersection(nodes), "denied"))

    def called(self, kind: str) -> list[list[str]]:
        return [nodes for name, nodes in self.calls if name == kind]


@pytest.fixture
def shared(one_node) -> Cluster:
    """NODE01 을 HPC Pack 과 함께 쓰는 조정자입니다."""
    one_node.configure(hpcpack_nodes=frozenset({"NODE01"}))
    return one_node


@pytest.fixture
def many(cluster) -> Cluster:
    """NODE01, NODE02, NODE03 을 HPC Pack 과 함께 쓰고 NODE04 는 혼자 쓰는 조정자입니다."""
    cluster.configure(hpcpack_nodes=frozenset({"NODE01", "NODE02", "NODE03"}))
    for name in ("NODE01", "NODE02", "NODE03", "NODE04"):
        cluster.add_node(name)
    cluster.coordinator.credentials.register(ALICE, "pw")
    return cluster


def _sync(cluster: Cluster, hpc: FakeHpcPack, times: int = 1) -> None:
    for _ in range(times):
        cluster.coordinator.sharing.sync(hpc)


def _wait(cluster: Cluster, seconds: float, node: str = "NODE01", *tasks: dict) -> None:
    """시간이 지나는 동안 노드가 30초마다 하트비트를 보냅니다."""
    while seconds > 0:
        step = min(30.0, seconds)
        cluster.clock.advance(step)
        cluster.beat(node, *tasks)
        seconds -= step


def _events(cluster: Cluster) -> list[str]:
    """HPC Pack 에 관한 감사 기록을 오래된 것부터 봅니다."""
    names = [row["event"] for row in cluster.coordinator.audit_events(ADMIN)]
    return [name for name in reversed(names) if name.startswith("hpcpack")]


# =============================================================================
# 빌리기와 돌려주기
# =============================================================================


def test_a_node_is_borrowed_used_and_returned(shared) -> None:
    hpc = FakeHpcPack("NODE01")
    _sync(shared, hpc)
    assert hpc.calls == []  # 대기 태스크가 없으면 조회하지 않습니다.
    assert shared.status("NODE01") == "hpcpack"

    job = shared.submit(merge=False)
    assert shared.assigned("NODE01") is None
    assert shared.coordinator.sharing.sync(hpc).requested == ["NODE01"]
    assert hpc.states["NODE01"] == "Offline"
    assert shared.status("NODE01") == "borrowing"
    assert shared.assigned("NODE01") is None  # HPC Pack 에서 오프라인인 것을 확인하기 전입니다.

    _sync(shared, hpc)
    assert shared.status("NODE01") == "available"
    run = shared.split("NODE01", (0, 10))
    _wait(shared, 600, "NODE01", running(run))
    _sync(shared, hpc)
    assert hpc.called("give_back") == []  # 실행 중인 노드는 돌려주지 않습니다.
    shared.beat("NODE01", exited(run))
    assert shared.job(job["id"])["state"] == "finished"

    _wait(shared, 299)
    _sync(shared, hpc)
    assert hpc.called("give_back") == []
    _wait(shared, 2)
    assert shared.coordinator.sharing.sync(hpc).returned == ["NODE01"]
    assert hpc.states["NODE01"] == "Online"
    assert shared.status("NODE01") == "hpcpack"
    assert _events(shared) == ["hpcpack_requested", "hpcpack_held", "hpcpack_returned"]


def test_only_the_missing_number_of_nodes_is_borrowed(many) -> None:
    hpc = FakeHpcPack("NODE01", "NODE02", "NODE03")
    many.coordinator.nodes.set_state(ADMIN, "NODE04", "offline")
    many.submit(node_count=3)  # 구간을 나누기 전이므로 태스크 하나만 대기합니다.
    _sync(many, hpc, times=2)
    assert hpc.called("take") == [["NODE01"]]


def test_an_idle_unshared_node_goes_first(many) -> None:
    hpc = FakeHpcPack("NODE01", "NODE02", "NODE03")
    many.submit(node_count=3)
    _sync(many, hpc)
    assert hpc.called("take") == []
    assert many.assigned("NODE04")["kind"] == "plan"


def test_unshared_nodes_are_not_looked_up(shared) -> None:
    shared.add_node("NODE02")
    shared.submit(nodes=["NODE02"])
    hpc = FakeHpcPack("NODE01", "NODE02")
    _sync(shared, hpc)
    assert hpc.calls == [("snapshot", ["NODE01"])]


def test_queued_hpc_pack_jobs_go_first(shared) -> None:
    hpc = FakeHpcPack("NODE01")
    hpc.queued = 2
    shared.submit()
    _sync(shared, hpc)
    assert hpc.called("take") == []
    hpc.queued = 0
    _sync(shared, hpc)
    assert hpc.called("take") == [["NODE01"]]


def test_a_node_running_an_hpc_pack_job_is_asked_again(shared) -> None:
    hpc = FakeHpcPack("NODE01")
    hpc.running.add("NODE01")
    shared.submit()
    assert shared.coordinator.sharing.sync(hpc).requested == []
    assert shared.status("NODE01") == "hpcpack"
    hpc.running.clear()
    assert shared.coordinator.sharing.sync(hpc).requested == ["NODE01"]


def test_a_node_missing_from_hpc_pack_is_reported(shared) -> None:
    shared.submit()
    hpc = FakeHpcPack()
    assert shared.coordinator.sharing.sync(hpc).missing == ["NODE01"]
    assert hpc.called("take") == []


def test_a_node_with_another_agent_version_shows_that_first(shared) -> None:
    shared.beat("NODE01", facts={"agent_version": "0.0.1"})
    assert shared.status("NODE01") == "mismatch"


# =============================================================================
# 실패와 다른 사람의 변경
# =============================================================================


def test_a_node_waiting_to_be_returned_gets_no_task(shared) -> None:
    hpc = FakeHpcPack("NODE01")
    job = shared.submit()
    _sync(shared, hpc, times=2)
    shared.coordinator.jobs.cancel(ALICE, job["id"])
    _wait(shared, 301)
    hpc.broken.add("NODE01")
    assert shared.coordinator.sharing.sync(hpc).errors == {"NODE01": "denied"}
    assert shared.status("NODE01") == "returning"
    shared.submit(work_dir="/share/work/202603")
    assert shared.assigned("NODE01") is None
    hpc.broken.clear()
    assert shared.coordinator.sharing.sync(hpc).returned == ["NODE01"]


def test_one_failed_return_does_not_keep_the_other_node(many) -> None:
    hpc = FakeHpcPack("NODE01", "NODE02", "NODE03")
    many.coordinator.nodes.set_state(ADMIN, "NODE04", "offline")
    many.submit(nodes=["NODE01", "NODE02"], merge=False)
    _sync(many, hpc, times=2)
    first = many.split("NODE01", (0, 5), (5, 10))
    _sync(many, hpc, times=2)
    second = many.assigned("NODE02")
    many.beat("NODE01", exited(first))
    many.beat("NODE02", exited(second))
    many.clock.advance(301)
    many.beat("NODE01")
    many.beat("NODE02")
    hpc.broken.add("NODE01")
    exchange = many.coordinator.sharing.sync(hpc)
    assert (exchange.errors, exchange.returned) == ({"NODE01": "denied"}, ["NODE02"])
    assert (many.status("NODE01"), many.status("NODE02")) == ("returning", "hpcpack")


def test_a_failed_request_is_repeated_after_a_while(shared) -> None:
    """실패로 끝난 요청도 HPC Pack 이 받아들였을 수 있으므로 한동안 기다립니다."""
    hpc = FakeHpcPack("NODE01")
    hpc.broken.add("NODE01")
    shared.submit()
    assert shared.coordinator.sharing.sync(hpc).errors == {"NODE01": "denied"}
    hpc.broken.clear()
    _sync(shared, hpc)
    assert hpc.called("take") == [["NODE01"]]
    _wait(shared, REQUEST_GRACE)
    _sync(shared, hpc, times=2)
    assert hpc.called("take") == [["NODE01"], ["NODE01"]]


def test_a_node_that_keeps_draining_is_replaced_by_another(many) -> None:
    """HPC Pack 작업이 끝나지 않은 노드는 오프라인이 되기까지 오래 걸릴 수 있습니다."""
    hpc = FakeHpcPack("NODE01", "NODE02", "NODE03")
    many.coordinator.nodes.set_state(ADMIN, "NODE04", "offline")
    many.submit()
    _sync(many, hpc)
    hpc.states["NODE01"] = "Draining"
    _sync(many, hpc)
    assert hpc.called("take") == [["NODE01"]]
    _wait(many, REQUEST_GRACE, "NODE02")
    many.beat("NODE01")
    many.beat("NODE03")
    _sync(many, hpc)
    assert hpc.called("take") == [["NODE01"], ["NODE02"]]


def test_a_node_an_admin_puts_online_in_hpc_pack_gets_no_new_task(shared) -> None:
    hpc = FakeHpcPack("NODE01")
    shared.submit()
    _sync(shared, hpc, times=2)
    plan = shared.assigned("NODE01")
    hpc.states["NODE01"] = "Online"
    _sync(shared, hpc)
    assert _events(shared)[-1] == "hpcpack_lost"
    assert shared.beat("NODE01", running(plan))["cancel"] == []  # 실행 중인 태스크는 끝까지 실행합니다.
    assert shared.status("NODE01") == "busy"
    shared.beat("NODE01", exited(plan, 1))
    shared.submit(work_dir="/share/work/202603")
    assert shared.assigned("NODE01") is None


# =============================================================================
# 설정을 바꾼 조정자
# =============================================================================


def test_a_node_removed_from_the_settings_belongs_to_ujucluster(many) -> None:
    hpc = FakeHpcPack("NODE01", "NODE02", "NODE03")
    many.submit(nodes=["NODE01"])
    _sync(many, hpc, times=2)
    many.configure(hpcpack_nodes=frozenset({"NODE02"}))
    _sync(many, hpc)
    assert (hpc.called("give_back"), hpc.states["NODE01"]) == ([], "Offline")
    assert _events(many)[-1] == "hpcpack_forgotten"
    assert many.assigned("NODE01")["kind"] == "plan"


def test_turning_off_the_sharing_forgets_the_borrowed_nodes(shared) -> None:
    shared.submit()
    _sync(shared, FakeHpcPack("NODE01"))
    assert shared.coordinator.sharing.forget() == ["NODE01"]
    assert shared.coordinator.sharing.forget() == []
    assert _events(shared)[-1] == "hpcpack_forgotten"


# =============================================================================
# 대기하는 작업에 적는 이유
# =============================================================================


def _wait_message(cluster: Cluster, job: dict) -> str:
    cluster.coordinator.sweep()
    return cluster.job(job["id"])["message"]


def test_a_waiting_job_says_that_hpc_pack_uses_its_nodes(shared) -> None:
    job = shared.submit()
    assert "in use by HPC Pack" in _wait_message(shared, job)
    hpc = FakeHpcPack("NODE01")
    hpc.queued = 2
    _sync(shared, hpc)
    assert "Why no node is borrowed now: HPC Pack has 2 queued jobs" in _wait_message(shared, job)
    hpc.queued = 0
    _sync(shared, hpc)
    assert "Why no node is borrowed now" not in _wait_message(shared, job)
    _sync(shared, hpc)
    assert _wait_message(shared, job) == ""


def test_a_waiting_job_names_the_nodes_that_cannot_be_borrowed(many) -> None:
    hpc = FakeHpcPack("NODE01", "NODE02", "NODE03")
    hpc.states["NODE01"] = "Offline"  # HPC Pack 관리자가 오프라인으로 바꿔 둔 노드입니다.
    hpc.running.add("NODE02")
    many.coordinator.nodes.set_state(ADMIN, "NODE03", "draining")
    job = many.submit(nodes=["NODE01", "NODE02", "NODE03"], node_count=1)
    _sync(many, hpc)
    assert "HPC Pack jobs are running on NODE02" in _wait_message(many, job)
    many.coordinator.nodes.set_state(ADMIN, "NODE02", "offline")
    _sync(many, hpc)
    message = _wait_message(many, job)
    assert "not ready in ujucluster: NODE02 (offline), NODE03 (offline)" in message
    assert "not Online in HPC Pack, so not borrowed: NODE01 Offline" in message
    assert hpc.called("take") == [["NODE02"]]


def test_a_disconnected_node_is_not_borrowed(shared) -> None:
    job = shared.submit()
    shared.clock.advance(120)
    hpc = FakeHpcPack("NODE01")
    _sync(shared, hpc)
    assert hpc.called("take") == []
    assert "not ready in ujucluster: NODE01 (disconnected)" in _wait_message(shared, job)


def test_a_waiting_job_says_why_hpc_pack_could_not_be_read(shared) -> None:
    class Unreadable(FakeHpcPack):
        def snapshot(self, nodes: list[str]) -> Snapshot:
            raise HpcPackError("The HPC Pack call failed (HEAD): Access denied")

    job = shared.submit()
    with pytest.raises(HpcPackError):
        _sync(shared, Unreadable("NODE01"))
    assert "borrowed now: The HPC Pack call failed (HEAD): Access denied" in _wait_message(shared, job)
