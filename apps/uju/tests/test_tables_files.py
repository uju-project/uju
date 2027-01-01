"""표 파일을 찾고 파일이 선언한 키를 읽는 함수(`uju.tables.files`)를 확인합니다.

실행 전 점검과 `uju data` 는 표를 만들지 않고 이 함수로 키를 읽으므로, 만든 표와 답이 같아야 합니다.
"""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from pyarrow import parquet

from uju.tables.files import (
    duplicate_key_counts,
    duplicate_key_rows,
    first_level_count,
    first_table_files,
    parquet_keys,
    read_parquet_frame,
)
from uju.tables.pool import TablePool

_REPO = Path(__file__).resolve().parents[3]


def _write(folder: Path, name: str, frame: pd.DataFrame, *keys: str) -> Path:
    folder.mkdir(exist_ok=True)
    path = folder / f"{name}.parquet"
    (frame.set_index(list(keys)) if keys else frame).to_parquet(path)
    return path


# =============================================================================
# 읽기
# =============================================================================
def test_read_parquet_frame_returns_the_frame_pandas_reads(tmp_path) -> None:
    frame = pd.DataFrame({"PLAN": ["A", "B"], "AGE": [30, 40], "RATE": [0.1, np.nan], "NAME": ["x", None]})
    path = _write(tmp_path, "sample", frame, "PLAN", "AGE")
    pd.testing.assert_frame_equal(read_parquet_frame(path), pd.read_parquet(path))
    pd.testing.assert_frame_equal(read_parquet_frame(str(path)), pd.read_parquet(path))


def test_the_sources_read_parquet_with_read_parquet_frame() -> None:
    """`pd.read_parquet` 에 경로를 주면 프로세스가 끝날 때 가끔 비정상 종료합니다. 재현되지 않아 소스에서 찾습니다."""
    found = [
        f"{path.relative_to(_REPO)}:{number}"
        for app in ("uju", "ujuboard")
        for path in sorted((_REPO / "apps" / app / "src").rglob("*.py"))
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if re.search(r"\bpd\.read_parquet\((?!pyarrow\.BufferReader)", line.split("#")[0])
    ]
    assert found == []


# =============================================================================
# 키 선언
# =============================================================================
def test_the_index_columns_are_the_keys(tmp_path) -> None:
    path = _write(tmp_path, "sample", pd.DataFrame({"PLAN": ["A"], "AGE": [30], "RATE": [0.1]}), "PLAN", "AGE")
    keys = parquet_keys(parquet.read_schema(path))
    assert keys.names == keys.fields == ("PLAN", "AGE")
    assert keys.value_fields == ("RATE",)


def test_an_evenly_spaced_integer_key_has_no_column(tmp_path) -> None:
    """pandas 는 간격이 일정한 정수 키(`RangeIndex`)를 시작과 끝과 간격으로만 적습니다.

    pandas 3 은 `set_index` 가 그런 키를 `RangeIndex` 로 바꾸고, pandas 2 는 컬럼으로 적습니다. 판에 기대지 않게
    `RangeIndex` 를 직접 만듭니다.
    """
    path = _write(
        tmp_path, "sample", pd.DataFrame({"RATE": [0.1, 0.2, 0.3]}, index=pd.RangeIndex(20, 35, 5, name="AGE"))
    )
    keys = parquet_keys(parquet.read_schema(path))
    assert (keys.names, keys.fields, keys.numbers) == (("AGE",), (), range(20, 35, 5))
    assert keys.value_fields == ("RATE",)


def test_a_frame_without_an_index_has_no_keys(tmp_path) -> None:
    path = _write(tmp_path, "sample", pd.DataFrame({"RATE": [0.1, 0.2]}))
    keys = parquet_keys(parquet.read_schema(path))
    assert (keys.names, keys.fields, keys.numbers, keys.value_fields) == ((), (), None, ("RATE",))


def test_a_level_without_a_name_is_named_by_its_position(tmp_path) -> None:
    path = tmp_path / "sample.parquet"
    pd.DataFrame({"RATE": [0.1, 0.2]}, index=pd.Index([7, 3])).to_parquet(path)
    assert parquet_keys(parquet.read_schema(path)).names == TablePool([tmp_path]).table("sample").key_names


# =============================================================================
# 폴더와 키의 수
# =============================================================================
def test_the_first_folder_with_the_table_wins(tmp_path) -> None:
    """실행 전 점검도 표 풀이 읽을 파일을 읽어야 합니다."""
    scenarios = {"override": 1000, "base": 2}
    for folder, count in scenarios.items():
        frame = pd.DataFrame({"SCENARIO": np.repeat(range(count), 2), "ASSET": ["A", "B"] * count, "202601": 1.0})
        _write(tmp_path / folder, "Curves", frame, "SCENARIO", "ASSET")
    dirs = [tmp_path / folder for folder in scenarios]
    path = first_table_files(dirs)["Curves"]
    assert path == TablePool(dirs).path_of("Curves") == tmp_path / "override" / "Curves.parquet"
    assert first_level_count(path) == 1000


@pytest.mark.parametrize(("key", "count"), [([1, 2, 3], 3), ([1, 1, 7], 2), (["A", "B", "C"], None)])
def test_the_first_level_is_counted_when_it_is_an_integer(tmp_path, key, count) -> None:
    path = _write(tmp_path, "sample", pd.DataFrame({"SCENARIO": key, "202601": 1.0}), "SCENARIO")
    assert first_level_count(path) == count


def test_a_file_that_is_not_parquet_has_no_level_count(tmp_path) -> None:
    path = tmp_path / "broken.parquet"
    path.write_bytes(b"not parquet")
    assert first_level_count(path) is None
    assert duplicate_key_counts([tmp_path]) == {}


# =============================================================================
# 같은 키
# =============================================================================
def test_a_nan_key_is_not_a_duplicate() -> None:
    assert duplicate_key_rows(pd.DataFrame({"PLAN": ["A", "B", np.nan, np.nan], "AGE": [1, 2, 3, 3]})) == 0
    assert duplicate_key_rows(pd.DataFrame({"PLAN": ["A", "A", "B"]})) == 1


def test_the_key_columns_alone_give_the_count_of_the_table(tmp_path) -> None:
    """키가 없는 표와 뒤 폴더의 같은 이름 표는 세지 않습니다."""
    first, second = tmp_path / "first", tmp_path / "second"
    _write(first, "Dup", pd.DataFrame({"K": ["A", "B", "A"], "V": 1.0}), "K")
    _write(first, "Two", pd.DataFrame({"K1": 1, "K2": ["x", "x", "y"], "V": 1.0}), "K1", "K2")
    _write(first, "Nan", pd.DataFrame({"K": [np.nan, np.nan], "V": 1.0}), "K")
    _write(first, "Clean", pd.DataFrame({"K": [1, 2], "V": 1.0}), "K")
    _write(first, "NoKey", pd.DataFrame({"V": [1.0, 1.0]}))
    _write(second, "Dup", pd.DataFrame({"K": [1, 3, 3, 3], "V": 1.0}), "K")
    _write(second, "Other", pd.DataFrame({"K": [7, 7], "V": 1.0}), "K")

    counts = duplicate_key_counts([first, second])
    assert counts == {"Dup": 1, "Two": 1, "Other": 1}
    tables = {table.name: table.duplicate_keys for table in TablePool([first, second]).stream_tables()}
    assert {name: count for name, count in tables.items() if count} == counts


def test_check_reports_duplicate_keys_as_a_note(tmp_path, capsys) -> None:
    from uju.cli.check import inputs

    duplicated = _write(tmp_path, "Dup", pd.DataFrame({"K": ["A", "A"], "V": [1.0, 2.0]}), "K")
    _write(tmp_path, "Clean", pd.DataFrame({"K": ["A", "B"], "V": [1.0, 2.0]}), "K")
    inputs.report_table_keys({"table_dirs": [str(tmp_path)]})
    out = capsys.readouterr().out
    assert "[info] Table 'Dup' has 1 duplicate keys; the first row is read" in out
    assert "[ok]" not in out

    duplicated.unlink()
    inputs.report_table_keys({"table_dirs": [str(tmp_path)]})
    assert "[ok] 1 table, no duplicate keys" in capsys.readouterr().out


def test_check_counts_the_tables_a_run_finds(tmp_path, capsys) -> None:
    """앞 폴더가 가린 파일은 세지 않습니다. `uju run` 이 적는 표 수와 같습니다."""
    from uju.cli.check import inputs

    first, second = tmp_path / "first", tmp_path / "second"
    _write(first, "Rates", pd.DataFrame({"K": ["A", "B"], "V": 1.0}), "K")
    _write(second, "Rates", pd.DataFrame({"K": ["A", "B"], "V": 2.0}), "K")
    _write(second, "Other", pd.DataFrame({"K": ["A", "B"], "V": 2.0}), "K")
    inputs.report_table_keys({"table_dirs": [str(first), str(second)]})
    assert "[ok] 2 tables, no duplicate keys" in capsys.readouterr().out
