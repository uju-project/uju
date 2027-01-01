"""실수를 0 으로 나누면 inf 나 nan 이고, 그런 산출물이 나온 계약을 셉니다.

실행이 샤드 기록(`nonfinite_policies`)과 `[warning]` 으로 알립니다. 병합과 재시도에서 수를 합치는 규칙은 `horizon_cut`
과 같습니다.
"""

from __future__ import annotations

import pytest

from uju import Uju
from uju.cli.report import nonfinite_note
from uju.run.manifest import FailedPolicy, Manifest, read_manifest
from uju.run.patch import plan_patch
from uju.run.plan import plan_merge
from uju.run.slices import plan_shares


class _Model(Uju):
    @property
    def rate(self) -> float:
        return 0.03

    def out(self, t: int) -> float:
        return 1.0 / (self.rate * t)


FILES = (("a", 10), ("b", 10))


BUILD_DIGEST = "0123456789abcdef"


def _manifest(policies, scenarios, *, nonfinite: int = 0, failed=()) -> Manifest:
    return Manifest(
        num_scenarios=2,
        projection_months=12,
        run_ids=(1,),
        policies=policies,
        scenarios=scenarios,
        files=plan_shares(FILES, policies),
        build_digest=BUILD_DIGEST,
        failed=tuple(failed),
        nonfinite_policies=nonfinite,
    )


def test_manifest_round_trips_the_nonfinite_count(tmp_path) -> None:
    _manifest((0, 20), (0, 2), nonfinite=3).write(tmp_path)
    assert read_manifest(tmp_path).nonfinite_policies == 3


def test_merge_adds_nonfinite_counts_across_policy_shards_but_not_scenario_shards() -> None:
    """`horizon_cut` 과 같은 규칙입니다. 같은 계약의 시나리오 샤드들은 최댓값 하나로 세고, 계약 구간끼리는 더합니다."""
    by_policy = plan_merge([_manifest((0, 10), (0, 2), nonfinite=2), _manifest((10, 20), (0, 2), nonfinite=3)])
    assert by_policy.manifest.nonfinite_policies == 5
    by_scenario = plan_merge([_manifest((0, 20), (0, 1), nonfinite=4), _manifest((0, 20), (1, 2), nonfinite=1)])
    assert by_scenario.manifest.nonfinite_policies == 4


def test_the_note_names_the_count_and_the_next_step() -> None:
    note = nonfinite_note(_manifest((0, 20), (0, 2), nonfinite=7))
    assert "7 policies have non-finite values" in note and "IEEE 754" in note and "uju inspect policy" in note
    # 파이썬으로 실행하면 inf 가 아니라 `ZeroDivisionError` 라고 적습니다.
    assert "like the Python path" not in note and "ZeroDivisionError" in note


@pytest.mark.parametrize("count", [0, 2])
def test_a_patch_adds_the_retried_shard_count(count) -> None:
    failed = (FailedPolicy(3, "a", "KeyError: x", "", run_id=1, scenarios=(0, 2)),)
    target = _manifest((0, 20), (0, 2), nonfinite=1, failed=failed)
    patch = Manifest(
        num_scenarios=2,
        projection_months=12,
        run_ids=(1,),
        policies=(0, 20),
        scenarios=(0, 2),
        files=plan_shares(FILES, (0, 20)),
        build_digest=BUILD_DIGEST,
        policy_rows=(("a", (3,)),),
        nonfinite_policies=count,
    )
    plan = plan_patch(target, patch)
    assert plan.manifest.nonfinite_policies == 1 + count
