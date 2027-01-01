"""집계 그룹이 있는 샤드의 병합입니다. 그룹 값은 다중 인덱스이고, 다른 그룹의 샤드는 거절합니다.

그룹 값이 데이터 컬럼이면 병합할 때 PLAN_CODE 까지 더하므로 인덱스에 둡니다(`GroupTable.indexed`).
"""

from __future__ import annotations

from argparse import Namespace

import numpy as np
import pandas as pd
import pytest

from uju.cli import merge_cmd
from uju.run import merging
from uju.run.groups import GroupTable
from uju.run.manifest import Manifest, read_manifest
from uju.run.slices import Slice, plan_shares

STEM = "mp"
ROWS = 6
SCENARIOS = 3
MONTHS = 4
RUN_ID = 1
TABLE = GroupTable(("PLAN_CODE",), ((1,), (2,)))


def _part(root, policies: Slice, value: float, table: GroupTable = TABLE) -> None:
    """샤드 하나의 산출물과 기록을 씁니다. 계약 번호가 짝수이면 첫 그룹, 홀수이면 둘째 그룹입니다."""
    target = root / str(RUN_ID)
    target.mkdir(parents=True, exist_ok=True)
    ids = np.arange(*policies)
    indexes = {
        "by_policy": table.index(ids % 2, ids, "policy_id"),
        "by_scenario": table.aggregate_index(SCENARIOS, "scenario_id"),
        "by_month": table.aggregate_index(MONTHS, "month"),
    }
    for part, index in indexes.items():
        pd.DataFrame({"V": np.full(len(index), value)}, index=index).to_parquet(target / f"{STEM}.{part}.parquet")
    Manifest(
        num_scenarios=SCENARIOS,
        projection_months=MONTHS,
        run_ids=(RUN_ID,),
        policies=policies,
        scenarios=(0, SCENARIOS),
        files=plan_shares([(STEM, ROWS)], policies),
        build_digest="0123456789abcdef",
        group_by=table.columns,
        groups=table.rows,
    ).write(root)


def _merge(tmp_path, *names: str) -> int:
    return merge_cmd.run(
        Namespace(
            inputs=[str(tmp_path / name) for name in names],
            out=str(tmp_path / "all"),
            policies=None,
            scenarios=None,
            json=False,
        )
    )


def test_grouped_parts_are_summed_by_index(tmp_path) -> None:
    _part(tmp_path / "a", (0, 3), 1.0)
    _part(tmp_path / "b", (3, 6), 10.0)

    assert _merge(tmp_path, "a", "b") == 0

    month = pd.read_parquet(tmp_path / "all" / str(RUN_ID) / f"{STEM}.by_month.parquet")
    assert month.index.names == ["PLAN_CODE", "month"]
    assert month.index.tolist() == [(1, 0), (1, 1), (1, 2), (1, 3), (2, 0), (2, 1), (2, 2), (2, 3)]
    assert month["V"].tolist() == [11.0] * 8
    scenario = pd.read_parquet(tmp_path / "all" / str(RUN_ID) / f"{STEM}.by_scenario.parquet")
    assert scenario.index.names == ["PLAN_CODE", "scenario_id"]
    assert scenario["V"].tolist() == [11.0] * 6
    # by_policy 는 계약 번호 순으로 잇되 인덱스(그룹 값, policy_id)를 보존합니다.
    policy = pd.read_parquet(tmp_path / "all" / str(RUN_ID) / f"{STEM}.by_policy.parquet")
    assert policy.index.names == ["PLAN_CODE", "policy_id"]
    assert policy.index.tolist() == [(1, 0), (2, 1), (1, 2), (2, 3), (1, 4), (2, 5)]
    assert policy["V"].tolist() == [1.0, 1.0, 1.0, 10.0, 10.0, 10.0]
    merged = read_manifest(tmp_path / "all")
    assert merged.group_by == ("PLAN_CODE",)
    assert merged.groups == ((1,), (2,))


def test_parts_with_different_group_tables_are_refused(tmp_path) -> None:
    """같은 산출물 경로라도 그룹이 다르면 더할 수 없습니다. 산출물을 읽기 전에 샤드 기록의 그룹을 비교합니다."""
    _part(tmp_path / "a", (0, 3), 1.0)
    _part(tmp_path / "b", (3, 6), 10.0, GroupTable(("PLAN_CODE",), ((1,), (3,))))

    with pytest.raises(ValueError, match="aggregation groups"):
        _merge(tmp_path, "a", "b")


def test_sum_frames_refuses_frames_whose_index_differs() -> None:
    frames = [
        pd.DataFrame({"V": [1.0, 2.0, 3.0, 4.0]}, index=groups.aggregate_index(2, "month"))
        for groups in (TABLE, GroupTable(("PLAN_CODE",), ((1,), (9,))))
    ]

    with pytest.raises(ValueError, match="differs between shards"):
        merging.sum_frames(frames, "mp.by_month")
