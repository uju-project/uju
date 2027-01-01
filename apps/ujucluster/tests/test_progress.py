"""작업이 구간 나누기, 계산, 병합을 거쳐 끝나는 과정을 확인합니다."""

from __future__ import annotations

import json

import pytest
from fakecluster import ALICE, exited, plan_result, running

from ujucluster.errors import ConflictError


def test_a_job_splits_runs_and_merges(two_nodes) -> None:
    job = two_nodes.submit(node_count=2)
    plan = two_nodes.assigned("NODE01")
    assert two_nodes.password_of("NODE01", plan) == "pw"
    assert two_nodes.assigned("NODE02") is None  # 구간을 나누기 전에는 계산할 것이 없습니다.

    result = plan_result((0, 50), (50, 100))
    first = two_nodes.assigned("NODE01", exited(plan, result=result))
    second = two_nodes.assigned("NODE02")
    assert (first["kind"], first["axis"], first["slice"]) == ("run", "policies", [0, 50])
    assert second["slice"] == [50, 100]
    assert first["build_dir"] == second["build_dir"] == result["build_dir"]
    two_nodes.beat("NODE01", running(first))
    assert two_nodes.job(job["id"])["state"] == "running"

    assert two_nodes.assigned("NODE01", exited(first)) is None  # 다른 구간이 아직 실행 중입니다.
    merge = two_nodes.assigned("NODE02", exited(second, 3))
    assert (merge["kind"], merge["pieces"]) == ("merge", 2)
    assert two_nodes.job(job["id"])["state"] == "merging"
    two_nodes.beat("NODE02", exited(merge, 3))
    final = two_nodes.job(job["id"])
    assert (final["state"], final["runs_done"], final["runs_total"]) == ("partial", 2, 2)
    assert final["build_dir"] == result["build_dir"]
    logs = [task["log"].removeprefix(final["out_dir"]).replace("\\", "/") for task in final["tasks"]]
    assert logs == ["/plan.out.log", "/parts/0/task.out.log", "/parts/1/task.out.log", "/merge.out.log"]


def test_a_job_without_merge_ends_after_its_runs(one_node) -> None:
    job = one_node.submit(merge=False)
    one_node.beat("NODE01", exited(one_node.split("NODE01", (0, 10))))
    assert one_node.job(job["id"])["state"] == "finished"


def test_the_percentage_counts_the_shards_of_running_pieces(two_nodes) -> None:
    job = two_nodes.submit(node_count=2)
    first = two_nodes.split("NODE01", (0, 5), (5, 10))
    second = two_nodes.assigned("NODE02")
    two_nodes.beat("NODE01", exited(first))
    two_nodes.beat("NODE02", running(second, progress=[3, 4]))
    view = two_nodes.job(job["id"])
    assert view["percent"] == 88  # (1 + 3/4) / 2
    assert view["tasks"][2]["progress"] == "3/4"


def test_a_progress_that_is_not_a_count_is_ignored(one_node) -> None:
    """진행 상황은 사용자의 태스크가 출력한 글자에서 읽습니다. 큰 수를 적으면 작업 목록을 계산하지 못합니다."""
    job = one_node.submit()
    run = one_node.split("NODE01", (0, 5))
    for progress in ([10**400, 10**401], [-1, 4], [3]):
        one_node.beat("NODE01", running(run, progress=progress))
    assert one_node.job(job["id"])["percent"] == 0


def test_the_merge_covers_the_computed_policies_and_scenarios(one_node) -> None:
    """`[run] policies` 로 일부 계약만 계산한 작업은 그 구간을 병합합니다."""
    one_node.submit()
    plan = one_node.assigned("NODE01")
    first = one_node.assigned("NODE01", exited(plan, result=plan_result((0, 3), (3, 6), scenarios=[0, 4])))
    second = one_node.assigned("NODE01", exited(first))
    merge = one_node.assigned("NODE01", exited(second))
    assert merge["kind"] == "merge"
    assert (merge["policies"], merge["scenarios"]) == ([0, 6], [0, 4])


@pytest.mark.parametrize("missing", ["build_dir", "policies"])
def test_an_incomplete_plan_result_fails_the_job(one_node, missing) -> None:
    job = one_node.submit()
    result = plan_result((0, 10))
    del result[missing]
    one_node.beat("NODE01", exited(one_node.assigned("NODE01"), result=result))
    view = one_node.job(job["id"])
    assert view["state"] == "failed" and "unexpected shape" in view["message"]
    assert "the Agent column of `ujucluster nodes`" in view["message"]


def test_the_message_of_a_failed_task_is_the_failure_in_its_output(one_node) -> None:
    job = one_node.submit()
    tail = "[failed] The output folder is not empty: /out (old.txt)\n  → Give another output folder, or use --force.\n"
    one_node.beat("NODE01", exited(one_node.assigned("NODE01"), 1, log_tail=tail))
    view = one_node.job(job["id"])
    reason = "The output folder is not empty: /out (old.txt) → Give another output folder, or use --force."
    assert view["tasks"][0]["message"] == reason
    assert view["message"] == f"Splitting into pieces failed: {reason}"

    other = one_node.submit()
    one_node.beat("NODE01", exited(one_node.assigned("NODE01"), 2, log_tail="Traceback ...\n"))
    assert one_node.job(other["id"])["message"] == "Splitting into pieces failed: exit code 2"


# =============================================================================
# uju 버전
# =============================================================================


def test_the_node_that_splits_the_job_pins_the_uju_version(cluster) -> None:
    cluster.add_node("NODE01", uju_version="0.40.0")
    cluster.add_node("NODE02", uju_version="0.39.0")
    cluster.coordinator.credentials.register(ALICE, "pw")
    job = cluster.submit(node_count=2)
    cluster.split("NODE01", (0, 50), (50, 100))
    assert cluster.job(job["id"])["uju_version"] == "0.40.0"
    assert cluster.assigned("NODE02") is None


def test_a_failed_plan_does_not_pin_the_uju_version(one_node) -> None:
    """노드의 uju 가 잘못되어 실패한 작업은 uju 를 다시 배포한 뒤 이어서 실행할 수 있습니다."""
    job = one_node.submit()
    one_node.beat("NODE01", exited(one_node.assigned("NODE01"), 1))
    view = one_node.job(job["id"])
    assert (view["state"], view["uju_version"]) == ("failed", "")

    one_node.beat("NODE01", facts={"uju_version": "0.41.0"})
    one_node.coordinator.jobs.requeue(ALICE, job["id"])
    one_node.split("NODE01", (0, 10))
    assert one_node.job(job["id"])["uju_version"] == "0.41.0"


def test_ended_jobs_do_not_continue_on_another_uju_version(one_node) -> None:
    """다른 버전으로 이어서 계산하면 한 작업의 값이 섞이므로 거절하고 처음부터 계산하는 명령을 안내합니다."""
    jobs = one_node.coordinator.jobs
    failed = one_node.submit()
    one_node.beat("NODE01", exited(one_node.split("NODE01", (0, 5)), 1))
    partial = one_node.submit(merge=False)
    one_node.beat("NODE01", exited(one_node.split("NODE01", (0, 5)), 3))
    one_node.beat("NODE01", facts={"uju_version": "0.41.0"})

    with pytest.raises(ConflictError, match=f"resubmit {failed['id']} --force"):
        jobs.requeue(ALICE, failed["id"])
    with pytest.raises(ConflictError, match="is pinned to uju 0.40.0"):
        jobs.retry(ALICE, partial["id"])
    assert one_node.job(partial["id"])["state"] == "partial"


# =============================================================================
# 다른 버전의 조정자가 저장한 계획
# =============================================================================


def _forget_the_run_window(cluster, job_id: int) -> None:
    """저장된 계획에서 계산하는 구간을 지웁니다."""
    with cluster.store.tx() as tx:
        plan = tx.one("SELECT id, result FROM tasks WHERE job_id = ? AND kind = 'plan'", (job_id,))
        result = json.loads(plan["result"])
        del result["policies"], result["scenarios"]
        tx.update("tasks", plan["id"], result=json.dumps(result))


def test_a_job_whose_plan_cannot_be_merged_fails_before_the_merge(one_node) -> None:
    job = one_node.submit()
    run = one_node.split("NODE01", (0, 5))
    _forget_the_run_window(one_node, job["id"])
    assert one_node.assigned("NODE01", exited(run)) is None
    view = one_node.job(job["id"])
    assert view["state"] == "failed"
    assert view["message"].startswith(f"Merge failed: The split result of job {job['id']} has no run pieces")
    assert f"resubmit {job['id']} --force" in view["message"]
    assert [task["kind"] for task in view["tasks"]] == ["plan", "run"]


def test_a_job_whose_plan_cannot_be_merged_is_not_requeued(one_node) -> None:
    job = one_node.submit()
    merge = one_node.assigned("NODE01", exited(one_node.split("NODE01", (0, 5))))
    one_node.beat("NODE01", exited(merge, 1))
    _forget_the_run_window(one_node, job["id"])
    with pytest.raises(ConflictError, match="no run pieces"):
        one_node.coordinator.jobs.requeue(ALICE, job["id"])
    assert one_node.job(job["id"])["state"] == "failed"
