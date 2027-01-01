"""같은 산출물 폴더에 다시 실행했을 때 남는 이전 실행의 파일을 확인합니다.

계약 파일의 이름이나 `run_ids` 를 바꿔 다시 실행하면 이전 parquet 이 남습니다. 그 파일들은 지우지 않고 수를 알립니다.
`uju compare` 와 `uju merge` 는 기록(`shard.json`)에 있는 산출물만 읽습니다.
"""

from __future__ import annotations

from argparse import Namespace
from pathlib import Path

import numpy as np
import pandas as pd

from uju.cli import merge_cmd
from uju.cli.main import main as cli_main
from uju.run.manifest import Manifest, read_manifest
from uju.run.outputs import stale_outputs
from uju.run.slices import plan_shares

ROWS = 4
SCENARIOS = 2
MONTHS = 3
RUN_ID = 7


def _frames(folder: Path, run_id: int, stem: str) -> None:
    target = folder / str(run_id)
    target.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"V": np.arange(ROWS, dtype=np.float64)}).to_parquet(target / f"{stem}.by_policy.parquet")
    pd.DataFrame({"V": np.full(SCENARIOS, 1.0)}).to_parquet(target / f"{stem}.by_scenario.parquet")
    pd.DataFrame({"V": np.full(MONTHS, 1.0)}).to_parquet(target / f"{stem}.by_month.parquet")


def _write(folder: Path, stems: tuple[str, ...] = ("P",), run_ids: tuple[int, ...] = (RUN_ID,)) -> Manifest:
    """기록에 있는 산출물만 있는 폴더를 만듭니다."""
    files = [(stem, ROWS) for stem in stems]
    for run_id in run_ids:
        for stem in stems:
            _frames(folder, run_id, stem)
    Manifest(
        num_scenarios=SCENARIOS,
        projection_months=MONTHS,
        run_ids=run_ids,
        policies=(0, ROWS * len(stems)),
        scenarios=(0, SCENARIOS),
        files=plan_shares(files, (0, ROWS * len(stems))),
        build_digest="abc",
    ).write(folder)
    return read_manifest(folder)


# =============================================================================
# 이전 실행의 파일 찾기
# =============================================================================
def test_stale_outputs_names_what_the_record_does_not_declare(tmp_path) -> None:
    folder = tmp_path / "out"
    manifest = _write(folder)
    _frames(folder, RUN_ID, "Q")  # 지난 실행의 계약 파일
    _frames(folder, RUN_ID + 1, "P")  # 지난 실행의 run_id

    stale = stale_outputs(folder, manifest)

    assert [path.relative_to(folder).as_posix() for path in stale] == [
        f"{RUN_ID}/Q.by_month.parquet",
        f"{RUN_ID}/Q.by_policy.parquet",
        f"{RUN_ID}/Q.by_scenario.parquet",
        f"{RUN_ID + 1}/P.by_month.parquet",
        f"{RUN_ID + 1}/P.by_policy.parquet",
        f"{RUN_ID + 1}/P.by_scenario.parquet",
    ]


def test_a_folder_that_matches_its_record_has_no_leftovers(tmp_path) -> None:
    folder = tmp_path / "out"
    manifest = _write(folder, stems=("P", "Q"), run_ids=(RUN_ID, RUN_ID + 1))
    assert stale_outputs(folder, manifest) == []
    # 샤드 폴더(`parts/`)와 재시도 폴더의 산출물은 세지 않습니다.
    _frames(folder / "parts" / "0", RUN_ID, "P")
    assert stale_outputs(folder, manifest) == []


# =============================================================================
# 병합
# =============================================================================
def test_merge_counts_the_leftovers_and_leaves_them_alone(tmp_path, capsys) -> None:
    _write(tmp_path / "a")
    _write(tmp_path / "b")
    # 이전 실행이 남긴 파일입니다. 이번 병합의 기록에 없습니다.
    stale = tmp_path / "all" / str(RUN_ID) / "Q.by_policy.parquet"
    _frames(tmp_path / "all", RUN_ID, "Q")

    code = merge_cmd.run(
        Namespace(inputs=[str(tmp_path / "a")], out=str(tmp_path / "all"), policies=None, scenarios=None, json=False)
    )

    assert code == 0
    err = capsys.readouterr().err
    assert "[warning]" in err and "3 outputs not in this record" in err and "Q.by_policy.parquet" in err
    assert stale.is_file()  # 지우지 않았습니다


def test_merge_says_nothing_when_the_folder_matches_its_record(tmp_path, capsys) -> None:
    _write(tmp_path / "a")
    code = merge_cmd.run(
        Namespace(inputs=[str(tmp_path / "a")], out=str(tmp_path / "all"), policies=None, scenarios=None, json=False)
    )
    assert code == 0 and "outputs not in this record" not in capsys.readouterr().err


# =============================================================================
# 비교
# =============================================================================
def test_compare_reads_only_what_both_records_declare(tmp_path, capsys) -> None:
    """폴더 A 에는 기록에 없는 이전 실행의 R 이 있습니다. B 의 R 과 비교하지 않습니다."""
    _write(tmp_path / "a", stems=("P", "Q"))
    _frames(tmp_path / "a", RUN_ID, "R")  # 기록에 없는 산출물입니다
    _write(tmp_path / "b", stems=("P", "R"))

    status = cli_main(["compare", str(tmp_path / "a"), str(tmp_path / "b")])
    captured = capsys.readouterr()

    assert status == 0
    assert "[ok] 7/P.by_policy" in captured.out
    assert "7/R" not in captured.out
    assert "[info] Outputs in only one record are not compared" in captured.out
    assert "Only in A: policy file Q; only in B: policy file R" in captured.out


def test_compare_still_fails_when_a_declared_output_is_missing(tmp_path, capsys) -> None:
    """두 기록에 모두 있는 산출물의 파일이 없으면 실패합니다."""
    _write(tmp_path / "a")
    _write(tmp_path / "b")
    (tmp_path / "b" / str(RUN_ID) / "P.by_month.parquet").unlink()

    status = cli_main(["compare", str(tmp_path / "a"), str(tmp_path / "b")])

    assert status == 1 and "7/P.by_month file not found" in capsys.readouterr().err


def test_compare_fails_when_the_records_share_nothing(tmp_path, capsys) -> None:
    """두 기록에 공통으로 있는 산출물이 없으면 비교할 것이 없으므로 실패합니다."""
    _write(tmp_path / "a", stems=("P",))
    _write(tmp_path / "b", stems=("Q",))

    status = cli_main(["compare", str(tmp_path / "a"), str(tmp_path / "b")])

    assert status == 1 and "There are no outputs to compare" in capsys.readouterr().err
