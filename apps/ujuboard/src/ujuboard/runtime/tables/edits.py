"""보드에서 고친 표를 이 PC 에 저장하고 계산에 씁니다.

「저장」은 원본 표 폴더에 쓰지 않습니다. 표 폴더는 여러 사람과 `uju run` 이 함께 읽기 때문입니다. 저장한 표는 사용자
폴더의 고친 표 폴더에 원본과 같은 이름의 parquet 으로 둡니다. 모델의 `table_dirs` 맨 앞에 이 폴더를
두므로(`LiveModel.apply`) 「계산」은 원본 대신 고친 표를 읽습니다.

- 값을 고치면 먼저 메모리의 표(`Draft`)만 바뀝니다. 「계산」은 저장한 표만 읽습니다.
- 저장한 표가 원본과 같아지면 고친 표를 지웁니다.
- 고친 뒤 원본이 바뀌면 목록에 알리고, 고친 표를 그대로 계산에 씁니다.
- 원본 파일은 사용자가 「원본에 반영」을 누를 때만 바뀝니다. 바꾸기 전의 원본은 `backups/` 에 복사합니다.
"""

from __future__ import annotations

import functools
import os
import threading
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from pandas.api.types import is_numeric_dtype

from uju.plural import counted
from uju.tables.files import first_table_files
from uju.tables.pool import TablePool
from uju.tables.signatures import Stamp

from ... import settings as board_settings
from ...errors import BoardError
from .. import recent
from ..locking import locked
from . import originals
from .cells import CellValue, ColumnKind, TableData, cell, parse, read_table, same
from .draft import Change, Draft
from .rows import select_rows

#: 화면에 한 번에 보내는 행 수의 상한입니다. 화면은 보이는 행만 요청합니다.
_MAX_PAGE_ROWS = 1000


def edits_folder(model_dir: Path) -> Path:
    """모델 폴더에 딸린 고친 표 폴더입니다."""
    return board_settings.state_root() / "tables" / recent.folder_key(model_dir.name, model_dir)


def edited_tables(folder: Path) -> list[str]:
    """고친 표 폴더 `folder` 에 저장한 표의 이름입니다."""
    return _sorted_names(path.stem for path in folder.glob("*.parquet"))


class TableNotFoundError(BoardError):
    """실행 탭의 표 폴더에 그 이름의 표가 없습니다."""

    def __init__(self, name: str) -> None:
        super().__init__(f"Table not found: {name}. Check table_dirs on the Run tab.")


class OriginalChangedError(BoardError):
    """고친 뒤 원본이 바뀌었습니다. 사용자가 확인하면 그래도 반영합니다."""


# =============================================================================
# 화면과 주고받는 값
# =============================================================================
@dataclass(frozen=True)
class CellEdit:
    """값 하나를 고치는 요청입니다. `row` 는 원본에서의 행 번호이고 `col` 은 값 열의 위치입니다."""

    row: int
    col: int
    value: str


@dataclass(frozen=True)
class TableEntry:
    """표 목록의 표 하나입니다."""

    name: str
    #: 계산이 이 이름으로 읽는 원본 파일입니다. 원본이 없어졌으면 `None` 입니다.
    source: Path | None
    #: 저장한 고친 표가 있습니다.
    edited: bool
    #: 저장하지 않은 수정이 있습니다.
    unsaved: bool
    #: 고친 표를 만든 원본이 지금 원본과 다릅니다.
    stale: bool
    #: 고친 표를 원본에 반영할 수 없는 이유입니다.
    apply_blocked: str | None


@dataclass(frozen=True)
class TableList:
    """실행 탭의 표 폴더와 표 목록입니다."""

    folders: list[Path]
    #: 고친 표 폴더와, 「원본에 반영」이 원본을 복사해 두는 폴더입니다.
    edits_folder: Path
    backups: Path
    tables: list[TableEntry]


@dataclass(frozen=True)
class Column:
    name: str
    kind: ColumnKind


@dataclass(frozen=True)
class Row:
    #: 원본에서의 행 번호입니다. 거르거나 정렬해도 바뀌지 않습니다.
    row: int
    keys: list[CellValue]
    values: list[CellValue]


@dataclass(frozen=True)
class TablePage(TableEntry):
    """표의 일부입니다."""

    #: 고칠 수 없는 키 열의 이름입니다.
    keys: list[str]
    columns: list[Column]
    rows: list[Row]
    offset: int
    #: 조건에 맞는 행 수와 표 전체의 행 수입니다.
    total: int
    total_all: int
    #: `rows` 에서 저장한 값이 원본과 다른 값의 `(행, 열)` 입니다.
    edited_cells: list[tuple[int, int]]
    #: 표 전체에서 원본과 다른 값의 수입니다. 고치지 않았거나 원본과 모양이 다르면 `None` 입니다.
    edited_total: int | None
    #: `rows` 에서 저장하지 않은 값의 `(행, 열)` 과, 표 전체에서 저장하지 않은 값의 수입니다.
    unsaved_cells: list[tuple[int, int]]
    unsaved_total: int
    can_undo: bool
    can_redo: bool


@dataclass(frozen=True)
class Applied:
    """「원본에 반영」의 결과입니다. 바꾼 원본과, 바꾸기 전의 원본을 복사한 파일입니다."""

    original: Path
    backup: Path


# =============================================================================
# 고친 표
# =============================================================================
class TableEdits:
    """모델 폴더 하나의 고친 표입니다."""

    def __init__(self, folder: Path, table_dirs: Callable[[], Sequence[str]], lock: threading.RLock) -> None:
        """`folder` 는 고친 표 폴더이고, `table_dirs` 는 실행 탭의 표 폴더를 반환합니다."""
        self.folder = folder
        self.lock = lock
        self._table_dirs = table_dirs
        self._drafts: dict[str, Draft] = {}
        self._write_checks = originals.WriteChecks()
        #: 표마다 마지막으로 거르고 정렬한 결과입니다.
        self._selections: dict[str, tuple[object, np.ndarray]] = {}

    @property
    def backups(self) -> Path:
        return self.folder / "backups"

    # ---- 목록 -------------------------------------------------------------------------------------

    @locked
    def edited(self) -> list[str]:
        """「계산」이 원본 대신 읽는 고친 표의 이름입니다."""
        return edited_tables(self.folder) if self._table_dirs() else []

    @locked
    def unsaved(self) -> list[str]:
        """저장하지 않은 수정이 있는 표의 이름입니다."""
        return _sorted_names(name for name, draft in self._drafts.items() if draft.unsaved)

    @locked
    def names(self) -> list[str]:
        """실행 탭의 표 폴더에 있는 표와 고친 표의 이름입니다.

        「계산」처럼 고친 표 폴더를 앞에 두고 찾습니다. 그래서 고친 표는 대소문자만 다른 원본의 이름도 가립니다.
        """
        dirs = self._table_dirs()
        return _sorted_names(first_table_files([self.folder, *dirs])) if dirs else []

    @locked
    def listing(self) -> TableList:
        pool = self._pool()
        entries = [self._entry(name, pool.path_of(name)) for name in self.names()]
        return TableList(pool.dirs, self.folder, self.backups, entries)

    def _entry(self, name: str, source: Path | None) -> TableEntry:
        edited = self._edited_file(name).is_file()
        return TableEntry(
            name=name,
            source=source,
            edited=edited,
            unsaved=name in self._drafts and bool(self._drafts[name].unsaved),
            stale=edited and self._is_stale(name, source),
            apply_blocked=self._apply_refusal(name, source) if edited else None,
        )

    # ---- 파일 -------------------------------------------------------------------------------------

    def _pool(self) -> TablePool:
        """실행 탭의 표 폴더에서 원본을 찾는 표 풀입니다. 계산과 같은 규칙으로 찾습니다.

        고친 표의 원본을 경로로 비교하므로, 상대 경로로 적은 폴더를 절대 경로로 바꿉니다.
        """
        return TablePool([os.path.abspath(folder) for folder in self._table_dirs()])

    def _edited_file(self, name: str) -> Path:
        if not name or name.startswith(".") or Path(name).name != name:
            raise BoardError(f"Not a table name: {name!r}")
        return self.folder / f"{name}.parquet"

    def _shown_file(self, name: str) -> Path:
        """화면에 보일 파일입니다. 고친 표가 있으면 고친 표입니다."""
        edited = self._edited_file(name)
        shown = edited if edited.is_file() else self._pool().path_of(name)
        if shown is None:
            raise TableNotFoundError(name)
        return shown

    def _is_stale(self, name: str, source: Path | None) -> bool:
        if source is None:
            return True
        origin = originals.Origin.read(self._edited_file(name))
        return origin is not None and (not _is_same_path(origin.path, source) or origin.stamp != Stamp.of(source))

    def _apply_refusal(self, name: str, source: Path | None, *, recheck: bool = False) -> str | None:
        """고친 표를 원본에 반영할 수 없는 이유입니다."""
        if source is None:
            return "The original is not in the table folders on the Run tab. There is no original file to apply to."
        if refusal := self._write_checks.refusal(source, recheck=recheck):
            return refusal
        # 실행 탭의 표 폴더를 바꾸면 이름이 같은 다른 표가 원본이 됩니다. 그 표를 바꾸면 고치지 않은 값까지 사라집니다.
        origin = originals.Origin.read(self._edited_file(name))
        if origin is not None and not _is_same_path(origin.path, source):
            return (
                f"This edited table was made from another original ({origin.path}). It is not applied to the current "
                f"original ({source}). Point the table folders on the Run tab back to that original's folder and "
                'apply, or delete the edited table with "Revert to original".'
            )
        return None

    # ---- 읽기 -------------------------------------------------------------------------------------

    @locked
    def page(
        self, name: str, offset: int, limit: int, filters: Mapping[str, str] | None = None, sort: str | None = None
    ) -> TablePage:
        """표의 일부입니다. 저장하지 않은 수정도 보입니다. `filters` 와 `sort` 는 `rows.select_rows` 의 것입니다."""
        shown = self._shown_file(name)
        draft = self._draft(name, shown)
        table = draft.table if draft else read_table(shown)
        selected = self._select(name, table, shown, filters or {}, sort)
        rows = selected[max(offset, 0) :][: min(max(limit, 1), _MAX_PAGE_ROWS)]
        entry = self._entry(name, self._pool().path_of(name))
        changed = _changed_cells(shown, entry.source) if entry.edited else None
        unsaved = np.array(sorted(draft.unsaved) if draft else [], dtype=int).reshape(-1, 2)
        return TablePage(
            **vars(entry),
            keys=table.keys,
            columns=[Column(str(title), kind) for title, kind in zip(table.frame.columns, table.kinds, strict=True)],
            rows=_page_rows(table, rows),
            offset=offset,
            total=len(selected),
            total_all=len(table.frame),
            edited_cells=[] if changed is None else _cells_in(changed, rows),
            edited_total=None if changed is None else len(changed),
            unsaved_cells=_cells_in(unsaved, rows),
            unsaved_total=len(unsaved),
            can_undo=draft is not None and draft.can_undo,
            can_redo=draft is not None and draft.can_redo,
        )

    def _draft(self, name: str, shown: Path) -> Draft | None:
        """고치는 중인 표입니다. 저장할 것이 없는데 그 파일이 바뀌었으면 버립니다."""
        draft = self._drafts.get(name)
        if draft and not draft.unsaved and (draft.base != shown or draft.stamp != Stamp.of(shown)):
            del self._drafts[name]
            return None
        return draft

    def _select(
        self, name: str, table: TableData, shown: Path, filters: Mapping[str, str], sort: str | None
    ) -> np.ndarray:
        """조건에 맞는 행의 번호입니다.

        값을 고쳐도 조건이나 파일이 바뀔 때까지 다시 구하지 않습니다. 다시 구하면 방금 고친 행이 화면에서 사라집니다.
        """
        request = (shown, Stamp.of(shown), tuple(filters.items()), sort)
        previous, rows = self._selections.get(name, (None, None))
        if rows is None or previous != request:
            rows = select_rows(table, filters, sort)
            self._selections[name] = (request, rows)
        return rows

    # ---- 고치기 -----------------------------------------------------------------------------------

    @locked
    def edit(self, name: str, edits: Sequence[CellEdit]) -> None:
        """값들을 고칩니다. 하나라도 고칠 수 없으면 아무것도 고치지 않고 `BoardError` 를 발생시킵니다."""
        shown = self._shown_file(name)
        draft = self._draft(name, shown)
        table = draft.table if draft else read_table(shown)
        changes = [change for edit in edits if not same((change := _change(table, edit)).before, change.after)]
        if changes:
            if draft is None:
                draft = self._drafts[name] = Draft(table, shown)
            draft.edit(changes)

    @locked
    def undo(self, name: str) -> None:
        """마지막 요청의 수정을 되돌립니다."""
        if (draft := self._drafts.get(name)) and draft.can_undo:
            draft.undo()

    @locked
    def redo(self, name: str) -> None:
        if (draft := self._drafts.get(name)) and draft.can_redo:
            draft.redo()

    @locked
    def save(self, name: str) -> None:
        """저장하지 않은 수정을 고친 표 폴더에 씁니다."""
        draft = self._drafts.get(name)
        if draft is None or not draft.unsaved:
            return
        source = self._pool().path_of(name)
        if source is not None and read_table(source).frame.equals(draft.table.frame):
            self._delete(name)
            draft.mark_saved(source)
        else:
            draft.mark_saved(self._write(name, draft))

    @locked
    def save_all(self) -> None:
        for name in self.unsaved():
            self.save(name)

    @locked
    def discard(self, name: str) -> None:
        """저장하지 않은 수정을 버립니다."""
        self._drafts.pop(name, None)

    @locked
    def revert(self, name: str) -> None:
        """고친 표와 저장하지 않은 수정을 버리고 원본으로 되돌립니다."""
        self._delete(name)
        self._drafts.pop(name, None)

    def _write(self, name: str, draft: Draft) -> Path:
        target = self._edited_file(name)
        self.folder.mkdir(parents=True, exist_ok=True)
        staging = target.with_name(f"{target.name}.tmp-{os.getpid()}")
        try:
            draft.table.frame.to_parquet(staging)
            os.replace(staging, target)
        finally:
            staging.unlink(missing_ok=True)
        if draft.base != target:
            # 고치는 동안 실행 탭의 표 폴더나 원본이 바뀌었을 수 있으므로, 지금 원본이 아니라 고치기 시작한 원본을
            # 적습니다.
            originals.Origin(draft.base, draft.stamp).write(target)
        return target

    def _delete(self, name: str) -> None:
        edited = self._edited_file(name)
        edited.unlink(missing_ok=True)
        originals.origin_file(edited).unlink(missing_ok=True)

    # ---- 원본에 반영 ------------------------------------------------------------------------------

    @locked
    def apply(self, name: str, *, overwrite_changed: bool = False) -> Applied:
        """원본 파일을 저장한 고친 표로 바꾸고, 고친 표를 지웁니다.

        반영할 수 없으면 `BoardError` 입니다. 고친 뒤 원본이 바뀌었으면 `overwrite_changed` 일 때만 반영하고, 아니면
        `OriginalChangedError` 를 발생시킵니다.
        """
        edited = self._edited_file(name)
        if not edited.is_file():
            raise BoardError(f"{name} has no saved edited table.")
        if name in self.unsaved():
            raise BoardError(f"{name} has unsaved edits. Save first, then apply to the original.")
        source = self._pool().path_of(name)
        if refusal := self._apply_refusal(name, source, recheck=True):
            raise BoardError(refusal)
        if self._is_stale(name, source) and not overwrite_changed:
            raise OriginalChangedError(
                f"The original changed after the edit: {source}. Overwriting keeps that changed original only in the "
                "backup."
            )
        backup = originals.back_up(source, self.backups)
        originals.replace(source, edited)
        self.revert(name)
        return Applied(source, backup)


# =============================================================================
# 표의 값
# =============================================================================
def _sorted_names(names: Iterable[str]) -> list[str]:
    return sorted(names, key=str.casefold)


def _is_same_path(a: Path, b: Path) -> bool:
    return os.path.normcase(a) == os.path.normcase(b)


def _change(table: TableData, edit: CellEdit) -> Change:
    """요청한 수정입니다. 고칠 수 없는 값이면 `BoardError` 입니다."""
    rows, columns = table.frame.shape
    if not 0 <= edit.row < rows:
        raise BoardError(f"The row number is outside the table: {edit.row} ({counted(rows, 'row')})")
    if not 0 <= edit.col < columns:
        raise BoardError(f"The column number is outside the table: {edit.col} ({counted(columns, 'value column')})")
    title = str(table.frame.columns[edit.col])
    kind = table.kinds[edit.col]
    if kind == "other":
        raise BoardError(f"Column {title} has a type that cannot be edited ({table.frame.dtypes.iloc[edit.col]}).")
    before = table.frame.iat[edit.row, edit.col]
    return Change(edit.row, edit.col, before, parse(edit.value, kind, title, before))


def _page_rows(table: TableData, rows: np.ndarray) -> list[Row]:
    part = table.frame.iloc[rows]
    keys = [part.index.get_level_values(level) for level in range(len(table.keys))]
    key_rows = zip(*keys, strict=True) if keys else ((),) * len(rows)
    return [
        Row(row, [cell(value) for value in key], [cell(value) for value in values])
        for row, key, values in zip(rows.tolist(), key_rows, part.to_numpy(dtype=object), strict=True)
    ]


def _cells_in(cells: np.ndarray, rows: np.ndarray) -> list[tuple[int, int]]:
    """`(행, 열)` 가운데 `rows` 의 행에 있는 것입니다."""
    return [(row, column) for row, column in cells[np.isin(cells[:, 0], rows)].tolist()]


def _changed_cells(edited: Path, source: Path | None) -> np.ndarray | None:
    """원본과 값이 다른 `(행, 열)` 입니다. 원본이 없거나 모양이 다르면 `None` 입니다."""
    return None if source is None else _differences(edited, Stamp.of(edited), source, Stamp.of(source))


@functools.lru_cache(maxsize=1)
def _differences(edited: Path, _edited: Stamp, source: Path, _source: Stamp) -> np.ndarray | None:
    mine, theirs = read_table(edited).frame, read_table(source).frame
    if not (mine.columns.equals(theirs.columns) and mine.index.equals(theirs.index)):
        return None
    changed = [_differs(mine.iloc[:, at], theirs.iloc[:, at]) for at in range(mine.shape[1])]
    return np.argwhere(np.column_stack(changed)) if changed else np.empty((0, 2), dtype=int)


def _differs(mine: pd.Series, theirs: pd.Series) -> np.ndarray:
    """행마다 화면에 보이는 값이 다른지입니다. :func:`same` 처럼 빈칸끼리는 같습니다."""
    if not (is_numeric_dtype(mine) and is_numeric_dtype(theirs)):
        # 범주나 목록이 있는 열은 pandas 가 비교하지 못합니다.
        mine, theirs = mine.astype(object).map(cell), theirs.astype(object).map(cell)
    # 빈칸이 있는 `Int64` 열을 비교한 결과에는 `pd.NA` 가 있습니다.
    alike = (mine == theirs).fillna(False) | (mine.isna() & theirs.isna())
    return ~alike.to_numpy(dtype=bool)
