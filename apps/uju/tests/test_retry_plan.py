"""재시도의 결과(패치)를 반영해도 되는지 보고, 반영한 뒤의 기록을 만듭니다(`uju.run.patch.plan_patch`)."""

from __future__ import annotations

import pytest

from uju.run.manifest import FailedPolicy, Manifest, read_manifest
from uju.run.patch import failed_rows, plan_patch
from uju.run.plan import plan_merge
from uju.run.slices import plan_shares

FILES = [("a", 10), ("b", 20)]
#: 이 기록의 실행이 계산한 범위입니다. run_id 하나, 시나리오 전체입니다.
HERE = {"run_id": 1, "scenarios": (0, 4)}


def _manifest(failed=(), **overrides) -> Manifest:
    base = {
        "num_scenarios": 4,
        "projection_months": 12,
        "run_ids": (1,),
        "policies": (0, 30),
        "scenarios": (0, 4),
        "files": plan_shares(FILES, (0, 30)),
        "build_digest": "abc",
        "model_digest": "m1",
        "axes": (("NUM_FUNDS", 2),),
        "params": (("YEAR_END_MONTH", 12),),
        "failed": tuple(failed),
    }
    base.update(overrides)
    return Manifest(**base)


def _patch(rows: dict[str, tuple[int, ...]], failed=(), **overrides) -> Manifest:
    return _manifest(failed, policy_rows=tuple(sorted(rows.items())), **overrides)


TARGET_FAILED = (
    FailedPolicy(7, "a", "KeyError: x", "table 'T'", **HERE),
    FailedPolicy(3, "a", "KeyError: x", "table 'T'", **HERE),
    FailedPolicy(3, "a", "RuntimeError: y", **HERE),  # 같은 계약의 다른 오류
    FailedPolicy(2, "b", "KeyError: x", "table 'T'", **HERE),
)


# =============================================================================
# 기록 파일
# =============================================================================
def test_patch_rows_round_trip_through_the_file(tmp_path) -> None:
    _patch({"b": (2,), "a": (3, 7)}).write(tmp_path)

    read = read_manifest(tmp_path)

    assert read.policy_rows == (("a", (3, 7)), ("b", (2,)))  # 파일 이름 순서입니다
    assert read.patch


def test_a_slice_record_is_not_a_patch(tmp_path) -> None:
    _manifest().write(tmp_path)
    read = read_manifest(tmp_path)
    assert read.policy_rows == () and not read.patch


def test_failed_rows_groups_by_run_id_and_file_without_duplicates() -> None:
    assert failed_rows(_manifest(TARGET_FAILED)) == {1: {"a": (3, 7), "b": (2,)}}
    assert failed_rows(_manifest()) == {}


def test_failed_rows_keeps_the_run_ids_apart() -> None:
    """`run_id` 마다 실패한 계약을 따로 모읍니다. 성공한 `run_id` 까지 다시 계산하면 집계에 두 번 더합니다."""
    failed = (
        FailedPolicy(3, "a", "KeyError: x", run_id=1, scenarios=(0, 4)),
        FailedPolicy(7, "a", "KeyError: x", run_id=2, scenarios=(0, 4)),
    )
    assert failed_rows(_manifest(failed, run_ids=(1, 2))) == {1: {"a": (3,)}, 2: {"a": (7,)}}


def test_merge_refuses_a_patch_record() -> None:
    with pytest.raises(ValueError, match="A patch record cannot be merged"):
        plan_merge([_patch({"a": (3,)})])


# =============================================================================
# 기록의 변화
# =============================================================================
def test_plan_patch_drops_the_fixed_and_keeps_the_refailed() -> None:
    """a:3 은 성공하고 a:7 은 다시 실패했습니다. 기록에는 b:2 와 새 오류를 적은 a:7 이 남습니다."""
    target = _manifest(TARGET_FAILED, horizon_cut=1)
    still = FailedPolicy(7, "a", "KeyError: still", "table 'T2'", **HERE)
    patch = _patch({"a": (3, 7)}, failed=(still,), horizon_cut=1)

    plan = plan_patch(target, patch)

    assert (plan.retried, plan.succeeded) == (2, 1)
    assert plan.manifest.failed == (FailedPolicy(2, "b", "KeyError: x", "table 'T'", **HERE), still)
    assert plan.manifest.horizon_cut == 2
    # 구간, 파일, 빌드 지문은 고치는 산출물의 것입니다.
    assert plan.manifest.policies == target.policies and plan.manifest.files == target.files
    assert not plan.manifest.patch and plan.manifest.build_digest == "abc"


def test_plan_patch_clears_the_record_when_everything_succeeds() -> None:
    plan = plan_patch(_manifest(TARGET_FAILED), _patch({"a": (3, 7), "b": (2,)}))
    assert plan.manifest.failed == () and (plan.retried, plan.succeeded) == (3, 3)


@pytest.mark.parametrize(
    ("target", "patch", "message"),
    [
        (_patch({"a": (3,)}), _patch({"a": (3,)}), "The target is a patch record"),
        (_manifest(TARGET_FAILED), _manifest(), "Not a patch record"),
        (
            _manifest(TARGET_FAILED),
            _patch({"a": (3,)}, axes=(("NUM_FUNDS", 8),)),
            "The run inputs of the retry differ from the shard record",
        ),
        (_manifest(TARGET_FAILED), _patch({"a": (3,)}, num_scenarios=8), "num_scenarios"),
        (_manifest(TARGET_FAILED), _patch({"a": (3,)}, build_digest="zzz"), "the builds differ"),
        (_manifest(TARGET_FAILED), _patch({"a": (3,)}, model_digest="m2"), "the models differ"),
        (_manifest(TARGET_FAILED), _patch({"a": (3,)}, scenarios=(0, 2)), "scenario range"),
        (_manifest(TARGET_FAILED), _patch({"a": (3, 4)}), "a policy that did not fail: 4 of a"),
        (_manifest(TARGET_FAILED), _patch({"a": (3, 25)}), "a policy that did not fail: 25 of a"),
        (_manifest(TARGET_FAILED), _patch({"c": (3,)}), "a policy that did not fail: 3 of c"),
        (
            _manifest(TARGET_FAILED),
            _patch({"a": (3,)}, failed=(FailedPolicy(7, "a", "KeyError: still", **HERE),)),
            "a failed policy it did not compute",
        ),
        (_manifest(TARGET_FAILED), _patch({"a": (3,)}, run_ids=(9,)), r"did not fail: 3 of a \(run_id 9\)"),
        # 일부 시나리오 구간에서만 실패한 계약은 성공한 구간의 값이 이미 집계에 들어 있습니다.
        (
            _manifest((FailedPolicy(3, "a", "KeyError: x", run_id=1, scenarios=(0, 2)),)),
            _patch({"a": (3,)}),
            "This is a partial-success output and cannot be repaired",
        ),
    ],
)
def test_plan_patch_refuses_what_it_cannot_apply(target, patch, message) -> None:
    with pytest.raises(ValueError, match=message):
        plan_patch(target, patch)


def test_plan_patch_takes_one_run_id_of_a_multi_run_id_target() -> None:
    """run_id 2 에서만 실패했으면 run_id 2 만 다시 실행합니다. run_id 1 의 기록은 그대로입니다."""
    failed = (
        FailedPolicy(3, "a", "KeyError: x", run_id=1, scenarios=(0, 4)),
        FailedPolicy(3, "a", "KeyError: x", run_id=2, scenarios=(0, 4)),
        FailedPolicy(7, "a", "KeyError: x", run_id=2, scenarios=(0, 4)),
    )
    target = _manifest(failed, run_ids=(1, 2))

    plan = plan_patch(target, _patch({"a": (3, 7)}, run_ids=(2,)))

    assert (plan.retried, plan.succeeded) == (2, 2)
    assert [(item.policy_id, item.run_id) for item in plan.manifest.failed] == [(3, 1)]


def test_a_build_that_did_not_declare_itself_is_refused() -> None:
    """기록에 빌드 지문이 없는 산출물은 고치지 않습니다. 샤드를 합칠 때와 같습니다."""
    with pytest.raises(ValueError, match="build fingerprint"):
        plan_patch(_manifest(TARGET_FAILED, build_digest=""), _patch({"b": (2,)}))
