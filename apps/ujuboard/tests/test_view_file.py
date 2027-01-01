"""보기 파일(`*.ujuview`)로 계산 한 건의 설정을 다른 사람에게 줍니다. 받은 사람은 다시 계산합니다."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest
from boards import PRODUCT_MODEL, Board, WorkFolder

from uju import config as uju_config
from ujuboard.cli.target import open_target
from ujuboard.errors import BoardError
from ujuboard.runtime import viewfile
from ujuboard.runtime.viewfile import ViewFile
from ujuboard.server.app import create_app

VIEW = ViewFile(
    model=Path("/srv/models/1.4.1"),
    package="mymodel",
    digest="0123456789abcdef",
    version="1.4.1",
    inputs={
        "valuation_year": 2026,
        "policy_id": 12345,
        "table_dirs": ["\\\\nas\\tables\\202609", "/data/tables"],
        "axes": {"NUM_FUNDS": 1},
        "params": {"LABEL": "가입", "YEAR END": 3, "RATE": 0.5, "FLAG": True},
    },
    product="ul",
    variable="pv",
)


# =============================================================================
# 파일
# =============================================================================
def test_what_is_written_is_read_back() -> None:
    text = viewfile.render(VIEW)
    assert viewfile.parse(text) == VIEW
    assert viewfile.render(viewfile.parse(text)) == text


def test_empty_values_are_not_written() -> None:
    text = viewfile.render(ViewFile(Path("/m"), "p", "d", None, {"scenario_id": None}))
    assert "scenario_id" not in text and "version" not in text and "[view]" not in text


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("format = [", "Could not read"),
        ("format = 2\n", "has a different format"),
        ('format = 1\n[model]\nfolder = "x"\n', "folder, package and digest"),
        ('format = 1\nrun = 3\n[model]\nfolder = "x"\npackage = "p"\ndigest = "d"\n', "must be tables"),
    ],
)
def test_a_broken_file_says_what_is_wrong(text, message) -> None:
    with pytest.raises(BoardError, match=message):
        viewfile.parse(text)


def test_a_missing_file_is_a_board_error(tmp_path) -> None:
    with pytest.raises(BoardError, match="Could not open the view file"):
        viewfile.read(tmp_path / "x.ujuview")


def test_paths_are_absolute_and_missing_ones_are_named(tmp_path) -> None:
    """받은 사람의 작업 폴더에서도 같은 파일을 가리킵니다."""
    (tmp_path / "tables").mkdir()

    inputs = viewfile.absolute_inputs({"table_dirs": ["tables", "gone"], "policy_filepath": "p.parquet", "x": None})

    assert inputs == {
        "table_dirs": [str(tmp_path / "tables"), str(tmp_path / "gone")],
        "policy_filepath": str(tmp_path / "p.parquet"),
    }
    assert viewfile.missing_paths(inputs) == [
        f"policy_filepath: {tmp_path / 'p.parquet'}",
        f"table_dirs: {tmp_path / 'gone'}",
    ]


def test_the_file_name_says_which_case_it_is() -> None:
    named = dataclasses.replace(VIEW, inputs={"policy_id": 123, "scenario_id": 0}, variable="TOTAL LIABILITY")
    assert viewfile.filename(named) == "mymodel-p123-s0-TOTAL_LIABILITY.ujuview"
    assert viewfile.filename(dataclasses.replace(VIEW, inputs={}, variable=None)) == "mymodel.ujuview"
    assert viewfile.is_view_file("a/B.UJUVIEW") and not viewfile.is_view_file("a/uju.toml")


# =============================================================================
# 저장
# =============================================================================
def test_the_saved_file_has_the_model_and_the_run_tab(work: WorkFolder, board: Board) -> None:
    work.write_config('[run]\ntable_dirs = ["tables"]\n\n[run.params]\nLABEL = "NB"\n')
    board = work.open()
    board.compute(projection_months=2, compute_vars=["b"])

    saved = board.get("/api/view-file", params={"variable": "b"}).json()

    view = viewfile.parse(saved["content"])
    assert (view.model, view.version, view.variable) == (work.model_dir, "1.0", "b")
    assert view.inputs["table_dirs"] == [str(work.tables)]
    assert view.inputs["compute_vars"] == ["b"] and view.inputs["params"] == {"LABEL": "NB"}
    assert saved["filename"] == "boardmodel-p0-s0-b.ujuview" and saved["note"] is None


# =============================================================================
# 열려 있는 보드에서 열기
# =============================================================================
def _open(board: Board, view: ViewFile):
    return board.post("/api/view-file", json={"content": viewfile.render(view)})


def _inputs(work: WorkFolder, **inputs) -> dict:
    return {"projection_months": 2, "table_dirs": [str(work.tables)], **inputs}


def test_opening_computes_with_the_values_of_the_file(work: WorkFolder, board: Board) -> None:
    """파일에 없는 모델 입력은 모델의 기본값입니다. 지금 값으로 계산하지 않습니다."""
    board.compute(valuation_year=2030, compute_vars=["a"])

    opened = _open(board, work.view(inputs=_inputs(work, scenario_id=1), variable="b")).json()

    assert opened["variable"] == "b"
    assert opened["status"]["title"] == "Computed with the settings in the view file."
    assert (opened["computed"]["scenario_id"], opened["computed"]["valuation_year"]) == (1, None)
    assert opened["computed"]["compute_vars"] == ["a"]


def test_opening_shows_the_product_of_the_file(work: WorkFolder) -> None:
    work.write_model(PRODUCT_MODEL)
    work.write_config('[build]\nproducts = ["TL", "UL"]\n')
    board = work.open()
    opened = _open(board, work.view(inputs={"projection_months": 2}, product="ul")).json()
    assert opened["product"] == "ul"
    assert board.value("bonus")["series"][0]["values"] == [300.0, 300.0]


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"digest": "ffffffffffffffff"}, "was saved from another model"),
        ({"package": "othermodel"}, "was saved from another model"),
        ({"product": "gone"}, "Product gone is not on this board"),
        ({"inputs": {"num_scenarios": 4}}, "num_scenarios in the view file differs from this board"),
    ],
)
def test_a_file_this_board_cannot_open_is_refused(work: WorkFolder, board: Board, changes, message) -> None:
    before = board.compute()

    refused = _open(board, work.view(**changes))

    assert refused.status_code == 409
    detail = refused.json()["detail"]
    assert detail["title"] == "Could not open the view file." and message in detail["detail"]
    assert board.model() == before


def test_a_failed_view_names_the_paths_this_pc_lacks(work: WorkFolder, board: Board) -> None:
    gone = work.root / "gone"
    failed = _open(board, work.view(inputs={"projection_months": 2, "table_dirs": [str(gone)]}))
    assert failed.status_code == 500
    assert f"Path not found on this PC: table_dirs: {gone}" in failed.json()["detail"]["detail"]
    assert failed.json()["detail"]["problem"]["stage"] == "Compute"


def test_a_view_without_variables_asks_for_them(work: WorkFolder, board: Board) -> None:
    board.post("/api/inputs", json={"compute_vars": []})

    opened = _open(board, work.view(inputs=_inputs(work, valuation_year=2027))).json()

    assert opened["status"]["title"] == "Opened the view file. Choose the variables to compute."
    assert opened["inputs"]["valuation_year"] == 2027 and opened["computed"] is None


# =============================================================================
# 보기 파일로 보드 시작하기
# =============================================================================
def test_serving_a_file_computes_at_once(work: WorkFolder) -> None:
    """작업 폴더에 `uju.toml` 이 없어도 파일에 적힌 모델과 값으로 엽니다."""
    path = work.write_view(inputs=_inputs(work, compute_vars=["b"]), variable="b")
    (work.root / "uju.toml").unlink()
    uju_config.reload()

    model, view = open_target(str(path))
    board = Board(create_app(model, view=view))

    shown = board.model()
    assert (shown["initial_variable"], shown["defaults_from"]) == ("b", "view file")
    assert shown["status"]["title"] == "Computed with the settings in the view file."
    assert board.value("b")["series"][0]["values"] == [2.0, 2.0]


def test_the_axes_of_the_file_are_used_from_the_first_run(work: WorkFolder) -> None:
    """작업 폴더 `uju.toml` 의 축이 파일과 달라도, 색인을 만들 때부터 파일의 축으로 모델을 import 합니다."""
    work.write_model(PRODUCT_MODEL)
    work.write_config('[build]\nproducts = ["TL"]\n\n[run.axes]\nNUM_FUNDS = 2\n')
    fields = {"model": work.model_dir, "package": "boardmodel", "digest": "0" * 16, "version": None}
    inputs = {"projection_months": 2, "axes": {"NUM_FUNDS": 1}, "compute_vars": ["width"]}
    path = work.root / "case.ujuview"
    path.write_text(viewfile.render(ViewFile(**fields, inputs=inputs)), encoding="utf-8")

    model, view = open_target(str(path))
    board = Board(create_app(model, view=view))

    assert board.value("width")["value"] == 1.0
    status = board.model()["status"]
    assert status["level"] == "warning" and "differ in content" in status["detail"]

    work.write_model(PRODUCT_MODEL.replace("float(NUM_FUNDS)", "float(NUM_FUNDS) + 10.0"))
    board.compute()
    assert board.value("width")["value"] == 11.0


def test_serving_a_file_with_a_wrong_input_opens_without_values(work: WorkFolder) -> None:
    board = work.open(view=work.view(inputs=_inputs(work, policy_id=-1), variable="b"))
    model = board.model()
    assert model["status"]["level"] == "error" and "policy_id is out of range: -1." in model["status"]["detail"]
    assert model["computed"] is None and board.get("/api/variables/b/value").status_code == 409


def test_a_file_that_is_not_a_view_file_is_refused(tmp_path) -> None:
    with pytest.raises(BoardError, match="Not a view file"):
        open_target(str(tmp_path / "uju.toml"))
