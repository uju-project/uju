"""CSV 와 xlsx 를 키가 있는 parquet 으로 바꾸는 `uju data convert` 와, parquet 의 키와 컬럼을 보는 `uju data show`
입니다.

키는 pandas 메타데이터의 `index_columns` 에 적습니다. 숫자 모양의 문자열은 바꾸지 않고 `[warning]` 으로 셉니다. 이미
있는 파일은 `--force` 없이 덮어쓰지 않습니다.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest
from pyarrow import parquet

from uju.cli import data_cmd
from uju.cli.data_cmd import emptied_words, match_keys, numeric_strings, zero_led_numbers
from uju.cli.main import main
from uju.cli.output import JSON_FORMAT_VERSION


def _data(capsys, *argv: str) -> tuple[int, str, str]:
    status = main(["data", *argv])
    captured = capsys.readouterr()
    return status, captured.out, captured.err


def _index_columns(path: Path) -> list:
    return list((parquet.read_schema(path).pandas_metadata or {}).get("index_columns") or [])


def _rates_csv(folder: Path) -> Path:
    path = folder / "rates.csv"
    path.write_text("PROD,SEX,AGE,RATE\nA,M,30,0.01\nA,F,30,0.02\nB,M,40,0.03\n", encoding="utf-8")
    return path


# =============================================================================
# convert
# =============================================================================
def test_convert_writes_the_keys_as_the_parquet_index(tmp_path, capsys) -> None:
    source = _rates_csv(tmp_path)
    tables = tmp_path / "tables"

    status, out, err = _data(capsys, "convert", str(source), "--out", str(tables), "--keys", "PROD,SEX")

    assert status == 0
    assert f"[done] 1 file: {tables}" in out and "[warning]" not in err
    written = tables / "rates.parquet"
    # 표를 읽는 쪽은 pandas 메타데이터 `index_columns` 에서 키를 얻습니다.
    assert _index_columns(written) == ["PROD", "SEX"]
    frame = pd.read_parquet(written)
    assert frame.index.names == ["PROD", "SEX"] and list(frame.columns) == ["AGE", "RATE"]
    assert frame.loc[("A", "F"), "RATE"] == 0.02


def test_convert_without_keys_is_a_keyless_table_the_policy_shape(tmp_path, capsys) -> None:
    source = _rates_csv(tmp_path)

    status, _out, _err = _data(capsys, "convert", str(source), "--out", str(tmp_path / "policies"))

    assert status == 0
    written = tmp_path / "policies" / "rates.parquet"
    (index,) = _index_columns(written)
    assert isinstance(index, dict) and index["kind"] == "range"  # 키가 없으면 RangeIndex 입니다
    assert list(pd.read_parquet(written).columns) == ["PROD", "SEX", "AGE", "RATE"]


def test_convert_keeps_numeric_strings_and_counts_them_as_a_warning(tmp_path, capsys) -> None:
    source = tmp_path / "premium.csv"
    source.write_text('KEY,PREMIUM,NOTE\nA,"1,000.0",x\nB,"2,500",y\nC,3,z\n', encoding="utf-8")

    status, _out, err = _data(capsys, "convert", str(source), "--out", str(tmp_path / "t"), "--keys", "KEY")

    assert status == 0
    assert (
        "[warning] premium.csv column 'PREMIUM': 2 numeric strings not read as numbers (for example '1,000.0') were left as they are"
        in err
    )
    frame = pd.read_parquet(tmp_path / "t" / "premium.parquet")
    assert frame["PREMIUM"].tolist() == ["1,000.0", "2,500", "3"]  # 바꾸지 않았습니다


def test_convert_warns_about_values_that_pandas_read_differently_from_the_source(tmp_path, capsys) -> None:
    """`007` 은 7 이 되고 낱말 `NA` 는 빈 값이 됩니다. 값은 읽은 대로 쓰고 `[warning]` 으로 알립니다."""
    source = tmp_path / "plans.csv"
    source.write_text("CODE,PLAN,RATE\n007,NA,0.5\n010,eq,NULL\n100,,1.5\n", encoding="utf-8")

    status, _out, err = _data(capsys, "convert", str(source), "--out", str(tmp_path / "t"))

    assert status == 0
    assert "[warning] plans.csv column 'PLAN': 1 value was read as empty (for example 'NA')" in err
    assert "[warning] plans.csv column 'RATE': 1 value was read as empty (for example 'NULL')" in err
    assert (
        "[warning] plans.csv column 'CODE': 2 values with leading zeros were read as numbers (for example '007' as 7)"
        in err
    )
    frame = pd.read_parquet(tmp_path / "t" / "plans.parquet")
    assert frame["CODE"].tolist() == [7, 10, 100]
    assert frame["PLAN"].isna().tolist() == [True, False, True]  # 원본의 빈 값은 세지 않습니다


def test_convert_pairs_the_rows_by_position(tmp_path, capsys, monkeypatch) -> None:
    """행의 값이 머리글보다 하나 많으면 pandas 는 첫 값을 인덱스로 읽습니다. 수로 읽은 인덱스와 글자로 읽은 인덱스는 다릅니다."""
    monkeypatch.setattr(data_cmd, "_WRITTEN_ROWS", 2)  # 나누어 읽은 조각마다 세어 더합니다
    source = tmp_path / "wide.csv"
    source.write_text("CODE,PLAN\n1,007,NA\n2,008,x\n3,009,NULL\n", encoding="utf-8")

    status, _out, err = _data(capsys, "convert", str(source), "--out", str(tmp_path / "t"))

    assert status == 0
    assert "column 'PLAN': 2 values were read as empty (for example 'NA')" in err
    assert "column 'CODE': 3 values with leading zeros were read as numbers (for example '007' as 7)" in err


def test_convert_finds_the_same_values_in_xlsx(tmp_path, capsys) -> None:
    source = tmp_path / "plans.xlsx"
    pd.DataFrame({"CODE": ["007", "010"], "PLAN": ["NA", "eq"], "RATE": [0.5, None]}).to_excel(source, index=False)

    status, _out, err = _data(capsys, "convert", str(source), "--out", str(tmp_path / "t"))

    assert status == 0
    assert "[warning] plans.xlsx column 'PLAN': 1 value was read as empty (for example 'NA')" in err
    assert "[warning] plans.xlsx column 'CODE': 2 values with leading zeros were read as numbers" in err
    assert "column 'RATE'" not in err


def test_convert_does_not_overwrite_without_force(tmp_path, capsys) -> None:
    source = _rates_csv(tmp_path)
    tables = tmp_path / "tables"
    tables.mkdir()
    (tables / "rates.parquet").write_bytes(b"old")

    status, _out, err = _data(capsys, "convert", str(source), "--out", str(tables), "--keys", "PROD")
    assert status == 1
    assert "[failed] 1 file already exists; use --force to overwrite" in err
    assert (tables / "rates.parquet").read_bytes() == b"old"

    status, out, _err = _data(capsys, "convert", str(source), "--out", str(tables), "--keys", "PROD", "--force")
    assert status == 0 and "[done] 1 file" in out
    assert _index_columns(tables / "rates.parquet") == ["PROD"]


def test_convert_finds_keys_case_insensitively_and_names_the_columns_when_one_is_missing(tmp_path, capsys) -> None:
    source = _rates_csv(tmp_path)

    status, _out, _err = _data(capsys, "convert", str(source), "--out", str(tmp_path / "t"), "--keys", "prod,sex")
    assert status == 0 and _index_columns(tmp_path / "t" / "rates.parquet") == ["PROD", "SEX"]

    status, _out, err = _data(capsys, "convert", str(source), "--out", str(tmp_path / "u"), "--keys", "PROD,NOPE")
    assert status == 1
    assert "[failed] rates.csv: Column 'NOPE' of --keys is missing; columns in this file: PROD, SEX, AGE, RATE" in err
    assert not (tmp_path / "u").exists()  # 아무것도 쓰지 않았습니다


def test_convert_reads_the_named_xlsx_sheet_and_lists_the_sheets_when_it_is_missing(tmp_path, capsys) -> None:
    book = tmp_path / "lapse.xlsx"
    with pd.ExcelWriter(book) as writer:
        pd.DataFrame({"K": ["x"], "V": [1.0]}).to_excel(writer, sheet_name="first", index=False)
        pd.DataFrame({"YEAR": [1, 2], "LAPSE": [0.1, 0.2]}).to_excel(writer, sheet_name="rates", index=False)

    status, out, _err = _data(
        capsys, "convert", str(book), "--out", str(tmp_path / "t"), "--keys", "YEAR", "--sheet", "rates"
    )
    assert status == 0 and "[done] 1 file" in out
    frame = pd.read_parquet(tmp_path / "t" / "lapse.parquet")
    assert frame.index.name == "YEAR" and frame["LAPSE"].tolist() == [0.1, 0.2]

    status, _out, _err = _data(capsys, "convert", str(book), "--out", str(tmp_path / "u"))
    assert status == 0 and list(pd.read_parquet(tmp_path / "u" / "lapse.parquet").columns) == ["K", "V"]  # 첫 시트

    status, _out, err = _data(capsys, "convert", str(book), "--out", str(tmp_path / "v"), "--sheet", "nope")
    assert status == 1
    assert "[failed] lapse.xlsx:" in err and "sheets in this file: first, rates" in err


def test_convert_warns_about_duplicate_keys(tmp_path, capsys) -> None:
    source = tmp_path / "dup.csv"
    source.write_text("K,V\nA,1\nA,2\nB,3\n", encoding="utf-8")

    status, _out, err = _data(capsys, "convert", str(source), "--out", str(tmp_path / "t"), "--keys", "K")

    assert status == 0
    assert "[warning] dup.csv: 1 row shares a key; table_lookup reads the first row" in err


def test_convert_takes_the_encoding_for_csv(tmp_path, capsys) -> None:
    source = tmp_path / "kr.csv"
    source.write_text("KEY,이름\nA,보험\n", encoding="cp949")

    status, _out, err = _data(capsys, "convert", str(source), "--out", str(tmp_path / "t"), "--keys", "KEY")
    assert status == 1 and "[failed] kr.csv: Cannot read as utf-8-sig" in err and "cp949" in err

    status, _out, _err = _data(
        capsys, "convert", str(source), "--out", str(tmp_path / "t"), "--keys", "KEY", "--encoding", "cp949"
    )
    assert status == 0
    assert pd.read_parquet(tmp_path / "t" / "kr.parquet")["이름"].tolist() == ["보험"]


@pytest.mark.parametrize(
    ("names", "message"),
    [
        (["a.parquet"], "Accepted extensions are"),
        (["x/rates.csv", "y/rates.csv"], "the same table name 'rates'"),
        (["x/rates.csv", "y/RATES.csv"], "the same table name 'RATES'"),
        (["gone.csv"], "File not found"),
    ],
)
def test_convert_stops_on_unsupported_duplicate_or_missing_inputs(tmp_path, capsys, names, message) -> None:
    paths = []
    for name in names:
        path = tmp_path / name
        if name != "gone.csv":
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("K,V\nA,1\n", encoding="utf-8")
        paths.append(str(path))

    status, _out, err = _data(capsys, "convert", ",".join(paths), "--out", str(tmp_path / "t"))

    assert status == 1 and message in err


def test_match_keys_and_numeric_strings() -> None:
    assert match_keys(["PROD", "Sex", "AGE"], ["prod", "SEX"]) == ["PROD", "Sex"]
    with pytest.raises(ValueError, match="more than one"):
        match_keys(["prod", "PROD"], ["Prod"])
    with pytest.raises(ValueError, match="twice"):
        match_keys(["PROD"], ["PROD", "prod"])
    frame = pd.DataFrame({"A": ["1,000", " 2 ", "x", "3"], "B": [1.0, 2.0, 3.0, 4.0], "C": ["a", "b", "c", "d"]})
    assert numeric_strings(frame) == {"A": (2, "1,000")}  # "3" 은 이미 수로 읽힐 표기, "x" 는 문자


def test_values_read_differently_are_counted_by_column() -> None:
    written = pd.DataFrame({"A": ["007", "-01", "0", "0.5", " 010 "], "B": ["NA", "", " ", "x", "nan"]})
    frame = pd.DataFrame({"A": [7.0, -1.0, 0.0, 0.5, 10.0], "B": [None, None, None, "x", None]})
    assert zero_led_numbers(frame, written) == {"A": (3, "007")}  # `0` 과 `0.5` 는 잃은 0 이 없습니다
    assert emptied_words(frame, written) == {"B": (2, "NA")}  # 빈 문자와 공백은 원본에서도 빈 값입니다


# =============================================================================
# show
# =============================================================================
def test_show_prints_the_keys_columns_dtypes_rows_and_duplicates(tmp_path, capsys) -> None:
    table = tmp_path / "rates.parquet"
    pd.DataFrame({"PROD": ["A", "A", "B"], "AGE": [30, 30, 40], "RATE": [0.1, 0.2, 0.3]}).set_index(
        ["PROD", "AGE"]
    ).to_parquet(table)

    status, out, err = _data(capsys, "show", str(table))

    assert status == 0
    lines = [line.rstrip() for line in out.splitlines()]
    assert lines[0] == str(table)
    assert lines[1] == "  3 rows, 2 keys, 1 value column, 1 duplicate key"
    assert lines[2].split() == ["key", "PROD", "string"] or lines[2].split() == ["key", "PROD", "large_string"]
    assert lines[3].split() == ["key", "AGE", "int64"]
    assert lines[4].split() == ["value", "RATE", "double"]
    assert "[warning] rates.parquet: 1 row shares a key" in err


def test_show_says_when_a_parquet_has_no_keys_and_walks_a_folder(tmp_path, capsys) -> None:
    folder = tmp_path / "policies"
    folder.mkdir()
    pd.DataFrame({"KEY": ["A"], "PREMIUM": [1.0]}).to_parquet(folder / "a.parquet")
    pd.DataFrame({"KEY": ["B"], "PREMIUM": [2.0]}).to_parquet(folder / "b.parquet")

    status, out, _err = _data(capsys, "-q", "show", str(folder))  # 답이라 -q 로도 나옵니다

    assert status == 0
    assert out.count("no keys; this table cannot be looked up by key (policy files have this form)") == 2
    assert str(folder / "a.parquet") in out and str(folder / "b.parquet") in out


def test_show_json_is_one_document_per_call(tmp_path, capsys) -> None:
    table = tmp_path / "rates.parquet"
    pd.DataFrame({"PROD": ["A", "B"], "RATE": [0.1, 0.3]}).set_index("PROD").to_parquet(table)

    status, out, _err = _data(capsys, "show", str(table), "--json")

    assert status == 0
    document = json.loads(out)
    assert document["format_version"] == JSON_FORMAT_VERSION
    (item,) = document["files"]
    assert item["path"] == str(table) and item["rows"] == 2 and item["duplicate_keys"] == 0
    assert [key["name"] for key in item["keys"]] == ["PROD"]
    assert item["columns"] == [{"name": "RATE", "dtype": "double"}]


def test_show_stops_when_the_path_is_missing_or_not_parquet(tmp_path, capsys) -> None:
    status, _out, err = _data(capsys, "show", str(tmp_path / "nope.parquet"))
    assert status == 1 and "[failed] Not found:" in err

    (tmp_path / "text.parquet").write_text("not parquet", encoding="utf-8")
    status, _out, err = _data(capsys, "show", str(tmp_path / "text.parquet"))
    assert status == 1 and "cannot read as parquet" in err

    (tmp_path / "empty").mkdir()
    status, _out, err = _data(capsys, "show", str(tmp_path / "empty"))
    assert status == 1 and "[failed] The folder has no parquet files" in err
