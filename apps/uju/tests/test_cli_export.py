"""샤드 기록에 있는 산출물을 CSV 나 Excel 로 내보내는 `uju export` 입니다(`uju.cli.export_cmd`).

산출물과 샤드 기록만 읽으므로 모델 없이 작은 산출물 폴더를 만듭니다.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from uju.cli.export_cmd import SHEET_NAME_LIMIT, sheet_names
from uju.cli.main import main
from uju.run.manifest import FailedPolicy, Manifest
from uju.run.slices import plan_shares

STEM = "P"
ROWS = 3
SCENARIOS = 2
MONTHS = 2
RUN_ID = 7


def _policy() -> pd.DataFrame:
    return pd.DataFrame({"V": [1.5, np.nan, 3.5]}, index=pd.Index(np.arange(ROWS), name="policy_id"))


def _scenario() -> pd.DataFrame:
    """집계 그룹이 있는 산출물입니다. 인덱스가 (PLAN_CODE, scenario_id) 입니다."""
    index = pd.MultiIndex.from_tuples([("A", 0), ("A", 1), ("B", 0), ("B", 1)], names=["PLAN_CODE", "scenario_id"])
    return pd.DataFrame({"V": [1.0, 2.0, 3.0, 4.0]}, index=index)


def _month() -> pd.DataFrame:
    return pd.DataFrame({"V": [100.0, 200.0]}, index=pd.Index(np.arange(MONTHS), name="month"))


def _write(out_dir: Path, failed: tuple = ()) -> Path:
    """산출물 셋과 샤드 기록이 있는 폴더입니다. 기록에 없는 parquet(`run_id` 999, 계약 파일 OLD)도 있습니다."""
    target = out_dir / str(RUN_ID)
    target.mkdir(parents=True, exist_ok=True)
    for part, frame in (("by_policy", _policy()), ("by_scenario", _scenario()), ("by_month", _month())):
        frame.to_parquet(target / f"{STEM}.{part}.parquet")
    _month().to_parquet(target / "OLD.by_month.parquet")
    stale = out_dir / "999"
    stale.mkdir()
    _month().to_parquet(stale / f"{STEM}.by_month.parquet")
    Manifest(
        num_scenarios=SCENARIOS,
        projection_months=MONTHS,
        run_ids=(RUN_ID,),
        policies=(0, ROWS),
        scenarios=(0, SCENARIOS),
        files=plan_shares([(STEM, ROWS)], (0, ROWS)),
        build_digest="abc",
        failed=failed,
    ).write(out_dir)
    return out_dir


def _export(out_dir: Path, capsys, *argv: str) -> tuple[int, str, str]:
    status = main(["export", str(out_dir), *argv])
    captured = capsys.readouterr()
    return status, captured.out, captured.err


def test_xlsx_is_one_workbook_with_a_sheet_per_output_and_the_index_as_columns(tmp_path, capsys) -> None:
    out_dir = _write(tmp_path / "out")
    book = tmp_path / "result.xlsx"

    status, out, _err = _export(out_dir, capsys, "--out", str(book))

    assert status == 0
    assert f"[done] 1 file: {book}" in out
    sheets = pd.read_excel(book, sheet_name=None)
    # 기록에 없는 계약 파일 OLD 와 `run_id` 999 는 내보내지 않습니다.
    assert list(sheets) == [f"{RUN_ID}.{STEM}.by_policy", f"{RUN_ID}.{STEM}.by_scenario", f"{RUN_ID}.{STEM}.by_month"]
    policy = sheets[f"{RUN_ID}.{STEM}.by_policy"]
    assert list(policy.columns) == ["policy_id", "V"] and policy["policy_id"].tolist() == [0, 1, 2]
    assert np.isnan(policy["V"][1])  # 실패한 계약의 행은 비어 있습니다
    scenario = sheets[f"{RUN_ID}.{STEM}.by_scenario"]
    assert list(scenario.columns) == ["PLAN_CODE", "scenario_id", "V"]
    assert scenario["PLAN_CODE"].tolist() == ["A", "A", "B", "B"] and scenario["V"].tolist() == [1.0, 2.0, 3.0, 4.0]
    assert list(sheets[f"{RUN_ID}.{STEM}.by_month"].columns) == ["month", "V"]


def test_csv_is_one_file_per_output_named_after_the_out_stem(tmp_path, capsys) -> None:
    out_dir = _write(tmp_path / "out")
    folder = tmp_path / "csv"

    status, out, _err = _export(out_dir, capsys, "--out", str(folder / "result.csv"))

    assert status == 0
    assert f"[done] 3 files: {folder}" in out
    names = sorted(path.name for path in folder.iterdir())
    assert names == sorted(f"result.{RUN_ID}.{STEM}.{part}.csv" for part in ("by_policy", "by_scenario", "by_month"))
    scenario = pd.read_csv(folder / f"result.{RUN_ID}.{STEM}.by_scenario.csv")
    assert list(scenario.columns) == ["PLAN_CODE", "scenario_id", "V"] and len(scenario) == 4
    # BOM 이 있어야 Excel 이 한글을 UTF-8 로 읽습니다.
    assert (folder / f"result.{RUN_ID}.{STEM}.by_month.csv").read_bytes().startswith(b"\xef\xbb\xbf")


def test_existing_files_are_not_overwritten_without_force(tmp_path, capsys) -> None:
    out_dir = _write(tmp_path / "out")
    book = tmp_path / "result.xlsx"
    book.write_bytes(b"old")

    status, _out, err = _export(out_dir, capsys, "--out", str(book))
    assert status == 1
    assert "[failed] 1 file already exists; use --force to overwrite" in err
    assert book.read_bytes() == b"old"

    status, out, _err = _export(out_dir, capsys, "--out", str(book), "--force")
    assert status == 0 and "[done] 1 file" in out
    assert len(pd.read_excel(book, sheet_name=None)) == 3


def test_failed_policies_are_announced(tmp_path, capsys) -> None:
    out_dir = _write(tmp_path / "out", failed=(FailedPolicy(1, STEM, "RuntimeError: x"),))

    status, out, _err = _export(out_dir, capsys, "--out", str(tmp_path / "r.csv"))

    assert status == 0
    assert "[info] 1 failed policies; their rows in by_policy are empty (NaN)" in out


@pytest.mark.parametrize("name", ["result.parquet", "result", "result.xls"])
def test_only_csv_and_xlsx_are_accepted(tmp_path, capsys, name) -> None:
    out_dir = _write(tmp_path / "out")

    status, _out, err = _export(out_dir, capsys, "--out", str(tmp_path / name))

    assert status == 1
    assert "[failed] The extension of --out must be .xlsx or .csv" in err
    assert not (tmp_path / name).exists()


def test_a_folder_without_a_manifest_stops(tmp_path, capsys) -> None:
    (tmp_path / "out").mkdir()

    status, _out, err = _export(tmp_path / "out", capsys, "--out", str(tmp_path / "r.xlsx"))

    assert status == 1
    assert "[failed] Cannot read the shard record, so nothing is exported: Shard record not found" in err


def test_an_output_the_manifest_names_but_the_folder_lacks_stops(tmp_path, capsys) -> None:
    out_dir = _write(tmp_path / "out")
    (out_dir / str(RUN_ID) / f"{STEM}.by_month.parquet").unlink()

    status, _out, err = _export(out_dir, capsys, "--out", str(tmp_path / "r.xlsx"))

    assert status == 1
    assert "[failed] 1 outputs listed in the shard record are missing" in err and "by_month.parquet" in err
    assert not (tmp_path / "r.xlsx").exists()


def test_sheet_names_follow_the_excel_rules_and_stay_unique() -> None:
    long = "7." + "X" * 40 + ".by_policy"
    twin = "7." + "X" * 40 + ".by_month"
    names = sheet_names(["7.P.by_policy", "1/2:a?.by_month", long, twin])

    assert names["7.P.by_policy"] == "7.P.by_policy"
    assert names["1/2:a?.by_month"] == "1_2_a_.by_month"
    assert names[long] == long[:SHEET_NAME_LIMIT]
    assert names[twin] != names[long] and len(names[twin]) == SHEET_NAME_LIMIT and names[twin].endswith("~2")
