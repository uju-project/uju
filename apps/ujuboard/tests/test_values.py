"""계산한 값을 화면의 문서와 CSV 로 바꿉니다."""

from __future__ import annotations

import csv

import numpy as np
import pytest

from uju import Record, Uju, return_value
from ujuboard.graph import values as values_module
from ujuboard.graph.computed import Computed
from ujuboard.graph.export import write_values_csv
from ujuboard.graph.values import value_document

#: `series` 와 `matrix` 는 첫 축이 시간입니다.
_DTYPE = np.dtype(
    [
        ("number", "f8"),
        ("count", "i4"),
        ("series", "f8", (3,)),
        ("matrix", "f8", (3, 2)),
        ("array", "i4", (2, 3)),
        ("record", [("amount", "f8"), ("parts", "i4", (2,)), ("inner", [("rate", "f8")])]),
        ("only_arrays", [("parts", "i4", (2,))]),
    ]
)


@pytest.fixture
def computed() -> Computed:
    result = np.zeros((), dtype=_DTYPE).view(np.recarray)
    result["number"], result["count"] = 1.5, 7
    result["series"][:] = [1.0, 2.0, 3.0]
    result["matrix"][:] = np.arange(6).reshape(3, 2)
    result["array"][:] = np.arange(6).reshape(2, 3)
    result["record"]["amount"] = 7.0
    result["record"]["parts"][:] = [4, 5]
    result["record"]["inner"]["rate"] = 0.5
    return Computed(result, frozenset({"series", "matrix"}))


# =============================================================================
# 화면의 문서
# =============================================================================
def test_a_scalar(computed) -> None:
    assert value_document(computed, "number") == {
        "name": "number",
        "kind": "scalar",
        "dtype": "float",
        "value": 1.5,
        "integer": False,
    }
    assert value_document(computed, "count")["integer"] is True


def test_a_time_series_has_a_chart_and_a_table(computed) -> None:
    document = value_document(computed, "series")

    assert document["kind"] == "timeseries" and document["x"] == [0, 1, 2]
    assert document["series"] == [{"name": "series", "values": [1.0, 2.0, 3.0], "integer": False}]
    assert document["table"]["rows"] == [(0, 1.0), (1, 2.0), (2, 3.0)]


def test_the_table_includes_the_neighbours(computed) -> None:
    """시점마다 값이 하나인 이웃만 넣습니다."""
    document = value_document(computed, "series", neighbors=["matrix", "missing", "number", "series"])
    assert [column["name"] for column in document["table"]["columns"]] == ["t", "series", "series"]
    assert len(document["series"]) == 1


def test_a_time_dependent_array_has_a_column_for_each_element(computed) -> None:
    document = value_document(computed, "matrix")

    assert document["axes"] == [{"size": 2, "index": None}]
    assert [series["name"] for series in document["series"]] == ["0", "1"]
    assert document["table"]["rows"][2] == (2, 4.0, 5.0)


def test_a_picked_axis_leaves_one_column(computed) -> None:
    document = value_document(computed, "matrix", picked=[1])
    assert document["axes"] == [{"size": 2, "index": 1}]
    assert [series["values"] for series in document["series"]] == [[1.0, 3.0, 5.0]]


def test_a_wide_time_dependent_array_is_a_long_table(computed, monkeypatch) -> None:
    monkeypatch.setattr(values_module, "_MAX_COLUMNS", 1)
    document = value_document(computed, "matrix")

    assert document["kind"] == "table"
    assert [column["name"] for column in document["table"]["columns"]] == ["t", "dim_1", "value"]
    assert document["table"]["rows"][:3] == [(0, 0, 0.0), (0, 1, 1.0), (1, 0, 2.0)]


def test_an_array_is_a_table_with_a_row_for_each_element(computed) -> None:
    document = value_document(computed, "array")

    assert document["axes"] == [{"size": 2, "index": None}, {"size": 3, "index": None}]
    assert [column["name"] for column in document["table"]["columns"]] == ["dim_0", "dim_1", "value"]
    assert document["table"]["rows"] == [(row, column, 3 * row + column) for row in range(2) for column in range(3)]


def test_a_picked_number_outside_the_axis_moves_to_the_edge(computed) -> None:
    document = value_document(computed, "array", picked=[9, 1])
    assert [axis["index"] for axis in document["axes"]] == [1, 1]
    assert document["table"]["rows"] == [(1, 1, 4)]


def test_long_tables_are_cut_but_say_their_length(computed) -> None:
    cut = value_document(computed, "array", max_rows=4)["table"]
    assert (len(cut["rows"]), cut["total"]) == (4, 6)
    assert len(value_document(computed, "array", max_rows=None)["table"]["rows"]) == 6


def test_a_record_shows_its_scalar_fields_together(computed) -> None:
    document = value_document(computed, "record")
    assert document["kind"] == "table" and document["transpose"] is True
    assert [column["name"] for column in document["table"]["columns"]] == ["amount", "inner.rate"]
    assert document["table"]["rows"] == [(7.0, 0.5)]


def test_a_record_of_arrays_shows_its_first_field(computed) -> None:
    document = value_document(computed, "only_arrays")
    assert document["name"] == "only_arrays.parts" and document["kind"] == "table"


def test_a_field_is_shown_like_a_variable(computed) -> None:
    document = value_document(computed, "record", field="parts")
    assert document["name"] == "record.parts"
    assert document["table"]["rows"] == [(0, 4), (1, 5)]


def test_values_json_cannot_hold_are_null(computed) -> None:
    computed.result["series"][:] = [np.nan, np.inf, 2.0]
    assert value_document(computed, "series")["series"][0]["values"] == [None, None, 2.0]


def test_record_fields_are_listed(computed) -> None:
    assert computed.fields("record") == [
        {"name": "amount", "data_kind": "scalar", "dtype": "float", "shape": None},
        {"name": "parts", "data_kind": "array", "dtype": "int", "shape": [2]},
        {"name": "inner.rate", "data_kind": "scalar", "dtype": "float", "shape": None},
    ]
    assert computed.fields("number") == []


# =============================================================================
# 문자 값과 CSV
# =============================================================================
class _Labelled(Record):
    name: str
    amount: float


class _TextModel(Uju):
    @property
    def label(self) -> str:
        return "가입"

    def state(self, t: int) -> str:
        return "start" if t == 0 else "later"

    def tagged(self, t: int) -> _Labelled:
        out = return_value(_Labelled)
        out.name = "first" if t == 0 else "next"
        out.amount = float(t)
        return out


@pytest.fixture
def texts() -> Computed:
    model = _TextModel(projection_months=3)
    return Computed.of(model.compute(), model._get_static_analyzer())


def test_texts_are_not_drawn_on_the_chart(texts) -> None:
    label, state, tagged = (value_document(texts, name) for name in ("label", "state", "tagged"))

    assert (label["kind"], label["dtype"], label["value"]) == ("scalar", "str", "가입")
    assert state["series"] == []
    assert state["table"]["rows"] == [(0, "start"), (1, "later"), (2, "later")]
    assert [series["name"] for series in tagged["series"]] == ["amount"]
    assert tagged["table"]["rows"] == [(0, "first", 0.0), (1, "next", 1.0), (2, "next", 2.0)]


def test_csv_has_a_row_for_each_value(texts, tmp_path) -> None:
    path = tmp_path / "out" / "values.csv"

    assert write_values_csv(path, texts, ["label", "tagged"]) == 7

    rows = [tuple(row.values()) for row in csv.DictReader(path.open(encoding="utf-8"))]
    assert rows[:3] == [
        ("label", "", "", "", "가입"),
        ("tagged", "name", "0", "", "first"),
        ("tagged", "name", "1", "", "next"),
    ]
    assert rows[-1] == ("tagged", "amount", "2", "", "2.0")


def test_csv_writes_the_numbers_of_every_axis(computed, tmp_path) -> None:
    path = tmp_path / "values.csv"
    write_values_csv(path, computed, ["array", "matrix"])

    rows = {tuple(row.values()) for row in csv.DictReader(path.open(encoding="utf-8"))}
    assert ("array", "", "", "1|2", "5") in rows
    assert ("matrix", "", "2", "1", "5.0") in rows


def test_csv_of_everything_is_in_name_order(computed, tmp_path) -> None:
    path = tmp_path / "values.csv"
    write_values_csv(path, computed)

    names = [row["variable"] for row in csv.DictReader(path.open(encoding="utf-8"))]
    assert names == sorted(names) and set(names) == set(_DTYPE.names)
