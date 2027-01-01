"""자격 증명의 등록, 무효, 삭제와 노드 사이의 재암호화를 확인합니다."""

from __future__ import annotations

import base64

import pytest
from fakecluster import ADMIN, ALICE, BOB, exited, running

from ujucluster.crypto import encrypt_for
from ujucluster.errors import ConflictError, ForbiddenError, UnauthorizedError

# =============================================================================
# 등록과 삭제
# =============================================================================


def test_a_wrong_password_is_not_stored(one_node) -> None:
    """틀린 비밀번호를 저장하면 노드들이 로그온에 실패하다 계정이 잠길 수 있습니다."""
    from ujucluster.coordinator.service import Coordinator

    def refuse(account: str, _password: str) -> None:
        raise UnauthorizedError(f"The password of {account} is wrong.")

    checked = Coordinator(one_node.store, one_node.coordinator.policy, verify=refuse)
    with pytest.raises(UnauthorizedError):
        checked.credentials.register(BOB, "typo")
    assert not checked.credentials.info(BOB)["registered"]


def test_only_the_owner_or_an_admin_deletes_a_credential(one_node) -> None:
    credentials = one_node.coordinator.credentials
    with pytest.raises(ForbiddenError):
        credentials.delete(BOB, ALICE)
    credentials.delete(ADMIN, ALICE)
    assert not credentials.info(ALICE)["registered"]


def test_a_job_continues_where_it_stopped_after_registering_again(one_node) -> None:
    job = one_node.submit()
    run = one_node.split("NODE01", (0, 5))
    one_node.beat("NODE01", running(run))
    one_node.coordinator.credentials.delete(ALICE)
    one_node.beat("NODE01", exited(run))
    assert one_node.job(job["id"])["state"] == "credential_required"
    one_node.coordinator.credentials.register(ALICE, "pw2")
    assert one_node.job(job["id"])["state"] == "merging"
    merge = one_node.assigned("NODE01")
    assert (merge["kind"], one_node.password_of("NODE01", merge)) == ("merge", "pw2")


def test_an_unused_credential_expires(one_node) -> None:
    job = one_node.submit()
    one_node.clock.advance(91 * 86400)
    one_node.coordinator.sweep()
    assert not one_node.coordinator.credentials.info(ALICE)["registered"]
    assert one_node.job(job["id"])["state"] == "credential_required"


def test_a_failed_logon_stops_every_node_from_using_the_password(two_nodes) -> None:
    job = two_nodes.submit(node_count=2)
    failure = exited(two_nodes.assigned("NODE01"), None, error="logon_failed", message="1326")
    assert two_nodes.assigned("NODE01", failure) is None
    assert two_nodes.assigned("NODE02") is None
    view = two_nodes.job(job["id"])
    assert (view["state"], view["tasks"][0]["state"]) == ("credential_required", "queued")
    info = two_nodes.coordinator.credentials.info(ALICE)
    assert info["registered"] and not info["valid"]

    two_nodes.coordinator.credentials.register(ALICE, "new")
    assert two_nodes.password_of("NODE02", two_nodes.assigned("NODE02")) == "new"


def test_a_decryption_without_an_assignment_is_an_alert(one_node) -> None:
    one_node.submit()
    plan = one_node.assigned("NODE01")
    one_node.beat("NODE01", running(plan), decrypts=[{"task_id": plan["task_id"], "attempt": 1}])
    one_node.beat("NODE01", running(plan), decrypts=[{"task_id": plan["task_id"], "attempt": 7}])
    events = one_node.coordinator.credentials.info(ALICE)["decrypts"]
    assert [event["alert"] for event in events] == [True, False]


# =============================================================================
# 노드의 승인과 재암호화
# =============================================================================


def _rewrap(cluster, node: str, request: dict) -> dict:
    """노드가 자기 키로 복호화한 비밀번호를 대상 노드의 공개 키로 다시 암호화합니다."""
    password = cluster.keys[node].decrypt(base64.b64decode(request["ciphertext"]))
    sealed = encrypt_for(request["target_public_key"], password, request["oaep_hash"])
    return {
        "owner": request["owner"],
        "target_node": request["target_node"],
        "ciphertext": base64.b64encode(sealed).decode("ascii"),
    }


def test_a_new_key_must_be_approved_again(cluster) -> None:
    credentials, nodes = cluster.coordinator.credentials, cluster.coordinator.nodes
    cluster.add_node("NODE01", approve=False)
    with pytest.raises(ConflictError, match="No node is approved"):
        credentials.register(ALICE, "pw")
    nodes.approve(ADMIN, "NODE01")
    credentials.register(ALICE, "pw")
    assert credentials.info(ALICE)["nodes"] == ["NODE01"]

    cluster.enroll("NODE01")
    assert cluster.status("NODE01") == "pending"
    assert credentials.info(ALICE)["nodes"] == []
    [alert] = cluster.coordinator.audit_events(ADMIN, alerts_only=True)
    assert (alert["event"], alert["node"]) == ("node_key_changed", "NODE01")


def test_a_node_that_has_the_password_encrypts_it_for_a_new_node(one_node) -> None:
    one_node.add_node("NODE02")
    [request] = one_node.beat("NODE01")["rewrap"]
    assert (request["target_node"], request["owner"]) == ("NODE02", "corp\\alice")
    one_node.beat("NODE01", rewraps=[_rewrap(one_node, "NODE01", request)])
    assert one_node.coordinator.credentials.info(ALICE)["nodes"] == ["NODE01", "NODE02"]
    one_node.submit(nodes=["NODE02"])
    assert one_node.password_of("NODE02", one_node.assigned("NODE02")) == "pw"


def test_an_unrequested_ciphertext_is_refused(one_node) -> None:
    one_node.add_node("NODE02")
    [request] = one_node.beat("NODE01")["rewrap"]
    one_node.beat("NODE02", rewraps=[_rewrap(one_node, "NODE01", request)])
    assert one_node.coordinator.credentials.info(ALICE)["nodes"] == ["NODE01"]
    [alert] = one_node.coordinator.audit_events(ADMIN, alerts_only=True)
    assert (alert["event"], alert["node"]) == ("rewrap", "NODE02")


@pytest.mark.parametrize("change", ["remove", "enroll"])
def test_another_node_takes_over_the_encryption(two_nodes, change) -> None:
    """재암호화를 맡은 노드가 없어지거나 키가 바뀌면 암호문을 가진 다른 노드가 이어받습니다."""
    two_nodes.add_node("NODE03")
    assert two_nodes.beat("NODE01")["rewrap"]
    assert two_nodes.beat("NODE02")["rewrap"] == []
    if change == "remove":
        two_nodes.coordinator.nodes.remove(ADMIN, "NODE01")
    else:
        two_nodes.enroll("NODE01")
    [request] = two_nodes.beat("NODE02")["rewrap"]
    two_nodes.beat("NODE02", rewraps=[_rewrap(two_nodes, "NODE02", request)])
    assert two_nodes.coordinator.credentials.info(ALICE)["nodes"] == ["NODE02", "NODE03"]


def test_the_owner_registers_again_when_no_node_can_decrypt(one_node) -> None:
    queued = one_node.submit()
    one_node.coordinator.nodes.remove(ADMIN, "NODE01")
    one_node.add_node("NODE01")

    info = one_node.coordinator.credentials.info(ALICE)
    assert (info["registered"], info["valid"], info["nodes"]) == (True, False, [])
    assert "No approved node holds the ciphertext" in info["reason"]
    view = one_node.job(queued["id"])
    assert view["state"] == "credential_required"
    assert "Register it again with `ujucluster creds set`" in view["message"]
    later = one_node.submit(work_dir="/share/work/202603")
    assert later["state"] == "credential_required" and "No approved node holds the ciphertext" in later["message"]
    assert one_node.assigned("NODE01") is None

    one_node.coordinator.credentials.register(ALICE, "pw2")
    assert one_node.password_of("NODE01", one_node.assigned("NODE01")) == "pw2"


def test_reinstalling_the_nodes_one_by_one_keeps_the_credential(two_nodes) -> None:
    """한 대의 키가 바뀌면 남은 노드가 다시 암호화합니다. 모두 바뀌면 암호문이 남지 않습니다."""
    credentials = two_nodes.coordinator.credentials
    two_nodes.enroll("NODE01")
    two_nodes.coordinator.nodes.approve(ADMIN, "NODE01")
    assert credentials.info(ALICE)["valid"]
    assert two_nodes.beat("NODE02")["rewrap"][0]["target_node"] == "NODE01"

    two_nodes.enroll("NODE02")
    info = credentials.info(ALICE)
    assert not info["valid"] and "No approved node holds the ciphertext" in info["reason"]
    assert two_nodes.beat("NODE01")["rewrap"] == []
