"""집계 그룹(`uju.run.groups`): `[run] group_by` 로 만드는 그룹의 목록, 계약마다의 그룹 번호, 산출물의 인덱스."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from uju.run.groups import GroupTable


def _policies(folder, name: str, **columns) -> None:
    folder.mkdir(exist_ok=True)
    pd.DataFrame(columns).to_parquet(folder / f"{name}.parquet")


def _files(folder):
    return sorted(folder.glob("*.parquet"))


# =============================================================================
# 그룹의 목록
# =============================================================================
def test_build_collects_sorted_distinct_rows_across_files(tmp_path) -> None:
    folder = tmp_path / "policies"
    _policies(folder, "b", PLAN_CODE=[3, 1, 3], W=[1.0, 2.0, 3.0])
    _policies(folder, "a", PLAN_CODE=[2, 1], W=[1.0, 2.0])

    table = GroupTable.build(["PLAN_CODE"], _files(folder))

    assert table.columns == ("PLAN_CODE",)
    assert table.rows == ((1,), (2,), (3,))
    assert table.count == 3
    assert table.describe() == "PLAN_CODE: 3 groups"


def test_build_makes_a_composite_key_from_several_columns(tmp_path) -> None:
    folder = tmp_path / "policies"
    _policies(folder, "a", PLAN_CODE=[1, 1, 2], REGION=["EAST", "WEST", "EAST"])

    table = GroupTable.build(["PLAN_CODE", "REGION"], _files(folder))

    assert table.rows == ((1, "EAST"), (1, "WEST"), (2, "EAST"))


def test_build_folds_text_and_turns_nan_into_none(tmp_path) -> None:
    """문자는 모델이 계약을 읽을 때처럼 대문자로 맞추고, 빈 값은 `None` 하나로 모읍니다."""
    folder = tmp_path / "policies"
    _policies(folder, "a", REGION=["east", "EAST", "west"], RATE=[0.1, math.nan, 0.1])

    assert GroupTable.build(["REGION"], _files(folder)).rows == (("EAST",), ("WEST",))
    assert GroupTable.build(["RATE"], _files(folder)).rows == ((0.1,), (None,))


def test_build_resolves_a_column_by_case_and_reports_missing_ones(tmp_path) -> None:
    folder = tmp_path / "policies"
    _policies(folder, "a", PLAN_CODE=[1])

    assert GroupTable.build(["plan_code"], _files(folder)).rows == ((1,),)
    with pytest.raises(ValueError, match="has no aggregation columns: POLICY_NO"):
        GroupTable.build(["PLAN_CODE", "POLICY_NO"], _files(folder))


def test_build_refuses_a_column_whose_kind_differs_between_files(tmp_path) -> None:
    folder = tmp_path / "policies"
    _policies(folder, "a", PLAN_CODE=[1])
    _policies(folder, "b", PLAN_CODE=["X"])

    with pytest.raises(ValueError, match="differs between files"):
        GroupTable.build(["PLAN_CODE"], _files(folder))


def test_no_columns_is_one_anonymous_group() -> None:
    table = GroupTable.build([], [])

    assert table == GroupTable()
    assert table.count == 1
    assert table.describe() == ""
    assert table.to_job() == {}


# =============================================================================
# 계약마다의 그룹 번호
# =============================================================================
def test_positions_follow_the_group_table(tmp_path) -> None:
    folder = tmp_path / "policies"
    _policies(folder, "a", PLAN_CODE=[3, 1, 3, 2])
    table = GroupTable.build(["PLAN_CODE"], _files(folder))

    assert table.positions(folder / "a.parquet", range(4)).tolist() == [2, 0, 2, 1]
    assert table.positions(folder / "a.parquet", [3, 0]).tolist() == [1, 2]


def test_without_groups_every_policy_is_in_the_first_group(tmp_path) -> None:
    assert GroupTable().positions(tmp_path / "a.parquet", range(3)).tolist() == [0, 0, 0]


def test_positions_reject_a_key_outside_the_table(tmp_path) -> None:
    """그룹의 목록을 만든 뒤에 계약 파일이 바뀌었습니다. 샤드마다 그룹이 달라지므로 중단합니다."""
    folder = tmp_path / "policies"
    _policies(folder, "a", PLAN_CODE=[1, 2])
    table = GroupTable(("PLAN_CODE",), ((1,),))

    with pytest.raises(ValueError, match="is not in the group table"):
        table.positions(folder / "a.parquet", range(2))


def test_the_table_round_trips_through_the_job() -> None:
    table = GroupTable(("PLAN_CODE", "REGION"), ((1, "EAST"), (None, "WEST")))

    job = table.to_job()

    assert job == {"group_by": ["PLAN_CODE", "REGION"], "groups": [[1, "EAST"], [None, "WEST"]]}
    assert GroupTable.from_job(job) == table
    assert GroupTable.from_job({}) == GroupTable()


# =============================================================================
# 산출물의 인덱스
# =============================================================================
def test_aggregates_carry_the_group_values_as_index_levels() -> None:
    """그룹 값이 데이터 컬럼이면 `uju merge` 가 샤드를 더할 때 그 값까지 더합니다."""
    index = GroupTable(("PLAN_CODE",), ((1,), (2,))).aggregate_index(3, "month")

    assert index.names == ["PLAN_CODE", "month"]
    assert index.tolist() == [(1, 0), (1, 1), (1, 2), (2, 0), (2, 1), (2, 2)]


def test_aggregates_without_groups_keep_a_plain_index() -> None:
    index = GroupTable().aggregate_index(2, "scenario_id")

    assert index.name == "scenario_id"
    assert index.tolist() == [0, 1]


def test_policies_carry_their_group_and_their_number_in_the_file() -> None:
    index = GroupTable(("PLAN_CODE",), ((1,), (3,))).index(np.array([0, 1]), range(1, 3), "policy_id")

    assert index.names == ["PLAN_CODE", "policy_id"]
    assert index.tolist() == [(1, 1), (3, 2)]


def test_policies_without_groups_carry_only_their_number() -> None:
    index = GroupTable().index(np.zeros(2, dtype=np.int64), range(5, 7), "policy_id")

    assert index.name == "policy_id"
    assert index.tolist() == [5, 6]


def test_the_index_survives_parquet(tmp_path) -> None:
    """`uju merge` 는 parquet 에서 읽은 인덱스로 샤드를 맞춥니다."""
    index = GroupTable(("PLAN_CODE", "REGION"), ((1, "EAST"), (2, "WEST"))).aggregate_index(2, "scenario_id")
    pd.DataFrame({"OUT": [1.0, 2.0, 3.0, 4.0]}, index=index).to_parquet(tmp_path / "x.parquet")

    back = pd.read_parquet(tmp_path / "x.parquet")

    assert back.index.names == ["PLAN_CODE", "REGION", "scenario_id"]
    assert back.index.equals(index)
