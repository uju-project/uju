"""표 파일을 표로 만드는 모듈(`uju.tables.decode`)을 확인합니다. pandas 를 거치지 않아도 같은 표가 나와야 합니다."""

from __future__ import annotations

import datetime
from dataclasses import fields

import numpy as np
import pandas as pd
import pyarrow
import pytest

from uju.tables import decode
from uju.tables.decode import build_table, read_file, table_from_frame
from uju.tables.strings import StringPool

#: pandas 를 거치지 않고 만드는 표입니다.
DIRECT = {
    "keys of every kind": pd.DataFrame(
        {
            "PLAN": ["A", "A", "B"],
            "AGE": [30, 31, 30],
            "WEIGHT": [0.5, 1.5, 2.5],
            "RATE": [0.1, 0.2, 0.3],
            "NEXT_TABLE": ["x", "", "7"],
            "COUNT": [1, 2, 3],
        }
    ).set_index(["PLAN", "AGE", "WEIGHT"]),
    "no key": pd.DataFrame({"V": [1.0, 2.0], "N": ["a", "b"]}),
    "evenly spaced integer key": pd.DataFrame({"V": [1.0, 2.0, 3.0]}, index=pd.RangeIndex(5, 8, name="ROW")),
    "key without a name": pd.DataFrame({"V": [1.0, 2.0]}, index=pd.Index([7, 3])),
    "integer float64 cannot hold": pd.DataFrame({"K": [1, 2], "BIG": [2**60, 1]}).set_index("K"),
    "small types": pd.DataFrame({"K": [1, 5], "I": [3, 4], "F": [0.5, 1.5]})
    .astype({"K": "int8", "I": "uint16", "F": "float32"})
    .set_index("K"),
}

#: pandas 로 바꾼 뒤에 만드는 표입니다.
THROUGH_PANDAS = {
    "flags": pd.DataFrame({"K": [True, False], "FLAG": [True, False]}).set_index("K"),
    "missing values": pd.DataFrame({"K": [1, 2], "T": ["a", None], "R": [1.0, np.nan]}).set_index("K"),
    "missing integers": pd.DataFrame({"K": [1, 2], "I": pd.array([3, None], dtype="Int64")}).set_index("K"),
    "categories": pd.DataFrame({"K": [1, 2], "C": pd.Categorical(["a", "b"])}).set_index("K"),
    "dates": pd.DataFrame({"K": [1, 2], "D": [datetime.date(2026, 1, 1), datetime.date(2026, 2, 1)]}).set_index("K"),
}


@pytest.mark.parametrize("name", [*DIRECT, *THROUGH_PANDAS])
def test_a_file_and_its_frame_give_the_same_table(name, tmp_path, monkeypatch) -> None:
    """표의 배열과 함께 문자열 사전의 순서도 같습니다. 배열은 사전의 코드를 담습니다."""
    path = tmp_path / "sample.parquet"
    (DIRECT | THROUGH_PANDAS)[name].to_parquet(path)
    expected = table_from_frame("sample", pd.read_parquet(path), StringPool())
    if name in DIRECT:
        monkeypatch.setattr(decode, "table_from_frame", None)
    table = build_table(read_file(path), StringPool())

    assert table.strings.texts() == expected.strings.texts()
    for field in fields(table):
        if field.name != "strings":
            np.testing.assert_equal(getattr(table, field.name), getattr(expected, field.name), err_msg=field.name)


def test_text_columns_of_missing_and_mixed_values() -> None:
    values = pd.Series(["Y", 1.5, None, " ", np.nan], dtype=object)
    table = table_from_frame("sample", pd.DataFrame({"V": values}), StringPool())
    assert [table.text(row, 0) for row in range(5)] == ["Y", "1.5", "", " ", "NAN"]
    np.testing.assert_equal(table.numeric[:, 0], [np.nan, 1.5, np.nan, np.nan, np.nan])
    assert table.blank[:, 0].tolist() == [False, False, True, True, True]


def test_dates_are_written_alike_as_a_key_and_as_a_value() -> None:
    """한 표에서 읽은 날짜로 다른 표를 찾을 수 있습니다."""
    days = pd.to_datetime(["2026-01-01", "2026-02-01"])
    table = table_from_frame("sample", pd.DataFrame({"D": days, "V": days}).set_index("D"), StringPool())
    values = [table.text(row, 0) for row in range(2)]
    assert values == ["2026-01-01 00:00:00", "2026-02-01 00:00:00"]
    assert [table.strings.get(value) for value in values] == table.keys[:, 0].tolist()


def test_a_cell_that_holds_a_list_is_text() -> None:
    """모델이 읽지 않는 표에 목록이 있어도 표를 모두 읽을 수 있습니다."""
    cells = pd.Series([np.array([1.0, 2.0]), np.array([3.0])], dtype=object)
    table = table_from_frame("sample", pd.DataFrame({"V": cells}), StringPool())
    assert [table.text(row, 0) for row in range(2)] == ["[1. 2.]", "[3.]"]
    assert np.isnan(table.numeric).all() and not table.blank.any()


def test_the_file_is_decoded_from_a_buffer_that_arrow_owns(tmp_path, monkeypatch) -> None:
    """입력이 파이썬 객체이면 프로세스가 끝날 때 중단될 수 있습니다. 매번 생기지 않으므로 입력의 자료형을 확인합니다."""
    path = tmp_path / "sample.parquet"
    DIRECT["no key"].to_parquet(path)
    sources: list = []
    original = pyarrow.BufferReader

    def recording(source):
        sources.append(source)
        return original(source)

    monkeypatch.setattr(pyarrow, "BufferReader", recording)
    assert read_file(path).arrow.num_rows == 2
    assert [type(source) for source in sources] == [pyarrow.Buffer]
