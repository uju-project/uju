"""모델이 `self.` 로 부르는 표 메서드(`uju.tablemethods`)를 확인합니다.

표를 읽는 규칙은 `test_tables_table.py` 와 `test_tables_flat.py` 가 확인합니다. 여기서는 찾지 못했을 때의 동작과 예외
문구를 확인합니다.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from uju import ModelSpec, Uju, tablemethods
from uju.tables import codes
from uju.tables.codes import LaneMismatchError

JANUARY = 2026 * 12 + 1


class Model(Uju):
    pass


def _write(folder, name: str, frame: pd.DataFrame, *keys: str) -> None:
    folder.mkdir(exist_ok=True)
    (frame.set_index(list(keys)) if keys else frame).to_parquet(folder / f"{name}.parquet")


@pytest.fixture
def model(tmp_path) -> Model:
    _write(
        tmp_path,
        "Base",
        pd.DataFrame({"PLAN": ["A", "A", "B"], "AGE": [30, 31, 30], "RATE": [0.1, None, 0.3], "NEXT": ["x", "", "7"]}),
        "PLAN",
        "AGE",
    )
    _write(tmp_path, "NoKey", pd.DataFrame({"PLAN": ["A"], "SEX": ["M"], "RATE": [0.01]}))
    curves = {"SCENARIO": [1, 2], "CURRENCY": "KRW", "202601": [1.0, 10.0], "202602": [2.0, 20.0]}
    _write(tmp_path, "Curves", pd.DataFrame(curves), "SCENARIO", "CURRENCY")
    _write(tmp_path, "Discount", pd.DataFrame({"CURRENCY": ["KRW"], "202601": [7.0], "202602": [8.0]}), "CURRENCY")
    return Model(table_dirs=[tmp_path])


# =============================================================================
# 원소 하나
# =============================================================================
def test_a_lookup_reads_the_first_column_or_the_named_one(model) -> None:
    assert model.table_lookup("Base", "A", 30) == 0.1
    assert model.table_lookup("Base", "B", 30, "NEXT") == 7.0
    assert model.table_lookup_text("Base", "A", 30, "NEXT") == "X"


def test_a_blank_cell_reads_as_zero(model) -> None:
    assert model.table_lookup("Base", "A", 31) == model.table_lookup("Base", "A", 31, "NEXT") == 0.0
    assert model.table_lookup_text("Base", "A", 31, "NEXT") == ""


def test_a_text_cell_cannot_be_read_as_a_number(model) -> None:
    with pytest.raises(ValueError, match=r"got a text value: 'X'; check whether .* the text form \(\*_text\)"):
        model.table_lookup("Base", "A", 30, "NEXT", default=0.0)


def test_a_cell_is_read_by_the_row_number(model) -> None:
    """행 번호는 1부터 세고, 0 은 마지막 행입니다."""
    last = model.table_row_count("Base")
    assert [model.table_cell("Base", row, "RATE") for row in (1, last, 0, -2)] == [0.1, 0.3, 0.3, 0.1]
    assert model.table_cell("Base", 1, "AGE") == 30.0
    assert model.table_cell_text("Base", 3, "NEXT") == "7"
    assert model.table_column_count("Base") == 2


@pytest.mark.parametrize(
    ("method", "args"),
    [("table_lookup", ("A", 99)), ("table_lookup", ("A", 30, "NONE")), ("table_cell", (4, "RATE"))]
    + [("table_cell", (1, "PLAN")), ("table_cell", (1, "NONE"))],
)
def test_a_cell_that_is_not_found_takes_the_default(model, method, args) -> None:
    """첫 키 레벨은 행 번호로 읽을 수 없습니다."""
    for name, default in ((method, 0.5), (f"{method}_text", "none")):
        read = getattr(model, name)
        assert read("Base", *args, default=default) == default
        with pytest.raises(KeyError, match="Base: lookup failed"):
            read("Base", *args)


def test_a_missing_table_stops_whatever_the_default(model) -> None:
    with pytest.raises(FileNotFoundError, match="Table 'Nowhere' not found"):
        model.table_lookup("Nowhere", "A", 30, default=0.0)


def test_a_failed_lookup_says_the_number_of_key_levels(model) -> None:
    """`set_index` 를 하지 않고 저장한 표는 키 레벨이 없습니다."""
    with pytest.raises(KeyError) as caught:
        model.table_lookup("NoKey", "A", "M", "RATE")
    assert "the table has 0 key levels, 3 arguments given" in str(caught.value)
    assert "set_index([...])" in str(caught.value)


def test_a_failed_lookup_shows_numpy_keys_as_plain_values(model) -> None:
    with pytest.raises(KeyError) as caught:
        model.table_lookup("Base", np.str_("B"), np.int64(31), "RATE")
    assert "keys=('B', 31, 'RATE')" in str(caught.value)
    assert "set_index" not in str(caught.value)


# =============================================================================
# 시나리오 전부의 한 달
# =============================================================================
@pytest.fixture
def lanes(monkeypatch):
    def set_lanes(count: int) -> None:
        monkeypatch.setattr(tablemethods, "current_lanes", lambda: count)

    set_lanes(2)
    return set_lanes


def test_a_scenario_column_has_one_value_for_each_scenario(model, lanes) -> None:
    assert model.scenario_column("Curves", "KRW", 2026, 2).tolist() == [2.0, 20.0]
    assert model.scenario_column_date("Curves", "KRW", 202601).tolist() == [1.0, 10.0]
    lanes(1)
    assert model.scenario_column("Curves", "KRW", 2026, 2).tolist() == [2.0]


def test_a_table_without_the_scenario_axis_gives_one_value(model, lanes) -> None:
    assert model.scenario_column("Discount", "KRW", 2026, 1).tolist() == [7.0]


def test_a_month_outside_the_table_is_nan(model, lanes) -> None:
    assert np.isnan(model.scenario_column("Curves", "KRW", 2026, 3)).tolist() == [True, True]


@pytest.mark.parametrize(
    ("args", "error", "message"),
    [
        (("Curves", "USD"), KeyError, "no row found to build the month grid"),
        (("Curves", 1, "KRW", 3), ValueError, "the 3 keys of the scenario read match neither the 2 key levels"),
        (("Discount",), ValueError, r"the first key level \(CURRENCY\) is not an integer"),
        (("Base", "A", 30), ValueError, "the columns are not YYYYMM months"),
    ],
)
def test_a_scenario_column_that_cannot_be_read(model, lanes, args, error, message) -> None:
    with pytest.raises(error, match=message):
        model.scenario_column(*args, 2026, 1)


def test_a_scenario_column_follows_the_table_folders(model, lanes, tmp_path) -> None:
    before = model.scenario_column("Discount", "KRW", 2026, 1).tolist()
    _write(tmp_path / "other", "Discount", pd.DataFrame({"CURRENCY": ["KRW"], "202601": [9.0]}), "CURRENCY")
    model.table_dirs = [tmp_path / "other"]
    assert (before, model.scenario_column("Discount", "KRW", 2026, 1).tolist()) == ([7.0], [9.0])


# =============================================================================
# 격자 참조
# =============================================================================
def _ref(model: Model, table: str, *keys):
    return model.grid_ref(np.zeros(codes.GRID_REF_WIDTH, dtype=np.int64), table, *keys)


def test_a_grid_reference_reads_a_scenario_and_a_month(model, lanes) -> None:
    assert model.grid_cell(_ref(model, "Curves", "KRW"), 1, JANUARY + 1, default=0.0) == 20.0


@pytest.mark.parametrize(
    ("table", "keys", "month", "error", "note"),
    [
        ("Curves", ("KRW",), JANUARY + 2, KeyError, "month 202603, table months 202601~202602"),
        ("Discount", ("USD",), JANUARY, KeyError, "table 'DISCOUNT'"),
        ("Nowhere", ("KRW",), JANUARY, FileNotFoundError, "name not in the dictionary"),
        ("Curves", (1, "KRW", 3), JANUARY, ValueError, "table 'CURVES', 3 keys given, 2 key levels"),
    ],
)
def test_a_failed_grid_read_notes_the_table_or_the_month(model, lanes, table, keys, month, error, note) -> None:
    ref = _ref(model, table, *keys)
    with pytest.raises(error) as caught:
        model.grid_cell(ref, 0, month)
    assert note in caught.value.__notes__[0]
    if error is KeyError:
        assert model.grid_cell(ref, 0, month, default=0.5) == 0.5


def test_too_few_scenarios_stop_both_kinds_of_reads(model, lanes) -> None:
    lanes(3)
    ref = _ref(model, "Curves", "KRW")
    with pytest.raises(LaneMismatchError) as caught:
        model.grid_cell(ref, 0, JANUARY, default=0.0)
    message = "has 2 values, fewer than the lane count 3"
    assert f"'CURVES' {message}" in caught.value.__notes__[0]
    with pytest.raises(LaneMismatchError, match=f"'Curves' {message}"):
        model.scenario_column("Curves", "KRW", 2026, 1)


# =============================================================================
# 전역 표
# =============================================================================
def _write_settings(folder, name: str, **columns) -> None:
    """행이 변수이고 컬럼이 실행인 표입니다. 수와 문자가 한 컬럼에 있어 모두 문자입니다."""
    _write(folder, name, pd.DataFrame({"name": ["SHOCK", "LABEL", "EMPTY"], **columns}), "name")


def test_global_values_come_from_the_column_of_the_run(tmp_path) -> None:
    _write_settings(tmp_path, "run_settings", run_1=["0.1", "base", None], run_2=["0.2", "up", None])
    model = Model(table_dirs=[tmp_path], run_id=2)
    assert (model.global_value("SHOCK"), model.global_value("LABEL")) == (0.2, "UP")
    model.run_id = 1
    assert (model.global_value("SHOCK"), model.global_value("LABEL")) == (0.1, "BASE")


def test_a_global_value_is_found_whatever_the_case_of_its_name(tmp_path) -> None:
    """표의 문자는 읽을 때 접히므로, 파일의 행 이름과 호출의 이름이 어떤 대소문자여도 같은 행입니다."""
    _write(
        tmp_path, "run_settings", pd.DataFrame({"name": ["expense_rate", "LAPSE_SHOCK"], "run_1": [0.012, 1.5]}), "name"
    )
    model = Model(table_dirs=[tmp_path], run_id=1)
    assert model.global_value("expense_rate", default=0.0) == model.global_value("EXPENSE_RATE") == 0.012
    assert model.global_value("lapse_shock", default=0.0) == model.global_value("Lapse_Shock") == 1.5


def test_a_global_value_named_by_a_number_is_found_like_a_table_key(tmp_path) -> None:
    """수로 적은 이름은 표의 키처럼 정수 표기로 찾습니다. 없으면 기본값입니다."""
    _write(tmp_path, "run_settings", pd.DataFrame({"name": ["7", "RATE"], "run_1": [0.5, 0.1]}), "name")
    model = Model(table_dirs=[tmp_path], run_id=1)
    assert model.global_value(7) == model.global_value(7.0, default=0.0) == 0.5
    assert model.global_value(8, default=-1.0) == -1.0


def test_the_default_decides_the_type_of_a_global_value(tmp_path) -> None:
    _write_settings(tmp_path, "run_settings", run_1=["0.1", "base", None])
    model = Model(table_dirs=[tmp_path], run_id=1)
    assert model.global_value("SHOCK", default="") == "0.1"
    assert (model.global_value("EMPTY"), model.global_value("EMPTY", default="none")) == (0.0, "")
    assert model.global_value("MISSING", default=0.5) == 0.5
    with pytest.raises(KeyError, match="run_settings: no row named 'MISSING'"):
        model.global_value("MISSING")
    with pytest.raises(ValueError, match="'BASE'"):
        model.global_value("LABEL", default=0.0)


def test_global_table_name_chooses_the_table(tmp_path) -> None:
    _write_settings(tmp_path, "run_settings", run_1=["0.1", "base", None])
    _write_settings(tmp_path, "sensitivities", run_1=["0.9", "other", None])
    assert Model(table_dirs=[tmp_path], run_id=1, global_table_name="sensitivities").global_value("SHOCK") == 0.9


def test_global_table_name_is_a_name_and_not_a_path(tmp_path) -> None:
    """파일 이름으로 적은 확장자는 떼고, 폴더가 든 값과 절대 경로는 받지 않습니다."""
    _write_settings(tmp_path, "sensitivities", run_1=["0.9", "other", None])
    model = Model(table_dirs=[tmp_path], run_id=1, global_table_name="sensitivities.parquet")
    assert (model.global_table_name, model.global_value("SHOCK")) == ("sensitivities", 0.9)
    for bad in ("tables/sensitivities", tmp_path / "sensitivities", "", ".", ".."):
        with pytest.raises(ValueError, match="accepts only a table name"):
            model.global_table_name = bad


def test_the_model_spec_names_the_column_of_a_run(tmp_path) -> None:
    class Cases(Uju):
        uju_spec = ModelSpec(run_column="case{id}")

    _write_settings(tmp_path, "run_settings", RUN_3=["0.1", "default", None], case3=["0.3", "case", None])
    assert Cases(table_dirs=[tmp_path], run_id=3).global_value("LABEL") == "CASE"
    assert Model(table_dirs=[tmp_path], run_id=3).global_value("LABEL") == "DEFAULT"


def test_a_run_without_a_column_stops(tmp_path) -> None:
    _write_settings(tmp_path, "run_settings", run_1=["0.1", "base", None])
    with pytest.raises(KeyError, match=r"no column 'run_9' for run_id 9 \(uju_spec\.run_column = 'run_\{id\}'\)"):
        Model(table_dirs=[tmp_path], run_id=9).global_value("SHOCK", default=0.0)
