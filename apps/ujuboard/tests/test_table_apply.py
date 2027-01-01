"""「원본에 반영」은 저장한 고친 표로 원본 파일을 바꿉니다. 바꾸기 전의 원본은 백업합니다."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd
import pytest
from boards import Board, WorkFolder

from uju.publish import MANIFEST_FILENAME
from ujuboard.runtime.tables import originals


@pytest.fixture
def edited(board: Board) -> Board:
    """표의 둘째 값을 5.5 로 고쳐 저장한 보드입니다."""
    board.table().edit((1, 0, "5.5"))
    board.table().post("save")
    return board


@pytest.fixture
def source(work: WorkFolder) -> Path:
    return work.tables / "tbl.parquet"


def _values(table: Path) -> list[float]:
    return pd.read_parquet(table)["VAL"].tolist()


def _refuse_with(error: OSError):
    def refuse(*args, **kwargs):
        raise error

    return refuse


# =============================================================================
# 반영
# =============================================================================
def test_the_original_is_replaced_and_backed_up(work: WorkFolder, edited: Board, source) -> None:
    before = source.read_bytes()

    applied = edited.table().post("apply").json()

    backup = Path(applied.pop("backup"))
    assert applied == {"original": str(source), "edited_tables": [], "unsaved_tables": []}
    assert _values(source) == [1.0, 5.5, 3.0]
    assert backup.name == "tbl.parquet" and backup.parent.parent == work.edits / "backups"
    assert backup.read_bytes() == before
    record = json.loads(backup.with_name("tbl.source.json").read_text(encoding="utf-8"))
    assert record["path"] == str(source) and record["size"] == len(before)
    # 임시 파일도, 고친 표도 남기지 않습니다.
    assert [path.name for path in work.tables.iterdir()] == ["tbl.parquet"]
    assert [path.name for path in work.edits.iterdir()] == ["backups"]

    assert edited.table().entry()["edited"] is False
    assert "edited table" not in edited.compute()["status"]["detail"]
    assert edited.value("rate")["value"] == 5.5


def test_the_folder_the_compute_reads_is_the_one_replaced(work: WorkFolder, source) -> None:
    """같은 이름의 표가 여러 폴더에 있으면 앞 폴더의 표를 읽습니다."""
    second = work.write_table(100.0, 200.0, 300.0, folder=work.root / "second")
    board = work.open()
    board.compute(table_dirs=["tables", "second"])
    board.table().edit((1, 0, "5.5"))
    board.table().post("save")

    assert board.table().post("apply").status_code == 200
    assert _values(source) == [1.0, 5.5, 3.0] and _values(second) == [100.0, 200.0, 300.0]


def test_backups_taken_in_the_same_second_are_all_kept(work: WorkFolder, source) -> None:
    backups = [originals.back_up(source, work.edits / "backups") for _ in range(3)]
    assert len(set(backups)) == 3 and all(backup.is_file() for backup in backups)


# =============================================================================
# 반영하지 않는 표
# =============================================================================
def _refusal(board: Board, status: int = 400, **params) -> str:
    refused = board.table().post("apply", **params)
    assert refused.status_code == status, refused.json()
    return refused.json()["detail"]["title"]


def test_a_table_without_saved_edits_is_refused(board: Board, edited: Board, source) -> None:
    board.table().edit((0, 0, "9"))
    assert "Save first" in _refusal(board)
    board.delete("/api/tables/tbl/edits")
    assert "has no saved edited table" in _refusal(board)
    assert _values(source) == [1.0, 2.0, 3.0]


@pytest.mark.parametrize("changed", ["after saving", "before saving"])
def test_a_changed_original_is_replaced_only_when_confirmed(work: WorkFolder, board: Board, source, changed) -> None:
    """고치기 시작한 뒤에 다른 사람이 원본을 바꿨으면 화면이 확인을 받고 다시 요청합니다."""
    board.table().edit((1, 0, "5.5"))
    if changed == "after saving":
        board.table().post("save")
    work.write_table(1.0, 4.0, 3.0)
    board.table().post("save")

    assert "The original changed after the edit" in _refusal(board, 409)
    assert _values(source) == [1.0, 4.0, 3.0]

    applied = board.table().post("apply", overwrite_changed=True).json()
    assert _values(source) == [1.0, 5.5, 3.0] and _values(Path(applied["backup"])) == [1.0, 4.0, 3.0]


@pytest.mark.parametrize("moved", ["after saving", "before saving"])
def test_a_table_of_another_folder_is_never_replaced(work: WorkFolder, board: Board, source, moved) -> None:
    """실행 탭의 표 폴더를 바꾸면 이름만 같은 다른 표가 원본이 됩니다. 확인해도 그 표에는 반영하지 않습니다."""
    other = work.write_table(100.0, 200.0, 300.0, folder=work.root / "other")
    board.table().edit((1, 0, "5.5"))
    if moved == "after saving":
        board.table().post("save")
    board.post("/api/inputs", json={"table_dirs": ["other"]})
    board.table().post("save")

    reason = board.table().entry()["apply_blocked"]
    assert reason.startswith(f"This edited table was made from another original ({source}).") and str(other) in reason
    assert board.table().page()["apply_blocked"] == reason
    assert _refusal(board, overwrite_changed=True) == reason
    assert _values(other) == [100.0, 200.0, 300.0]

    board.post("/api/inputs", json={"table_dirs": ["tables"]})
    assert board.table().post("apply").status_code == 200 and _values(source) == [1.0, 5.5, 3.0]


def test_a_published_folder_is_not_changed(work: WorkFolder, edited: Board, source) -> None:
    manifest = work.root / MANIFEST_FILENAME
    manifest.write_text("{}", encoding="utf-8")
    reason = edited.table().entry()["apply_blocked"]
    assert "published folder" in reason and str(manifest) in reason
    assert _refusal(edited, overwrite_changed=True) == reason
    assert _values(source) == [1.0, 2.0, 3.0]


def test_a_folder_that_cannot_be_written_is_named(work: WorkFolder, edited: Board, monkeypatch) -> None:
    """관리자 계정은 권한이 없는 폴더에도 쓰므로 임시 파일 만들기를 막아 확인합니다."""
    monkeypatch.setattr(originals.tempfile, "mkstemp", _refuse_with(PermissionError(13, "Permission denied")))
    reason = f"Cannot write to the original's folder: {work.tables} (Permission denied)"
    assert edited.table().entry()["apply_blocked"] == reason
    assert _refusal(edited) == reason


def test_a_table_that_is_not_edited_has_no_reason(board: Board) -> None:
    assert board.table().entry()["apply_blocked"] is None


def test_a_failed_replace_keeps_the_original_and_the_edit(work: WorkFolder, edited: Board, source, monkeypatch) -> None:
    monkeypatch.setattr(originals.os, "replace", _refuse_with(PermissionError(13, "Permission denied")))
    assert "The original is unchanged" in _refusal(edited)
    assert _values(source) == [1.0, 2.0, 3.0]
    assert [path.name for path in work.tables.iterdir()] == ["tbl.parquet"]
    assert edited.model()["edited_tables"] == ["tbl"]


# =============================================================================
# 여러 사람이 쓰는 폴더의 권한과 그룹
# =============================================================================
def _another_group() -> int | None:
    """이 사용자가 파일에 줄 수 있는, 기본 그룹이 아닌 그룹입니다. 관리자는 모든 번호를 줄 수 있습니다."""
    if os.name == "nt":
        return None
    if os.geteuid() == 0:
        return 4712
    return next((group for group in os.getgroups() if group != os.getegid()), None)


posix_only = pytest.mark.skipif(os.name == "nt", reason="Windows 의 파일에는 권한 비트가 없습니다")
needs_group = pytest.mark.skipif(_another_group() is None, reason="파일에 줄 수 있는 다른 그룹이 없습니다")


@posix_only
def test_the_mode_of_the_original_is_kept(edited: Board, source) -> None:
    source.chmod(0o664)
    assert edited.table().post("apply").status_code == 200
    assert source.stat().st_mode & 0o777 == 0o664


@needs_group
def test_the_group_of_the_original_is_kept(edited: Board, source) -> None:
    os.chown(source, -1, _another_group())
    assert edited.table().post("apply").status_code == 200
    assert source.stat().st_gid == _another_group()


@needs_group
def test_nothing_is_replaced_when_the_group_cannot_be_kept(work, edited: Board, source, monkeypatch) -> None:
    os.chown(source, -1, _another_group())
    monkeypatch.setattr(originals.os, "chown", _refuse_with(PermissionError(1, "Operation not permitted")))
    assert "the original's group" in _refusal(edited)
    assert _values(source) == [1.0, 2.0, 3.0]
    assert [path.name for path in work.tables.iterdir()] == ["tbl.parquet"]
    assert edited.model()["edited_tables"] == ["tbl"]
