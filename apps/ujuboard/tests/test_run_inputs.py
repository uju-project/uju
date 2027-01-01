"""보드를 열 때의 실행 입력을 `uju.toml` 에서 읽고, `uju run` 과 같은 검사로 거절합니다."""

from __future__ import annotations

from pathlib import Path

import pytest
from boards import PRODUCT_MODEL, Board, WorkFolder

from uju import axes as uju_axes
from ujuboard.errors import BoardError
from ujuboard.runtime.inputs import config_inputs, view_inputs


# =============================================================================
# 읽기
# =============================================================================
def test_the_board_starts_with_the_first_case_of_uju_toml(work: WorkFolder) -> None:
    """`uju run` 이 계산할 여러 건 가운데 첫 run 과 첫 계약 파일로 시작합니다."""
    second, first = (work.write_policies(name, AGE=[30]) for name in ("b", "a"))
    work.write_config(
        "[run]\nvaluation_year = 2026\nrun_ids = [7, 8]\nnum_scenarios = 2\n"
        'table_dirs = ["tables"]\npolicy_dir = "policies"\n\n[run.params]\nLABEL = "x"\n\n'
        '[[run.vars]]\nname = "b"\ntime = 0\n\n[[run.vars]]\nname = "b"\ntime = 1\n'
    )

    inputs = config_inputs()

    assert inputs.source == "uju.toml" and inputs.record_names == ["b"]
    assert inputs.values == {
        "valuation_year": 2026,
        "run_id": 7,
        "num_scenarios": 2,
        "table_dirs": [str(work.tables)],
        "policy_dir": str(first.parent),
        "policy_filepath": str(first),
        "params": {"LABEL": "x"},
        "compute_vars": ["b"],
    }
    assert second.parent == first.parent


def test_without_uju_toml_the_board_opens_with_empty_inputs(work: WorkFolder) -> None:
    (work.root / "uju.toml").unlink()
    model = work.open().model()
    assert model["defaults_from"] is None and model["inputs"]["valuation_year"] is None


def test_a_view_file_names_the_policy_folder_and_the_variables(work: WorkFolder) -> None:
    """보기 파일에 없는 계약 폴더는 계약 파일의 폴더이고, 없는 「계산할 변수」는 이 PC 의 `uju.toml` 에서 읽습니다."""
    work.write_config('[[run.vars]]\nname = "b"\n')
    inputs = view_inputs(work.view(inputs={"policy_filepath": "/data/p.parquet", "unknown": 1}))
    assert inputs.values == {
        "policy_filepath": "/data/p.parquet",
        "policy_dir": str(Path("/data")),
        "compute_vars": ["b"],
    }


# =============================================================================
# 거절
# =============================================================================
def test_missing_paths_are_named(work: WorkFolder) -> None:
    work.write_config('[run]\ntable_dirs = ["gone"]\npolicy_dir = "nowhere"\n')

    with pytest.raises(ValueError, match="Run input paths in .* do not exist") as caught:
        config_inputs()

    assert f"A folder of [run] table_dirs does not exist: {work.root / 'gone'}" in str(caught.value)
    assert f"The folder of [run] policy_dir does not exist: {work.root / 'nowhere'}" in str(caught.value)


def test_an_undefined_entry_is_refused(work: WorkFolder) -> None:
    """`[run.axes]` 를 잘못 적은 표를 읽지 않고 넘어가면 모델의 기본 축으로 계산한 값을 보이게 됩니다."""
    work.write_config("[run.axis]\nNUM_FUNDS = 1\n")
    with pytest.raises(ValueError, match="entries that are not defined") as caught:
        config_inputs()
    assert "[run.axis] NUM_FUNDS" in str(caught.value)


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ('[[run.vars]]\nname = "bonuss"\n', r"\[\[run.vars\]\] in uju.toml has variable names .*: bonuss"),
        ("[run.axes]\nNUM_FUND = 1\n", r"\[run.axes\] NUM_FUND: the model does not declare this axis"),
    ],
)
def test_names_the_model_does_not_have_stop_the_board(work: WorkFolder, config, message) -> None:
    work.write_model(PRODUCT_MODEL)
    work.write_config(f'[build]\nproducts = ["TL"]\n\n{config}')
    with pytest.raises(BoardError, match=message):
        work.open()


def test_a_variable_of_another_product_is_known(work: WorkFolder) -> None:
    work.write_model(PRODUCT_MODEL)
    work.write_config('[build]\nproducts = ["TL", "UL"]\n\n[[run.vars]]\nname = "only_ul"\n')
    assert work.open().model()["product"] == "tl"


# =============================================================================
# 모델에 적용
# =============================================================================
def test_axes_are_set_before_the_model_is_imported(work: WorkFolder) -> None:
    """모델은 import 할 때 축의 폭으로 배열의 모양을 정합니다."""
    work.write_model(PRODUCT_MODEL)
    work.write_config('[build]\nproducts = ["TL"]\n\n[run]\nprojection_months = 2\n\n[run.axes]\nNUM_FUNDS = 5\n')
    board = work.open()
    board.compute()
    assert uju_axes.current_axes() == {"NUM_FUNDS": 5}
    assert board.value("width")["value"] == 5.0


def test_run_params_stay_after_the_run_tab_changes(work: WorkFolder) -> None:
    """실행 탭에 없는 입력(`[run.params]`)은 실행 탭의 값을 바꿔 인스턴스를 새로 만들어도 남습니다."""
    work.write_config('[run]\nprojection_months = 2\ntable_dirs = ["tables"]\n\n[run.params]\nLABEL = "NB"\n')
    board = work.runtime()
    for year in (2026, 2027):
        board.compute({"valuation_year": year})
        assert board.live.instance.valuation_year == year
        assert board.live.instance.run_params == {"LABEL": "NB"}


# =============================================================================
# 계약 파일 목록
# =============================================================================
def test_policy_files_are_listed_in_run_order(work: WorkFolder, board: Board) -> None:
    second, first = (work.write_policies(name, AGE=[30]) for name in ("b", "a"))
    (first.parent / "notes.txt").touch()

    listed = board.get("/api/policy-files", params={"folder": "policies"}).json()

    assert listed["folder"] == str(first.parent)
    assert listed["files"] == [{"name": path.name, "path": str(path)} for path in (first, second)]


def test_a_missing_policy_folder_is_reported(board: Board) -> None:
    response = board.get("/api/policy-files", params={"folder": "nowhere"})
    assert response.status_code == 404
    assert response.json()["detail"]["title"] == "Policy folder not found."
