"""`ujuboard export` 는 설정이나 보기 파일의 입력과 원본 표로 계산해 CSV 를 씁니다. 실패하면 종료 코드 1 로 끝납니다."""

from __future__ import annotations

import csv
from pathlib import Path

import pytest
from boards import PRODUCT_MODEL, Board, WorkFolder

from ujuboard import settings as board_settings
from ujuboard.cli.main import main


@pytest.fixture
def out(tmp_path: Path) -> Path:
    return tmp_path / "values.csv"


def _export(out: Path, *arguments: str) -> int:
    return main(["export", "--out", str(out), *arguments])


def _variables(out: Path) -> set[str]:
    return {row["variable"] for row in csv.DictReader(out.open(encoding="utf-8"))}


def test_everything_is_exported_without_a_choice(work: WorkFolder, out, capsys) -> None:
    assert _export(out) == 0
    assert _variables(out) == {"rate", "a", "b"}
    captured = capsys.readouterr()
    assert "[done] Saved 5 rows to" in captured.out + captured.err


@pytest.mark.parametrize("place", ["option", "uju.toml", "view file"])
def test_the_chosen_variables_are_exported(work: WorkFolder, out, place) -> None:
    arguments = []
    if place == "option":
        arguments = ["--vars", "a"]
    elif place == "uju.toml":
        work.write_config('[run]\nprojection_months = 2\n\n[[run.vars]]\nname = "a"\n')
    else:
        arguments = [str(work.write_view(inputs={"projection_months": 2, "compute_vars": ["a"]}))]

    assert _export(out, *arguments) == 0
    assert _variables(out) == {"a"}


def test_the_option_is_not_remembered_on_the_run_tab(work: WorkFolder, out) -> None:
    assert _export(out, "--vars", "a") == 0
    assert not work.memory.exists()


def _rate(out: Path) -> float:
    """표의 둘째 행을 읽는 변수의 값입니다."""
    (row,) = [row for row in csv.DictReader(out.open(encoding="utf-8")) if row["variable"] == "rate"]
    return float(row["value"])


def test_what_the_board_keeps_on_this_pc_is_left_out_and_named(work: WorkFolder, board: Board, out, capsys) -> None:
    """보드에서 고쳐 저장한 표와 실행 탭에서 기억한 값은 이 PC 에만 있습니다. 원본 표와 `uju.toml` 로 계산하고 알립니다."""
    board.table().edit((1, 0, "5.5"))
    board.table().post("save")
    board.compute(valuation_year=2030)
    assert board.value("rate")["value"] == 5.5 and work.memory.exists()
    capsys.readouterr()

    assert _export(out) == 0
    printed = capsys.readouterr().out
    assert _rate(out) == 2.0
    assert (
        "[info] The export computes with the original tables, not with the 1 table edited on the board: tbl." in printed
    )
    assert "not the Run tab values the board remembers: valuation_year." in printed

    view = work.write_view(inputs={"projection_months": 2, "table_dirs": [str(work.tables)]})
    assert _export(out, str(view)) == 0
    printed = capsys.readouterr().out
    assert _rate(out) == 2.0
    assert "edited on the board: tbl." in printed and "the board remembers" not in printed


def test_the_output_folder_of_a_run_is_not_the_business_of_the_board(work: WorkFolder, out) -> None:
    """`[run] out_dir` 의 자리에 파일이 있으면 `uju run` 은 멈추지만, 보드는 그 폴더에 쓰지 않으므로 그대로 계산합니다."""
    (work.root / "taken").write_text("", encoding="utf-8")
    work.write_config('[run]\nprojection_months = 2\ntable_dirs = ["tables"]\nout_dir = "taken"\n')
    assert _export(out) == 0


def test_nothing_is_noted_without_edits_or_remembered_values(work: WorkFolder, out, capsys) -> None:
    assert _export(out) == 0
    assert "[info]" not in capsys.readouterr().out


def _failure(out: Path, capsys, *arguments: str) -> str:
    """실패한 명령의 메시지입니다. CSV 를 쓰지 않습니다."""
    capsys.readouterr()
    assert _export(out, *arguments) == 1
    error = capsys.readouterr().err
    assert "Traceback" not in error and not out.exists()
    return error[error.index("[failed]") :]


def test_names_the_model_does_not_have_are_refused(work: WorkFolder, out, capsys) -> None:
    view = work.write_view(inputs={"projection_months": 2, "compute_vars": ["a", "gone"]})
    message = "has variable names the model does not know: gone"
    assert _failure(out, capsys, "--vars", "a,gone").strip() == f"[failed] --vars {message}"
    assert _failure(out, capsys, str(view)).strip() == f"[failed] compute_vars in the view file {message}"

    work.write_config('[[run.vars]]\nname = "gone"\n')
    assert f"[[run.vars]] in uju.toml {message}" in _failure(out, capsys)


def test_an_empty_choice_asks_for_variables(work: WorkFolder, out, capsys) -> None:
    view = work.write_view(inputs={"projection_months": 2, "compute_vars": []})
    failure = _failure(out, capsys, str(view))
    assert failure.startswith("[failed] There are no variables to compute") and "`--vars NAME[,NAME]`" in failure


def test_a_wrong_policy_number_is_refused(work: WorkFolder, out, capsys) -> None:
    view = work.write_view(inputs={"projection_months": 2, "policy_id": -1})
    assert "[failed] policy_id is out of range: -1." in _failure(out, capsys, str(view))


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ("[run.axis]\nNUM_FUNDS = 1\n", "The config file has entries that are not defined"),
        ("[run.axes]\nNUM_FUNDS = 1\n", "Choose [build] products (candidates: TL, UL)."),
    ],
)
def test_a_wrong_config_stops_before_the_model_is_copied(work: WorkFolder, out, capsys, config, message) -> None:
    """큰 모델의 사본을 만드는 데 수십 초가 걸립니다."""
    work.write_model(PRODUCT_MODEL)
    work.write_config(config)
    assert _failure(out, capsys).startswith(f"[failed] {message}")
    assert not list(board_settings.cache_root().glob("*"))


def test_a_missing_path_is_named(work: WorkFolder, out, capsys) -> None:
    work.write_config('[run]\ntable_dirs = ["gone"]\n')
    assert f"A folder of [run] table_dirs does not exist: {work.root / 'gone'}" in _failure(out, capsys)


def test_the_traceback_is_printed_with_v(work: WorkFolder, out, capsys) -> None:
    work.write_config('[run]\ntable_dirs = ["gone"]\n')
    assert main(["-v", "export", "--out", str(out)]) == 1
    error = capsys.readouterr().err
    assert "Traceback (most recent call last)" in error and "[failed]" in error
