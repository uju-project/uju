"""저장하지 않은 수정이 있는 표입니다. 서버의 메모리에만 있습니다."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, NamedTuple

from uju.tables.signatures import Stamp

from .cells import TableData, same


class Change(NamedTuple):
    """값 하나의 수정입니다. `column` 은 값 열의 위치입니다."""

    row: int
    column: int
    before: Any
    after: Any

    def reversed(self) -> Change:
        return self._replace(before=self.after, after=self.before)


class Draft:
    """고치는 중인 표입니다. 요청 하나로 고친 값들을 한 단계로 되돌립니다."""

    def __init__(self, table: TableData, base: Path) -> None:
        """`table` 은 파일 `base` 에서 읽은 표입니다."""
        self.table = table.copy()
        #: 저장한 값과 다른 값의 위치 `(행, 열)` 마다 저장한 값입니다.
        self.unsaved: dict[tuple[int, int], Any] = {}
        self._undo: list[Sequence[Change]] = []
        self._redo: list[Sequence[Change]] = []
        self.mark_saved(base)

    def mark_saved(self, base: Path) -> None:
        """지금 값이 파일 `base` 의 값과 같습니다. 되돌리기 기록은 그대로 두어 저장한 뒤에도 되돌릴 수 있습니다."""
        self.base = base
        self.stamp = Stamp.of(base)
        self.unsaved.clear()

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    def edit(self, changes: Sequence[Change]) -> None:
        self._write(changes)
        self._undo.append(changes)
        self._redo.clear()

    def undo(self) -> None:
        changes = self._undo.pop()
        self._write(change.reversed() for change in reversed(changes))
        self._redo.append(changes)

    def redo(self) -> None:
        changes = self._redo.pop()
        self._write(changes)
        self._undo.append(changes)

    def _write(self, changes: Iterable[Change]) -> None:
        for row, column, before, after in changes:
            self.table.frame.iat[row, column] = after
            if same(self.unsaved.setdefault((row, column), before), after):
                del self.unsaved[row, column]
