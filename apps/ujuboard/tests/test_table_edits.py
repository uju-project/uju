"""보드에서 고친 표는 이 PC 의 사용자 폴더에 저장하고, 「계산」은 원본 대신 저장한 표를 읽습니다."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
from boards import Board, WorkFolder

from ujuboard.runtime import filemanager
from ujuboard.server.api import tables as tables_api

NOTHING = {"edited_tables": [], "unsaved_tables": []}
EDITED = {"edited_tables": ["tbl"], "unsaved_tables": []}
UNSAVED = {"edited_tables": [], "unsaved_tables": ["tbl"]}


def _rate(board: Board) -> float:
    """표의 둘째 행을 읽는 변수의 값입니다. 다시 계산합니다."""
    board.compute()
    return board.value("rate")["value"]


# =============================================================================
# 고치고 저장하기
# =============================================================================
def test_only_saved_edits_are_computed(work: WorkFolder, board: Board) -> None:
    original = (work.tables / "tbl.parquet").read_bytes()

    assert board.table().edit((1, 0, "5.5")).json() == UNSAVED
    assert _rate(board) == 2.0
    assert "Edits in 1 unsaved table not used: tbl" in board.model()["status"]["detail"]
    assert not work.edits.exists()

    assert board.table().post("save").json() == EDITED
    assert _rate(board) == 5.5
    detail = board.model()["status"]["detail"]
    assert "Computed with 1 edited table: tbl" in detail and "unsaved" not in detail

    assert [path.name for path in work.tables.iterdir()] == ["tbl.parquet"]
    assert (work.tables / "tbl.parquet").read_bytes() == original
    assert (work.edits / "tbl.parquet").is_file()


def test_the_run_tab_and_the_view_file_have_only_the_given_folders(work: WorkFolder, board: Board) -> None:
    board.table().edit((0, 0, "9"))
    board.table().post("save")
    assert board.compute()["inputs"]["table_dirs"] == [str(work.tables)]

    view = board.get("/api/view-file").json()

    assert str(work.edits) not in view["content"]
    assert view["note"].startswith("1 edited table not included in the view file: tbl.")


def test_undo_and_redo_go_one_request_at_a_time(board: Board) -> None:
    table = board.table()
    table.edit((0, 0, "5"), (1, 0, "6"))
    table.edit((2, 0, "7"))

    assert table.post("undo").json() == UNSAVED
    assert table.values() == [5.0, 6.0, 3.0]
    assert table.post("undo").json() == NOTHING
    assert table.values() == [1.0, 2.0, 3.0]
    assert table.post("undo").json() == NOTHING

    table.post("redo")
    table.post("redo")
    assert table.values() == [5.0, 6.0, 7.0] and table.page()["can_redo"] is False


def test_saved_edits_can_be_undone(board: Board) -> None:
    """저장한 뒤 되돌리면 다시 저장하지 않은 표입니다. 새로 고치면 다시 하기 기록은 지웁니다."""
    table = board.table()
    table.edit((0, 0, "5"))
    table.post("save")

    assert table.post("undo").json() == {"edited_tables": ["tbl"], "unsaved_tables": ["tbl"]}
    page = table.page()
    assert page["unsaved_cells"] == [[0, 0]] and page["can_redo"] is True

    table.edit((2, 0, "8"))
    assert table.page()["can_redo"] is False


def test_discard_drops_the_unsaved_edits_only(board: Board) -> None:
    table = board.table()
    table.edit((1, 0, "5.5"))
    table.post("save")
    table.edit((1, 0, "9"), (0, 0, "8"))

    assert board.delete("/api/tables/tbl/draft").json() == EDITED
    assert table.values() == [1.0, 5.5, 3.0]


def test_revert_goes_back_to_the_original(work: WorkFolder, board: Board) -> None:
    table = board.table()
    table.edit((1, 0, "5.5"))
    table.post("save")
    table.edit((2, 0, "7"))

    assert board.delete("/api/tables/tbl/edits").json() == NOTHING
    assert table.values() == [1.0, 2.0, 3.0] and list(work.edits.iterdir()) == []


def test_saving_the_original_values_removes_the_edited_table(work: WorkFolder, board: Board) -> None:
    table = board.table()
    table.edit((1, 0, "5.5"))
    table.post("save")
    table.edit((1, 0, "2"))

    assert table.post("save").json() == NOTHING
    assert list(work.edits.iterdir()) == []


def test_save_all_saves_every_unsaved_table(work: WorkFolder, board: Board) -> None:
    pd.DataFrame({"A": [1.0]}).to_parquet(work.tables / "other.parquet")
    board.table().edit((1, 0, "5.5"))
    board.table("other").edit((0, 0, "2"))

    saved = board.post("/api/tables/save").json()

    assert saved == {"edited_tables": ["other", "tbl"], "unsaved_tables": []}
    assert _rate(board) == 5.5


@pytest.mark.parametrize(
    ("edits", "message"),
    [
        ([(0, 1, "1.5")], "Column COUNT holds integers"),
        ([(0, 0, "abc")], "Column VAL holds numbers"),
        ([(0, 0, "9"), (9, 0, "1")], "The row number is outside the table"),
        ([(0, 3, "1")], "The column number is outside the table"),
    ],
)
def test_a_wrong_edit_changes_nothing(board: Board, edits, message) -> None:
    refused = board.table().edit(*edits)
    assert refused.status_code == 400 and message in refused.json()["detail"]["title"]
    assert board.table().values() == [1.0, 2.0, 3.0] and board.model()["unsaved_tables"] == []


def test_a_table_that_does_not_exist_is_refused(board: Board) -> None:
    missing = board.get("/api/tables/none")
    assert missing.status_code == 404 and "Table not found: none" in missing.json()["detail"]["title"]
    assert board.table(".hidden").edit((0, 0, "1")).status_code == 400

    board.post("/api/inputs", json={"table_dirs": []})
    assert "Check table_dirs on the Run tab" in board.get("/api/tables/tbl").json()["detail"]["title"]


# =============================================================================
# 목록
# =============================================================================
def test_the_listing_says_when_the_original_changed(work: WorkFolder, board: Board) -> None:
    """고친 뒤 원본이 바뀌어도 고친 표로 계산하고, 목록과 표에 알립니다."""
    board.table().edit((1, 0, "5.5"))
    board.table().post("save")
    source = work.write_table(1.0, 4.0, 3.0)

    assert board.get("/api/tables").json() == {
        "folders": [str(work.tables)],
        "edits_folder": str(work.edits),
        "backups": str(work.edits / "backups"),
        "tables": [
            {
                "name": "tbl",
                "source": str(source),
                "edited": True,
                "unsaved": False,
                "stale": True,
                "apply_blocked": None,
            }
        ],
        "can_open_folder": False,
    }
    assert board.table().page()["stale"] is True and _rate(board) == 5.5


def test_the_edits_folder_opens_only_on_the_same_pc(work: WorkFolder, board: Board, monkeypatch) -> None:
    opened: list[Path] = []
    monkeypatch.setattr(tables_api, "open_in_file_manager", opened.append)

    assert board.post("/api/tables/open-folder").status_code == 403 and opened == []

    local = Board(board.app, client=("127.0.0.1", 50000))
    assert local.get("/api/tables").json()["can_open_folder"] is True
    assert local.post("/api/tables/open-folder").json() == {"opened": str(work.edits)}
    assert opened == [work.edits] and work.edits.is_dir()


@pytest.mark.parametrize(
    ("platform", "command"), [("linux", ["xdg-open"]), ("darwin", ["open"]), ("win32", ["startfile"])]
)
def test_the_file_manager_of_the_platform_is_used(tmp_path, monkeypatch, platform, command) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(filemanager.sys, "platform", platform)
    monkeypatch.setattr(filemanager.os, "startfile", lambda path: calls.append(["startfile", str(path)]), raising=False)
    monkeypatch.setattr(filemanager.subprocess, "Popen", lambda arguments, **options: calls.append(arguments))

    filemanager.open_in_file_manager(tmp_path)

    assert calls == [[*command, str(tmp_path)]]


def test_two_originals_that_differ_only_in_case_are_answered_with_the_reason(work: WorkFolder, board: Board) -> None:
    """표 폴더에서 표를 정할 수 없으면 표 목록 대신 고칠 것을 적은 문구를 답합니다."""
    (work.tables / "TBL.parquet").write_bytes((work.tables / "tbl.parquet").read_bytes())
    if len(list(work.tables.glob("*.parquet"))) == 1:
        pytest.skip("this file system ignores case, so one folder cannot hold the two files")

    answer = board.get("/api/tables")
    computed = board.post("/api/model/compute", json={})

    assert answer.status_code == 400
    assert "TBL.parquet and tbl.parquet" in answer.json()["detail"]["title"]
    # 모델 코드의 예외가 아니므로 「문제」 상자가 아니라 실행 탭 값의 오류로 답합니다.
    assert computed.status_code == 400 and "problem" not in computed.json()["detail"]
    assert "TBL.parquet and tbl.parquet" in computed.json()["detail"]["detail"]


def test_an_edited_table_hides_an_original_whose_name_differs_only_in_case(work: WorkFolder, board: Board) -> None:
    """「계산」은 고친 표 폴더를 앞에 두고 찾습니다. 표 목록도 같은 규칙으로 찾습니다."""
    board.table().edit((1, 0, "5.5"))
    board.table().post("save")
    (work.tables / "tbl.parquet").rename(work.tables / "TBL.parquet")

    tables = board.get("/api/tables").json()["tables"]

    assert [(entry["name"], entry["edited"]) for entry in tables] == [("tbl", True)]
    assert _rate(board) == 5.5
