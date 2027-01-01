"""작업의 제출, 우선순위, 취소, 다시 실행을 확인합니다."""

from __future__ import annotations

import pytest
from fakecluster import ADMIN, ALICE, BOB, exited, running

from ujucluster.coordinator.jobs import JobSpec
from ujucluster.errors import ClusterError, ConflictError, ForbiddenError

# =============================================================================
# 제출
# =============================================================================


def test_a_job_waits_until_its_owner_registers_a_credential(cluster) -> None:
    cluster.add_node("NODE01")
    job = cluster.submit()
    assert job["state"] == "credential_required"
    assert cluster.assigned("NODE01") is None
    cluster.coordinator.credentials.register(ALICE, "pw")
    assert cluster.job(job["id"])["state"] == "queued"
    assert cluster.assigned("NODE01")["kind"] == "plan"


def test_submit_refuses_wrong_paths_and_counts(cluster) -> None:
    submit = cluster.coordinator.jobs.submit
    with pytest.raises(ClusterError, match="Choose the nodes"):
        submit(ALICE, JobSpec(work_dir="/share/work"))
    with pytest.raises(ClusterError, match="absolute path"):
        submit(ALICE, JobSpec(work_dir="relative/work", node_count=1))
    with pytest.raises(ClusterError, match="larger than the given node list"):
        submit(ALICE, JobSpec(work_dir="/share/work", node_count=2, nodes=["NODE01"]))


def test_production_work_folders_are_unc_paths(cluster) -> None:
    cluster.configure(require_unc=True)
    with pytest.raises(ClusterError, match="UNC"):
        cluster.submit(work_dir="C:\\work")
    job = cluster.submit(work_dir="\\\\server\\work\\202602")
    assert (job["out_dir"], job["name"]) == ("\\\\server\\work\\202602\\out", "202602")


def test_submit_refuses_nodes_that_are_not_approved(cluster) -> None:
    """받을 노드가 없는 작업을 접수하면 이유도 없이 계속 대기합니다."""
    cluster.add_node("NODE09")
    cluster.add_node("NODE10", approve=False)
    with pytest.raises(ClusterError, match=r"NODE90 do not exist or are not approved \(approved nodes: NODE09\)"):
        cluster.submit(nodes=["node90"])
    with pytest.raises(ClusterError, match="NODE10 do not"):
        cluster.submit(nodes=["NODE09", "NODE10"])
    assert cluster.coordinator.jobs.recent() == []


def test_completion_mail_needs_mail_settings(cluster) -> None:
    with pytest.raises(ClusterError, match="mail settings"):
        cluster.submit(notify=True)


def test_the_list_filters_by_owner_and_state(one_node) -> None:
    first = one_node.submit()
    second = one_node.submit(work_dir="/share/work/202603")
    other = one_node.submit(BOB, work_dir="/share/work/202604")
    one_node.coordinator.jobs.cancel(ALICE, first["id"])

    def listed(**filters: object) -> list[int]:
        return [job["id"] for job in one_node.coordinator.jobs.recent(**filters)]

    assert listed() == [other["id"], second["id"], first["id"]]
    assert listed(owner="corp\\ALICE") == [second["id"], first["id"]]
    assert listed(states=["canceled", "credential_required"]) == [other["id"], first["id"]]
    assert listed(owner=ALICE, states=["queued"], limit=1) == [second["id"]]


# =============================================================================
# 산출물 폴더
# =============================================================================


def test_two_unfinished_jobs_do_not_share_an_output_folder(one_node) -> None:
    """두 작업이 한 폴더에 쓰면 결과가 섞이고, 덮어쓰는 제출은 실행 중인 작업의 결과를 지웁니다."""
    jobs = one_node.coordinator.jobs
    work = "\\\\srv\\share\\202602"
    first = one_node.submit(work_dir=work)
    with pytest.raises(ConflictError, match=f"unfinished job {first['id']} \\(Queued\\)"):
        one_node.submit(BOB, work_dir=work)
    # Windows 경로는 대소문자와 구분자가 달라도 같은 폴더입니다.
    with pytest.raises(ConflictError, match="is in use by"):
        one_node.submit(work_dir=work, out_dir="\\\\SRV\\share/202602/OUT/", force=True)
    with pytest.raises(ConflictError, match="is in use by"):
        jobs.resubmit(ALICE, first["id"], force=True)
    assert one_node.submit(work_dir=work, out_dir=work + "\\out2")["state"] == "queued"

    jobs.cancel(ALICE, first["id"])
    second = jobs.resubmit(ALICE, first["id"], force=True)
    assert second["out_dir"] == first["out_dir"]
    with pytest.raises(ConflictError, match=f"unfinished job {second['id']}"):
        jobs.requeue(ALICE, first["id"])


def test_requeue_is_refused_after_a_later_job_wrote_the_output_folder(one_node) -> None:
    jobs = one_node.coordinator.jobs

    def stop(job: dict, task: dict) -> None:
        jobs.cancel(ALICE, job["id"])
        one_node.beat("NODE01", exited(task, 1))
        assert one_node.job(job["id"])["state"] == "canceled"

    first = one_node.submit()
    stop(first, one_node.split("NODE01", (0, 50), (50, 100)))

    # 구간을 나누기 전에 취소한 작업은 폴더에 쓰지 않았습니다.
    unplanned = jobs.resubmit(ALICE, first["id"])
    stop(unplanned, one_node.assigned("NODE01"))
    assert jobs.requeue(ALICE, first["id"])["state"] == "queued"
    assert jobs.cancel(ALICE, first["id"])["state"] == "canceled"

    later = jobs.resubmit(ALICE, first["id"], force=True)
    stop(later, one_node.split("NODE01", (0, 50), (50, 100)))
    with pytest.raises(ConflictError, match=f"was written again by job {later['id']}"):
        jobs.requeue(ALICE, first["id"])


# =============================================================================
# 우선순위
# =============================================================================


def test_priority_goes_before_submission_order(one_node) -> None:
    one_node.coordinator.credentials.register(BOB, "pw")
    one_node.submit()
    urgent = one_node.submit(BOB, work_dir="/share/work/202603", priority="Highest")
    assert one_node.assigned("NODE01")["job_id"] == urgent["id"]


def test_the_owner_or_an_admin_can_change_the_priority_of_a_waiting_job(one_node) -> None:
    jobs = one_node.coordinator.jobs
    one_node.coordinator.credentials.register(BOB, "pw")
    first = one_node.submit()
    second = one_node.submit(BOB, work_dir="/share/work/202603")
    with pytest.raises(ForbiddenError):
        jobs.set_priority(ALICE, second["id"], "Highest")
    with pytest.raises(ClusterError, match="Unknown priority"):
        jobs.set_priority(BOB, second["id"], "urgent")
    assert jobs.set_priority(BOB, second["id"], "highest")["priority"] == "Highest"
    assert jobs.set_priority(ADMIN, first["id"], "Lowest")["priority"] == "Lowest"
    jobs.set_priority(BOB, second["id"], "Highest")  # 같은 값으로 바꾸면 기록하지 않습니다.
    assert one_node.assigned("NODE01")["job_id"] == second["id"]
    events = [row for row in one_node.coordinator.audit_events(ADMIN) if row["event"] == "job_priority"]
    assert [(row["actor"], row["job_id"], row["detail"]) for row in events] == [
        (ADMIN, first["id"], "Normal → Lowest"),
        (BOB, second["id"], "Normal → Highest"),
    ]


def test_the_priority_of_an_ended_job_is_fixed(one_node) -> None:
    job = one_node.submit()
    one_node.coordinator.jobs.cancel(ALICE, job["id"])
    with pytest.raises(ConflictError, match="has already ended"):
        one_node.coordinator.jobs.set_priority(ALICE, job["id"], "Highest")


# =============================================================================
# 취소
# =============================================================================


def test_a_running_task_is_canceled_when_the_agent_reports_its_end(one_node) -> None:
    jobs = one_node.coordinator.jobs
    job = one_node.submit()
    run = one_node.split("NODE01", (0, 5), (5, 10))
    one_node.beat("NODE01", running(run))
    with pytest.raises(ForbiddenError):
        jobs.cancel(BOB, job["id"])
    assert jobs.cancel(ALICE, job["id"])["state"] == "canceling"
    response = one_node.beat("NODE01", running(run))
    assert (response["cancel"], response["start"]) == ([run["task_id"]], [])
    one_node.beat("NODE01", exited(run, 1))
    final = one_node.job(job["id"])
    assert final["state"] == "canceled"
    assert {task["state"] for task in final["tasks"] if task["kind"] == "run"} == {"canceled"}


# =============================================================================
# 다시 실행과 다시 제출
# =============================================================================


def test_requeue_runs_only_the_unfinished_pieces(one_node) -> None:
    jobs = one_node.coordinator.jobs
    job = one_node.submit()
    first = one_node.split("NODE01", (0, 5), (5, 10))
    second = one_node.assigned("NODE01", exited(first))
    one_node.beat("NODE01", exited(second, 1))
    assert one_node.job(job["id"])["state"] == "failed"

    jobs.requeue(ALICE, job["id"])
    again = one_node.assigned("NODE01")
    assert (again["task_id"], again["attempt"]) == (second["task_id"], 2)
    merge = one_node.assigned("NODE01", exited(again))
    assert merge["kind"] == "merge"
    one_node.beat("NODE01", exited(merge))
    assert one_node.job(job["id"])["state"] == "finished"


def test_resubmit_copies_the_options_for_the_new_owner(cluster) -> None:
    cluster.add_node("NODE01")
    job = cluster.submit(pieces=4, priority="AboveNormal")
    copy = cluster.coordinator.jobs.resubmit(BOB, job["id"], out_dir="/share/work/202602/out2")
    assert copy["owner"] == BOB
    assert (copy["pieces"], copy["priority"], copy["out_dir"]) == (4, "AboveNormal", "/share/work/202602/out2")


def test_resubmit_without_its_nodes_points_to_submit(cluster) -> None:
    """`resubmit` 으로는 노드 목록을 바꿀 수 없으므로 다른 노드로 제출하는 명령을 안내합니다."""
    cluster.add_node("NODE01")
    cluster.add_node("NODE02")
    job = cluster.submit(nodes=["NODE02"])
    cluster.coordinator.nodes.remove(ADMIN, "NODE02")
    with pytest.raises(ClusterError) as caught:
        cluster.coordinator.jobs.resubmit(ALICE, job["id"], force=True)
    message = str(caught.value)
    assert f"The nodes NODE02 given for job {job['id']} do not exist or are not approved" in message
    assert "`ujucluster submit /share/work/202602 --nodes NAME[,NAME] --force`" in message
    with pytest.raises(ClusterError, match="--out /share/other"):
        cluster.coordinator.jobs.resubmit(ALICE, job["id"], out_dir="/share/other")
    assert len(cluster.coordinator.jobs.recent()) == 1


# =============================================================================
# 실패한 계약 다시 계산
# =============================================================================


def test_retry_recomputes_the_merged_output_until_no_policy_fails(one_node) -> None:
    jobs = one_node.coordinator.jobs
    job = one_node.submit()
    first = one_node.split("NODE01", (0, 5), (5, 10))
    second = one_node.assigned("NODE01", exited(first, 3))
    merge = one_node.assigned("NODE01", exited(second))
    one_node.beat("NODE01", exited(merge, 3))
    assert one_node.job(job["id"])["state"] == "partial"
    with pytest.raises(ForbiddenError):
        jobs.retry(BOB, job["id"])

    assert jobs.retry(ALICE, job["id"])["state"] == "running"
    retry = one_node.assigned("NODE01")
    assert (retry["kind"], retry["retry_target"], retry["index"]) == ("retry", "merged", 0)
    one_node.beat("NODE01", exited(retry, 3))
    assert one_node.job(job["id"])["state"] == "partial"

    jobs.retry(ALICE, job["id"])
    one_node.beat("NODE01", exited(one_node.assigned("NODE01")))
    assert one_node.job(job["id"])["state"] == "finished"
    with pytest.raises(ConflictError):
        jobs.retry(ALICE, job["id"])


def test_retry_without_merge_recomputes_only_the_partial_pieces(one_node) -> None:
    job = one_node.submit(merge=False)
    first = one_node.split("NODE01", (0, 5), (5, 10))
    second = one_node.assigned("NODE01", exited(first))
    one_node.beat("NODE01", exited(second, 3))
    one_node.coordinator.jobs.retry(ALICE, job["id"])
    retry = one_node.assigned("NODE01")
    assert (retry["retry_target"], retry["index"]) == ("part", 1)
    one_node.beat("NODE01", exited(retry))
    assert one_node.job(job["id"])["state"] == "finished"


def test_refusals_show_the_state_as_the_lists_do(one_node) -> None:
    jobs = one_node.coordinator.jobs
    waiting = one_node.submit(BOB)
    with pytest.raises(ConflictError, match="is in state Credential required. Only failed or canceled jobs"):
        jobs.requeue(BOB, waiting["id"])
    with pytest.raises(ConflictError, match="is in state Credential required. Failed policies can be recomputed"):
        jobs.retry(BOB, waiting["id"])
    jobs.cancel(BOB, waiting["id"])
    with pytest.raises(ConflictError, match=r"has already ended \(Canceled\)"):
        jobs.cancel(BOB, waiting["id"])
