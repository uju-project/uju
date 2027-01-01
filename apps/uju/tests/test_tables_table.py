"""메모리에 읽은 표 하나(`uju.tables.table.Table`)의 조회와 원소 읽기를 확인합니다."""

from __future__ import annotations

import itertools

import numpy as np
import pandas as pd
import pytest

from uju.tables.codes import KIND_FLOAT, KIND_INT, KIND_TEXT, MISSING, NOT_MONTHS, SIM_IRREGULAR, SIM_NONE
from uju.tables.decode import table_from_frame
from uju.tables.strings import StringPool, canonical_text
from uju.tables.table import ScenarioAxis, Table, month_grid_start

RATE, NEXT_TABLE, COUNT = 0, 1, 2


def _table(frame: pd.DataFrame, *keys: str) -> Table:
    return table_from_frame("sample", frame.set_index(list(keys)) if keys else frame, StringPool())


@pytest.fixture
def table() -> Table:
    """키 둘(문자, 정수)과 값 셋(실수, 문자, 정수)이 있는 표입니다."""
    frame = pd.DataFrame(
        {
            "PLAN": ["A", "A", "B", "B"],
            "AGE": [30, 31, 30, 31],
            "RATE": [0.1, 0.2, 0.3, np.nan],
            "NEXT_TABLE": ["x", "", None, "7"],
            "COUNT": [1, 2, 3, 4],
        }
    )
    return _table(frame, "PLAN", "AGE")


# =============================================================================
# 모양과 조회
# =============================================================================
def test_the_shape_and_the_kinds_come_from_the_frame(table) -> None:
    assert (table.n_rows, table.n_keys, table.n_cols) == (4, 2, 3)
    assert table.key_names == ("PLAN", "AGE")
    assert table.key_kinds == (KIND_TEXT, KIND_INT)
    assert table.col_names == ("RATE", "NEXT_TABLE", "COUNT")
    assert table.col_kinds == (KIND_FLOAT, KIND_TEXT, KIND_INT)


def test_keys_find_the_row(table) -> None:
    assert table.row_of(("A", 30)) == 0
    assert table.row_of(("B", 31)) == 3


def test_keys_of_another_type_match_by_value(table) -> None:
    """수 레벨을 문자로, 문자 레벨을 수로 찾아도 맞습니다."""
    assert table.row_of(("A", "31")) == table.row_of(("a", 31.0)) == 1
    codes = _table(pd.DataFrame({"CODE": ["25", "0.5", "1e-07"], "V": [1.0, 2.0, 3.0]}), "CODE")
    assert [codes.row_of((key,)) for key in (25.0, 0.5, 1e-07)] == [0, 1, 2]


@pytest.mark.parametrize(
    "keys", [("C", 30), ("A", 99), ("A", "old"), ("A", None), ("A", np.nan), ("A", np.inf), ("A",), ("A", 30, 1)]
)
def test_keys_that_match_no_row_are_missing(table, keys) -> None:
    """맞는 행이 없는 키와 키 레벨 수가 다른 조회입니다."""
    assert table.row_of(keys) == MISSING


def test_column_names_ignore_case(table) -> None:
    assert table.column("RATE") == table.column("rate") == RATE
    assert table.column("PLAN") == table.column("nowhere") == MISSING


def test_an_exact_column_name_wins_over_another_case() -> None:
    table = _table(pd.DataFrame({"rate": [1.0], "RATE": [2.0]}))
    assert (table.column("rate"), table.column("RATE"), table.column("Rate")) == (0, 1, 0)


def test_a_number_finds_the_column_with_that_name() -> None:
    table = _table(pd.DataFrame({"24": [1.0], "25": [2.0]}))
    assert table.column(25.0) == 1


def test_key_levels_are_columns_with_negative_numbers(table) -> None:
    assert [table.level_or_column(name) for name in ("PLAN", "AGE", "RATE")] == [-1, -2, RATE]
    assert (table.text(2, -1), table.number(2, -2), table.text(2, -2)) == ("B", 30.0, "30")
    assert np.isnan(table.number(2, -1))
    assert not table.is_blank(2, -1)


# =============================================================================
# 원소
# =============================================================================
def test_a_cell_reads_as_a_number_a_text_or_a_blank(table) -> None:
    assert table.number(0, RATE) == 0.1
    assert table.is_blank(3, RATE)
    assert table.text(0, NEXT_TABLE) == "X"  # 문자는 대문자로 저장합니다.
    assert np.isnan(table.number(0, NEXT_TABLE)) and not table.is_blank(0, NEXT_TABLE)
    assert table.is_blank(1, NEXT_TABLE) and table.is_blank(2, NEXT_TABLE)
    assert table.number(3, NEXT_TABLE) == 7.0


def test_integer_columns_have_no_decimal_point_as_text(table) -> None:
    """이 문자열로 다른 표를 찾으므로 `'1'` 과 `'1.0'` 은 다릅니다."""
    assert table.text(0, COUNT) == "1"
    assert table.text(0, RATE) == "0.1"


def test_the_text_of_a_missing_value_follows_the_source() -> None:
    values = pd.Series([None, float("nan")], dtype=object)
    table = _table(pd.DataFrame({"K": [0, 1], "V": values}), "K")
    assert [table.text(row, 0) for row in (0, 1)] == ["", "NAN"]
    assert table.is_blank(0, 0) and table.is_blank(1, 0)


@pytest.mark.parametrize(
    ("value", "text"),
    [(25.0, "25"), (25.5, "25.5"), ("25", "25"), (np.int64(3), "3"), (np.inf, "inf"), (np.nan, "nan"), (None, "None")],
)
def test_canonical_text_drops_the_decimal_point_of_whole_numbers(value, text) -> None:
    assert canonical_text(value) == text


# =============================================================================
# 키
# =============================================================================
def test_the_first_of_the_rows_with_the_same_key_is_read() -> None:
    table = _table(pd.DataFrame({"K": ["A", "B", "A", "A"], "V": [1.0, 2.0, 3.0, 4.0]}), "K")
    assert table.duplicate_keys == 2
    assert table.row_of(("A",)) == 0


def test_nan_keys_and_tables_without_keys_have_no_duplicates() -> None:
    assert _table(pd.DataFrame({"K": [np.nan, np.nan, 1.0], "V": [1.0, 2.0, 3.0]}), "K").duplicate_keys == 0
    assert _table(pd.DataFrame({"V": [1.0, 1.0]})).duplicate_keys == 0


def test_a_named_range_index_is_a_key() -> None:
    """pandas 3 은 `set_index` 가 간격이 일정한 정수 키를 `RangeIndex` 로 바꿉니다. 판에 기대지 않게 직접 만듭니다."""
    frame = pd.DataFrame({"V": [1.0, 2.0, 3.0]}, index=pd.RangeIndex(3, name="AGE"))
    table = table_from_frame("ages", frame, StringPool())
    assert table.key_names == ("AGE",)
    assert table.row_of((2,)) == 2


def test_an_unnamed_range_index_is_not_a_key() -> None:
    table = _table(pd.DataFrame({"V": [1.0, 2.0]}))
    assert (table.n_keys, table.n_rows) == (0, 2)


def test_integer_keys_that_float64_cannot_hold_are_refused() -> None:
    with pytest.raises(ValueError, match="Key 'K' of table 'sample' has an integer that float64 cannot hold exactly"):
        _table(pd.DataFrame({"K": [2**60], "V": [1.0]}), "K")


# =============================================================================
# 월 격자와 시나리오 축
# =============================================================================
def test_the_month_grid_starts_at_the_first_column() -> None:
    table = _table(pd.DataFrame({"202511": [1.0], "202512": [2.0], "202601": [3.0]}))
    assert table.month_start == month_grid_start("sample", table.col_names) == 2025 * 12 + 11


@pytest.mark.parametrize("columns", [("202511", "202601"), ("2025",), ("202513",), ("RATE",), ()])
def test_columns_that_are_not_consecutive_months_are_not_a_month_grid(columns) -> None:
    with pytest.raises(ValueError, match="sample"):
        month_grid_start("sample", columns)
    assert _table(pd.DataFrame({name: [1.0] for name in columns}, index=[0])).month_start == NOT_MONTHS


def _axis(scenarios: list, assets: list) -> ScenarioAxis:
    return _table(pd.DataFrame({"S": scenarios, "ASSET": assets, "V": 0.0}), "S", "ASSET").scenario_axis


def test_the_scenario_axis_has_the_row_stride() -> None:
    assert _axis([1, 1, 1, 2, 2, 2], list("ABCABC")) == ScenarioAxis(stride=3, count=2, first=1.0)


def test_a_text_level_is_not_a_scenario_axis() -> None:
    assert _axis(["KRW", "USD"], ["A", "A"])[:2] == (SIM_NONE, 1)


def test_unevenly_spaced_rows_are_not_a_scenario_axis() -> None:
    assert _axis([1, 1, 2, 2], list("ABBA")).stride == SIM_IRREGULAR


def _axis_by_rows(keys: np.ndarray) -> ScenarioAxis:
    """`scenario_axis` 를 행마다 확인하는 방법으로 구합니다."""
    scenarios = np.unique(keys[:, 0])
    rows: dict[tuple, list[int]] = {}
    for row, others in enumerate(map(tuple, keys[:, 1:].tolist())):
        rows.setdefault(others, []).append(row)
    steps = {int(step) for group in rows.values() for step in np.diff(group)}
    regular = len(steps) <= 1 and all(keys[group, 0].tolist() == scenarios.tolist() for group in rows.values())
    return ScenarioAxis((steps or {0}).pop() if regular else SIM_IRREGULAR, scenarios.size, scenarios[0])


@pytest.mark.parametrize("seed", range(40))
def test_the_scenario_axis_agrees_with_a_row_by_row_check(seed) -> None:
    """고른 표, 행을 섞은 표, 행이 빠진 표, `-0.0` 이 섞인 표, 시나리오가 안쪽에서 도는 표를 만들어 비교합니다."""
    rng = np.random.default_rng(seed)
    scenarios, values, levels = rng.integers(1, 5), rng.integers(1, 4), rng.integers(1, 4)
    others = list(itertools.product(range(values), repeat=levels - 1))
    keys = np.array([(scenario + 1, *key) for scenario in range(scenarios) for key in others], dtype=np.float64)
    match rng.integers(5):
        case 1:
            keys = rng.permutation(keys)
        case 2 if len(keys) > 1:
            keys = keys[:-1]
        case 3 if levels > 1:
            keys[keys[:, 1] == 0, 1] = -0.0
        case 4 if levels > 1:
            keys = keys[np.argsort(keys[:, 1], kind="stable")]
    names = [f"K{level}" for level in range(levels)]
    frame = pd.DataFrame(keys, columns=names).astype({"K0": "int64"}).assign(V=0.0)
    assert _table(frame, *names).scenario_axis == _axis_by_rows(keys)
