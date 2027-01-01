"""실패한 계약이 있는 샤드를 `uju merge` 가 합치는지 확인합니다.

실행은 실패한 계약을 건너뛰고 `shard.json` 의 `failed_policies` 에 적은 뒤 `EXIT_PARTIAL`(3)로 끝납니다. `uju merge` 는
그 샤드를 합치고 같은 코드로 끝납니다. `uju run --jobs` 의 부모는 `test_parallel_workers.py` 가 확인합니다.
"""

from __future__ import annotations

from argparse import Namespace
from pathlib import Path

import numpy as np
import pandas as pd

from uju.cli import merge_cmd
from uju.run.manifest import EXIT_PARTIAL, FailedPolicy, Manifest, read_manifest
from uju.run.slices import Slice, plan_shares

STEM = "P"
ROWS = 6
SCENARIOS = 2
MONTHS = 3
RUN_ID = 7


def _write_part(
    out_dir: Path,
    policies: Slice,
    failed_ids: tuple[int, ...] = (),
    scenarios: Slice = (0, SCENARIOS),
) -> None:
    """샤드의 산출물과 기록을 씁니다. by_policy 는 샤드의 크기, by_scenario 와 by_month 는 전체의 크기입니다.

    실패한 계약의 기록에는 run_id 와 이 샤드의 시나리오 구간이 있습니다.
    """
    target = out_dir / str(RUN_ID)
    target.mkdir(parents=True, exist_ok=True)
    count = policies[1] - policies[0]
    values = np.arange(policies[0], policies[1], dtype=np.float64)
    failed = tuple(
        FailedPolicy(policy_id, STEM, "RuntimeError: y", run_id=RUN_ID, scenarios=scenarios) for policy_id in failed_ids
    )
    for item in failed:
        values[item.policy_id - policies[0]] = np.nan  # 건너뛴 계약의 행은 NaN
    pd.DataFrame({"V": values}).to_parquet(target / f"{STEM}.by_policy.parquet")
    pd.DataFrame({"V": np.full(SCENARIOS, float(count))}).to_parquet(target / f"{STEM}.by_scenario.parquet")
    pd.DataFrame({"V": np.full(MONTHS, float(count))}).to_parquet(target / f"{STEM}.by_month.parquet")
    Manifest(
        num_scenarios=SCENARIOS,
        projection_months=MONTHS,
        run_ids=(RUN_ID,),
        policies=policies,
        scenarios=scenarios,
        files=plan_shares([(STEM, ROWS)], policies),
        build_digest="abc",
        failed=failed,
    ).write(out_dir)


def _merge(tmp_path: Path, *parts: str) -> int:
    return merge_cmd.run(
        Namespace(
            inputs=[str(tmp_path / name) for name in parts],
            out=str(tmp_path / "all"),
            policies=None,
            scenarios=None,
            json=False,
        )
    )


def test_merge_command_carries_failures_and_exits_with_the_partial_code(tmp_path, capsys) -> None:
    """`uju merge` 는 합치되 실패 계약을 알리고 3 으로 끝납니다."""
    _write_part(tmp_path / "a", (0, 3))
    _write_part(tmp_path / "b", (3, 6), (5,))

    code = merge_cmd.run(
        Namespace(
            inputs=[str(tmp_path / "a"), str(tmp_path / "b")],
            out=str(tmp_path / "all"),
            policies=None,
            scenarios=None,
            json=False,
        )
    )

    assert code == EXIT_PARTIAL
    failed = read_manifest(tmp_path / "all").failed
    assert [(item.policy_id, item.run_id, item.scenarios) for item in failed] == [(5, RUN_ID, (0, SCENARIOS))]
    assert "1 failed policies" in capsys.readouterr().err


def test_merge_command_exits_zero_when_nothing_failed(tmp_path) -> None:
    _write_part(tmp_path / "a", (0, 3))
    _write_part(tmp_path / "b", (3, 6))

    code = merge_cmd.run(
        Namespace(
            inputs=[str(tmp_path / "a"), str(tmp_path / "b")],
            out=str(tmp_path / "all"),
            policies=None,
            scenarios=None,
            json=False,
        )
    )

    assert code == 0
    assert read_manifest(tmp_path / "all").failed == ()
    assert read_manifest(tmp_path / "all").partly_failed == ()


# =============================================================================
# 일부 시나리오에서만 실패한 계약
# =============================================================================
def test_merge_calls_the_aggregate_half_when_only_one_scenario_part_failed(tmp_path, capsys) -> None:
    """시나리오로 나눈 샤드 둘 가운데 하나에서만 계약 5 가 실패했습니다.

    성공한 샤드의 값이 by_scenario 와 by_month 에 남습니다.
    """
    _write_part(tmp_path / "s0", (0, ROWS), (5,), scenarios=(0, 1))
    _write_part(tmp_path / "s1", (0, ROWS), scenarios=(1, SCENARIOS))

    code = _merge(tmp_path, "s0", "s1")

    assert code == EXIT_PARTIAL
    assert read_manifest(tmp_path / "all").partly_failed == ((STEM, 5),)
    err = capsys.readouterr().err
    assert "failed at only some coordinates" in err and "partial" in err
    assert "excluded from aggregates" not in err


def test_merge_keeps_the_exclusion_wording_when_every_scenario_part_failed(tmp_path, capsys) -> None:
    """두 샤드 모두 실패하면 그 계약의 값은 어느 집계에도 없습니다. 집계에서 뺐다고 적습니다."""
    _write_part(tmp_path / "s0", (0, ROWS), (5,), scenarios=(0, 1))
    _write_part(tmp_path / "s1", (0, ROWS), (5,), scenarios=(1, SCENARIOS))

    code = _merge(tmp_path, "s0", "s1")

    assert code == EXIT_PARTIAL
    # 샤드마다 하나씩, 두 기록이 시나리오 전체를 덮습니다.
    assert [item.scenarios for item in read_manifest(tmp_path / "all").failed] == [(0, 1), (1, SCENARIOS)]
    assert read_manifest(tmp_path / "all").partly_failed == ()
    assert "excluded from aggregates" in capsys.readouterr().err


def test_a_policy_split_merge_is_never_half(tmp_path) -> None:
    """계약으로 나눈 샤드에서는 계약 하나가 샤드 하나에만 있으므로 일부에서만 실패할 수 없습니다."""
    _write_part(tmp_path / "a", (0, 3))
    _write_part(tmp_path / "b", (3, 6), (5,))

    assert _merge(tmp_path, "a", "b") == EXIT_PARTIAL
    assert read_manifest(tmp_path / "all").partly_failed == ()


def test_the_half_mark_survives_a_second_merge(tmp_path) -> None:
    """합친 폴더를 다시 합쳐도 일부 시나리오에서만 실패했다는 기록이 남습니다."""
    _write_part(tmp_path / "s0", (0, 3), (1,), scenarios=(0, 1))
    _write_part(tmp_path / "s1", (0, 3), scenarios=(1, SCENARIOS))
    assert (
        merge_cmd.run(
            Namespace(
                inputs=[str(tmp_path / "s0"), str(tmp_path / "s1")],
                out=str(tmp_path / "half"),
                policies="0:3",
                scenarios=None,
                json=False,
            )
        )
        == EXIT_PARTIAL
    )
    _write_part(tmp_path / "rest", (3, 6))

    assert _merge(tmp_path, "half", "rest") == EXIT_PARTIAL
    assert read_manifest(tmp_path / "all").partly_failed == ((STEM, 1),)
