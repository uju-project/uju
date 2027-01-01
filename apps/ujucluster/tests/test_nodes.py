"""노드의 배정, 드레인, 끊김, 삭제와 대기하는 이유를 확인합니다."""

from __future__ import annotations

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fakecluster import ADMIN, ALICE, exited, running

from ujucluster import __version__
from ujucluster.errors import ClusterError, ForbiddenError

# =============================================================================
# 배정
# =============================================================================


def test_a_job_uses_at_most_its_node_count(cluster) -> None:
    for name in ("NODE01", "NODE02", "NODE03"):
        cluster.add_node(name)
    cluster.coordinator.credentials.register(ALICE, "pw")
    cluster.submit(node_count=2, pieces=3)
    cluster.split("NODE01", (0, 1), (1, 2), (2, 3))
    assert cluster.assigned("NODE02")["kind"] == "run"
    assert cluster.assigned("NODE03") is None


def test_a_job_uses_only_the_nodes_it_names(two_nodes) -> None:
    two_nodes.submit(nodes=["node02"])
    assert two_nodes.assigned("NODE01") is None
    assert two_nodes.assigned("NODE02")["kind"] == "plan"


def test_a_draining_node_finishes_its_task_and_goes_offline(one_node) -> None:
    nodes = one_node.coordinator.nodes
    one_node.submit()
    run = one_node.split("NODE01", (0, 5), (5, 10))
    with pytest.raises(ForbiddenError):
        nodes.set_state(ALICE, "NODE01", "draining")
    assert nodes.set_state(ADMIN, "node01", "draining")["status"] == "draining"
    assert one_node.assigned("NODE01", exited(run)) is None
    assert one_node.status("NODE01") == "offline"


@pytest.mark.parametrize("bits", [0, 1024])
def test_a_node_with_an_unusable_key_is_not_enrolled(cluster, bits) -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=bits).public_key() if bits else None
    pem = key.public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo).decode() if key else ""
    with pytest.raises(ClusterError, match="Cannot use the public key of node NODE01"):
        cluster.coordinator.nodes.enroll("node01", public_key=pem, key_storage="file")
    assert cluster.coordinator.nodes.all() == []


# =============================================================================
# 대기하는 이유
# =============================================================================


def _wait_message(cluster, job: dict) -> str:
    cluster.coordinator.sweep()
    return cluster.job(job["id"])["message"]


def test_a_job_says_that_its_nodes_were_removed(two_nodes) -> None:
    job = two_nodes.submit(nodes=["NODE02"])
    two_nodes.coordinator.nodes.remove(ADMIN, "NODE02")
    assert "None of the given nodes (NODE02) is approved" in _wait_message(two_nodes, job)
    two_nodes.add_node("NODE02")
    assert _wait_message(two_nodes, job) == ""


def test_a_job_says_that_no_node_has_its_uju_version(one_node) -> None:
    job = one_node.submit()
    first = one_node.split("NODE01", (0, 5), (5, 10))
    one_node.coordinator.nodes.set_state(ADMIN, "NODE01", "draining")
    one_node.beat("NODE01", exited(first))
    one_node.beat("NODE01", facts={"uju_version": "0.41.0"})
    one_node.coordinator.nodes.set_state(ADMIN, "NODE01", "online")

    assert one_node.assigned("NODE01") is None
    message = _wait_message(one_node, job)
    assert "No approved node reports uju 0.40.0" in message
    assert f"ujucluster resubmit {job['id']} --force" in message
    one_node.add_node("NODE02", uju_version="0.40.0")
    assert _wait_message(one_node, job) == ""


def test_a_node_with_another_agent_version_gets_no_task(cluster) -> None:
    """버전이 다른 조정자와 에이전트는 메시지의 모양이 다를 수 있습니다."""
    cluster.add_node("NODE01", agent_version="0.0.1")
    cluster.coordinator.credentials.register(ALICE, "pw")
    job = cluster.submit()
    assert cluster.assigned("NODE01") is None
    [node] = cluster.coordinator.nodes.all()
    assert (node["status"], node["label"], node["agent_version"]) == ("mismatch", "Version mismatch", "0.0.1")
    message = _wait_message(cluster, job)
    assert f"No node agent runs the same ujucluster {__version__} as the coordinator" in message
    # 노드를 먼저 올렸을 수도 있으므로 두 방향을 모두 안내합니다.
    assert "deploy the coordinator again at that version" in message
    assert f"deploy ujucluster {__version__} to the nodes again" in message

    # 버전이 달라도 드레인하고 다시 배포할 수 있습니다.
    cluster.coordinator.nodes.set_state(ADMIN, "NODE01", "draining")
    assert cluster.status("NODE01") == "offline"
    cluster.beat("NODE01", facts={"agent_version": __version__})
    cluster.coordinator.nodes.set_state(ADMIN, "NODE01", "online")
    assert cluster.assigned("NODE01")["kind"] == "plan"
    assert _wait_message(cluster, job) == ""


# =============================================================================
# 태스크를 잃은 노드
# =============================================================================


def test_a_task_the_restarted_agent_does_not_know_fails(one_node) -> None:
    job = one_node.submit()
    one_node.beat("NODE01", running(one_node.split("NODE01", (0, 5))))
    one_node.beat("NODE01")
    view = one_node.job(job["id"])
    assert view["state"] == "failed"
    assert "The agent does not have this task" in view["tasks"][1]["message"]


def test_a_task_whose_assignment_was_lost_is_assigned_again(one_node) -> None:
    """에이전트가 배정 응답을 받지 못하면 태스크를 보고하지 않습니다."""
    one_node.submit()
    plan = one_node.assigned("NODE01")
    one_node.clock.advance(31)
    again = one_node.assigned("NODE01")
    assert (again["task_id"], again["attempt"]) == (plan["task_id"], 2)


def test_the_task_of_a_disconnected_node_runs_on_another_node(two_nodes) -> None:
    job = two_nodes.submit()
    run = two_nodes.split("NODE01", (0, 5))
    two_nodes.beat("NODE01", running(run))
    two_nodes.clock.advance(301)
    two_nodes.beat("NODE02")
    two_nodes.coordinator.sweep()
    assert two_nodes.status("NODE01") == "unreachable"
    again = two_nodes.assigned("NODE02")
    assert (again["task_id"], again["attempt"]) == (run["task_id"], 2)
    assert "another node" in two_nodes.job(job["id"])["tasks"][1]["message"]

    # 다시 연결된 노드가 앞 시도를 아직 실행하고 있으면 종료하게 합니다. 두 노드가 같은 폴더에 쓰지 않습니다.
    assert two_nodes.beat("NODE01", running(run))["stale"] == [{"id": run["task_id"], "attempt": 1}]
    two_nodes.beat("NODE02", running(again))
    assert two_nodes.job(job["id"])["tasks"][1]["node"] == "NODE02"


def test_a_task_that_loses_its_node_twice_fails(two_nodes) -> None:
    job = two_nodes.submit()
    two_nodes.split("NODE01", (0, 5))
    two_nodes.coordinator.nodes.remove(ADMIN, "NODE01")
    two_nodes.assigned("NODE02")
    two_nodes.coordinator.nodes.remove(ADMIN, "NODE02")
    view = two_nodes.job(job["id"])
    assert (view["state"], view["message"]) == ("failed", "Failed pieces: 0.")
    assert view["tasks"][1]["message"] == "Removed the node from the list."


def test_removing_a_node_ends_the_job_being_canceled_on_it(one_node) -> None:
    job = one_node.submit()
    one_node.beat("NODE01", running(one_node.split("NODE01", (0, 5))))
    assert one_node.coordinator.jobs.cancel(ALICE, job["id"])["state"] == "canceling"
    one_node.coordinator.nodes.remove(ADMIN, "NODE01")
    view = one_node.job(job["id"])
    assert (view["state"], view["message"]) == ("canceled", "Canceled by corp\\alice.")
