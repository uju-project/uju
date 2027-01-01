"""이어 붙인 표 풀(`uju.tables.flat`)과 격자 참조(`uju.tables.grid`)를 확인합니다.

배열로 읽은 답이 표 하나씩 읽은 답과 같아야 하고, 격자 참조가 찾은 표만 담는 풀(`GridTables`)로 읽어도 같아야 합니다.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd
import pytest

from uju.compiler.prep.tableview import TableView
from uju.core import Uju
from uju.markers import RAISE
from uju.tables import codes
from uju.tables.codes import LaneMismatchError, TableMissingError
from uju.tables.flat import FlatTables, GridTables, build_flat_tables
from uju.tables.grid import grid_cell, grid_ref
from uju.tables.pool import TablePool

JANUARY = 2026 * 12 + 1


def _write(folder, name: str, frame: pd.DataFrame, *keys: str) -> None:
    (frame.set_index(list(keys)) if keys else frame).to_parquet(folder / f"{name}.parquet")


@pytest.fixture
def pool(tmp_path) -> TablePool:
    _write(
        tmp_path,
        "Curves",
        pd.DataFrame(
            {
                "SCENARIO": [1, 1, 2, 2],
                "CURRENCY": ["KRW", "USD", "KRW", "USD"],
                "202601": [1.0, 5.0, 10.0, 50.0],
                "202602": [2.0, 6.0, 20.0, 60.0],
                "202603": [3.0, 7.0, 30.0, np.nan],
            }
        ),
        "SCENARIO",
        "CURRENCY",
    )
    _write(tmp_path, "Discount", pd.DataFrame({"CURRENCY": ["KRW", "EUR"], "202601": [7.0, 0.5]}), "CURRENCY")
    _write(tmp_path, "Ages", pd.DataFrame({"AGE": [31, 30, 30], "202601": [0.1, 0.2, 0.3]}), "AGE")
    _write(
        tmp_path,
        "Mixed",
        pd.DataFrame({"PLAN": ["A", "B"], "NEXT": ["Ages", None], "RATE": [0.1, np.nan], "next": [1, 2]}),
        "PLAN",
    )
    uneven = pd.DataFrame({"SCENARIO": [1, 1, 2, 2], "CURRENCY": ["KRW", "USD", "USD", "KRW"], "202601": 1.0})
    _write(tmp_path, "Uneven", uneven, "SCENARIO", "CURRENCY")
    return TablePool([tmp_path])


# =============================================================================
# 배열
# =============================================================================
def _number(pool: TablePool, tables: FlatTables, name: str) -> int:
    return int(tables.code_table[pool.strings.get(name)])


def test_the_tables_are_numbered_in_the_order_of_their_names(pool) -> None:
    tables = build_flat_tables(pool)
    names = ["Ages", "Curves", "Discount", "Mixed", "Uneven"]
    assert [_number(pool, tables, name) for name in names] == list(range(5))
    assert not any(array.flags.writeable for array in tables)


def test_the_arrays_hold_the_matrices_of_each_table(pool) -> None:
    tables = build_flat_tables(pool)
    for number, table in enumerate(pool.stream_tables()):
        rows, keys, cols = (int(sizes[number]) for sizes in (tables.n_rows, tables.n_keys, tables.n_cols))
        assert (rows, keys, cols) == (table.n_rows, table.n_keys, table.n_cols)
        start = tables.key_off[number]
        np.testing.assert_array_equal(tables.keys[start : start + rows * keys].reshape(keys, rows).T, table.keys)
        in_order = tables.sorted_keys[start : start + rows * keys].reshape(keys, rows).T
        order = tables.sorted_rows[tables.row_off[number] :][:rows]
        np.testing.assert_array_equal(in_order, table.keys[order])
        np.testing.assert_array_equal(tables.numeric[tables.val_off[number] :][: rows * cols], table.numeric.ravel())
        assert tables.month_start[number] == table.month_start
        axis = tables.sim_stride[number], tables.sim_count[number], tables.sim_first[number]
        np.testing.assert_equal(axis, tuple(table.scenario_axis))


def test_only_tables_with_text_columns_have_text_arrays(pool) -> None:
    """원소마다 13바이트가 8바이트가 됩니다. 그런 표의 빈칸은 NaN 입니다."""
    tables = build_flat_tables(pool)
    mixed = pool.table("Mixed")
    assert tables.tx_off.tolist() == [-1, -1, -1, 0, -1]
    np.testing.assert_array_equal(tables.texts, mixed.texts.ravel())
    np.testing.assert_array_equal(tables.blank, mixed.blank.ravel())


def test_columns_are_sorted_by_the_code_of_the_name(pool) -> None:
    """이름의 대소문자만 다른 컬럼은 앞의 것만 남고, 키 레벨은 음수 번호입니다."""
    tables = build_flat_tables(pool)
    number = _number(pool, tables, "Mixed")

    def columns(prefix: str) -> dict[str, int]:
        first, last = getattr(tables, f"{prefix}_off")[number : number + 2]
        found = getattr(tables, f"{prefix}_code")[first:last]
        assert found.tolist() == sorted(found.tolist())
        return {pool.strings.text(code): int(at) for code, at in zip(found, getattr(tables, f"{prefix}_index")[first:])}

    assert columns("cols") == {"NEXT": 0, "RATE": 1}
    assert columns("flat") == {"PLAN": -1, "NEXT": 0, "RATE": 1}


def test_strings_that_are_the_notation_of_a_number_are_found_by_the_number(tmp_path) -> None:
    """`"1.50"` 은 1.5 의 표기가 아니므로 1.5 로 찾을 수 없습니다."""
    _write(tmp_path, "Codes", pd.DataFrame({"K": ["31", "1.5", "1.50", "x"], "V": 1.0}), "K")
    pool = TablePool([tmp_path])
    tables = build_flat_tables(pool)
    found = {value: pool.strings.text(code) for value, code in zip(tables.canon_value, tables.canon_code, strict=True)}
    assert found == {1.5: "1.5", 31.0: "31"}


def test_tables_with_nan_keys_are_marked(tmp_path) -> None:
    _write(tmp_path, "Nan", pd.DataFrame({"K": [1.5, np.nan], "V": 1.0}), "K")
    _write(tmp_path, "Plain", pd.DataFrame({"K": [1.5, 2.5], "V": 1.0}), "K")
    assert build_flat_tables(TablePool([tmp_path])).key_nan.tolist() == [True, False]


def test_a_folder_without_tables_gives_empty_arrays(tmp_path) -> None:
    tables = build_flat_tables(TablePool([tmp_path]))
    assert {len(array) for name, array in zip(tables._fields, tables) if not name.endswith("_off")} == {0}


def test_duplicate_keys_are_logged(pool, caplog) -> None:
    with caplog.at_level(logging.INFO, logger="uju.tables"):
        build_flat_tables(pool)
    assert [record.getMessage() for record in caplog.records] == [
        "[info] Table 'Ages' has 1 duplicate keys; the first row is read"
    ]


def test_the_prep_program_reads_the_arrays_without_a_copy(pool) -> None:
    """복사하면 워커마다 풀 크기의 메모리를 씁니다."""
    tables = build_flat_tables(pool)
    view = TableView(tables, pool.strings).struct
    for name in ("numeric", "texts", "blank", "sorted_keys"):
        assert getattr(view, name) == getattr(tables, name).ctypes.data


# =============================================================================
# 격자 참조
# =============================================================================
class _Grids:
    """표 풀 하나로 참조를 만들고 읽습니다."""

    def __init__(self, pool: TablePool, small: bool) -> None:
        self._pool = pool
        self._small = GridTables(pool) if small else None
        self._tables = None if small else build_flat_tables(pool)

    def ref(self, name: str, *keys, lanes: int = 1) -> np.ndarray:
        tables = self._tables or self._small.tables_for(name)
        return grid_ref(np.zeros(codes.GRID_REF_WIDTH, dtype=np.int64), tables, self._pool.strings, name, keys, lanes)

    def cell(self, ref, scenario: int, month: int, default=RAISE) -> float:
        tables = self._tables or self._small.current()
        return grid_cell(tables.numeric, ref, scenario, month, default)


@pytest.fixture(params=["all tables", "tables read so far"])
def grids(pool, request) -> _Grids:
    return _Grids(pool, small=request.param != "all tables")


def test_a_reference_reads_the_cell_of_a_scenario_and_a_month(grids) -> None:
    ref = grids.ref("Curves", "USD", lanes=2)
    assert [[grids.cell(ref, scenario, JANUARY + at) for at in (0, 1)] for scenario in (0, 1)] == [
        [5.0, 6.0],
        [50.0, 60.0],
    ]


def test_every_scenario_reads_the_same_row_of_a_table_without_the_axis(grids) -> None:
    ref = grids.ref("discount", "eur", lanes=2)
    assert [grids.cell(ref, scenario, JANUARY) for scenario in (0, 1)] == [0.5, 0.5]


@pytest.mark.parametrize("key", [30, 30.0, "30"])
def test_keys_match_by_value_and_the_first_row_is_read(grids, key) -> None:
    assert grids.cell(grids.ref("Ages", key), 0, JANUARY) == 0.2


def test_a_reference_stays_valid_when_more_tables_are_added(pool) -> None:
    grids = _Grids(pool, small=True)
    ref = grids.ref("Discount", "KRW")
    assert set(pool.loaded()) == {"Discount"}
    grids.ref("Ages", 30)
    grids.ref("Nowhere", 30)
    assert set(pool.loaded()) == {"Discount", "Ages"}
    assert grids.cell(ref, 0, JANUARY) == 7.0


def test_a_missing_row_or_month_takes_the_default(grids) -> None:
    ref, no_row = grids.ref("Discount", "KRW"), grids.ref("Discount", "USD")
    assert grids.cell(ref, 0, JANUARY + 1, default=0.5) == grids.cell(ref, 0, JANUARY - 1, default=0.5) == 0.5
    assert grids.cell(no_row, 0, JANUARY, default=0.5) == 0.5
    with pytest.raises(KeyError) as caught:
        grids.cell(ref, 0, JANUARY + 1)
    assert caught.value.args == (codes.GRID_MONTH_MISSING, JANUARY + 1, JANUARY, 1)
    with pytest.raises(KeyError) as caught:
        grids.cell(no_row, 0, JANUARY)
    assert caught.value.args[0] == codes.GRID_ROW_MISSING


@pytest.mark.parametrize("default", [RAISE, 0.0])
@pytest.mark.parametrize(
    ("name", "keys", "error", "args"),
    [
        ("Nowhere", ("KRW",), TableMissingError, (codes.TABLE_MISSING,)),
        ("Curves", ("KRW",), LaneMismatchError, (codes.LANE_MISMATCH, 2, 3)),
        ("Curves", (), ValueError, (codes.SCENARIO_KEY_COUNT, 0, 2)),
        ("Curves", (1, "KRW", 2), ValueError, (codes.SCENARIO_KEY_COUNT, 3, 2)),
        ("Discount", (), ValueError, (codes.SIM_NOT_INTEGER,)),
        ("Uneven", ("KRW",), ValueError, (codes.SIM_NOT_REGULAR,)),
    ],
)
def test_a_reference_that_cannot_be_read_stops_the_read(grids, name, keys, error, args, default) -> None:
    """계산하지 않는 가지의 참조도 만들므로 참조를 만들 때는 중단하지 않습니다. 읽을 때는 기본값이 있어도 중단합니다."""
    ref = grids.ref(name, *keys, lanes=3)
    with pytest.raises(error) as caught:
        grids.cell(ref, 0, JANUARY, default)
    message, _table, *numbers = caught.value.args
    assert (message, *numbers) == args


@pytest.mark.parametrize("default", [RAISE, 0.0])
@pytest.mark.parametrize("scenario", [-1, 2, 100_000])
def test_a_scenario_number_outside_the_table_stops_the_read(grids, scenario, default) -> None:
    """확인하지 않으면 풀에서 이웃한 행이나 다른 표의 값을 읽습니다. 표에 없는 달이어도 기본값을 주지 않습니다."""
    ref = grids.ref("Curves", "USD", lanes=2)
    for month in (JANUARY, JANUARY - 1):
        with pytest.raises(IndexError) as caught:
            grids.cell(ref, scenario, month, default)
        assert caught.value.args == (codes.GRID_SCENARIO_OUTSIDE, scenario, 2)


def test_a_reference_of_one_scenario_reads_the_same_row_whatever_the_number(grids) -> None:
    ref = grids.ref("discount", "eur", lanes=2)
    assert grids.cell(ref, 7, JANUARY) == grids.cell(ref, -3, JANUARY) == 0.5


def test_a_blank_cell_stops_the_read(grids) -> None:
    with pytest.raises(ValueError) as caught:
        grids.cell(grids.ref("Curves", "USD", lanes=2), 1, JANUARY + 2, default=0.0)
    assert caught.value.args == (codes.GRID_CELL_NOT_NUMBER, JANUARY + 2, JANUARY)


def test_a_table_that_is_not_a_month_grid_has_no_reference(grids) -> None:
    with pytest.raises(ValueError, match="cannot be read as a month grid"):
        grids.ref("Mixed", "A")


# =============================================================================
# 모델이 쓰는 풀
# =============================================================================
@pytest.fixture
def model(pool) -> Uju:
    class Model(Uju):
        pass

    return Model(table_dirs=pool.dirs)


def _read(model: Uju) -> float:
    ref = model.grid_ref(np.zeros(codes.GRID_REF_WIDTH, dtype=np.int64), "Discount", "KRW")
    return model.grid_cell(ref, 0, JANUARY)


def test_a_model_reads_only_the_tables_its_grids_need(model) -> None:
    assert _read(model) == 7.0
    assert set(model._get_table_pool().loaded()) == {"Discount"}


def test_a_model_keeps_the_pool_it_opened_first(model) -> None:
    """C 엔진은 표 전부의 풀을 읽으므로, 그 풀을 먼저 열었으면 참조도 그 풀의 위치입니다."""
    tables = model._get_flat_tables()
    assert model._get_grid_tables("Discount") is tables
    assert _read(model) == 7.0


def test_a_reference_outlives_the_opening_of_the_full_pool(model) -> None:
    ref = model.grid_ref(np.zeros(codes.GRID_REF_WIDTH, dtype=np.int64), "Discount", "EUR")
    model._get_flat_tables()
    assert model.grid_cell(ref, 0, JANUARY) == 0.5
