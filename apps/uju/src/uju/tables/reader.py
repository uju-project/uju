"""표 하나를 읽는 규칙입니다. 모델이 부르는 메서드는 `uju.tablemethods` 에 있습니다.

- 조회 키가 키 레벨보다 하나 많으면 마지막 키는 값 컬럼의 이름입니다. 주지 않으면 첫 값 컬럼을 읽습니다.
- 빈칸은 0 이고, 수로 읽는 메서드가 만난 문자는 `ValueError` 입니다.
- 행 번호는 1부터 세고, 0 이하는 마지막 행에서 거꾸로 셉니다.

조회가 찾지 못하면 `None` 을 반환합니다. 기본값을 쓸지 중단할지는 부르는 쪽이 정합니다.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple

import numpy as np
from numpy.typing import NDArray

from uju.plural import counted

from ..markers import RAISE
from ..spec import RUN_ID_FIELD
from .codes import KIND_INT, MISSING
from .strings import canonical_text, fold_text
from .table import Table, month_grid_start

#: 키 수가 표의 키 레벨 수와 다를 때 할 일입니다. 실행 전 점검도 같은 문구를 씁니다.
SET_INDEX_ADVICE = "Check that the parquet file declares its keys with set_index([...])"


# =============================================================================
# 원소 하나
# =============================================================================
class Cell(NamedTuple):
    """조회가 찾은 원소입니다. 행 번호는 0부터 셉니다."""

    table: Table
    row: int
    column: int

    def number(self) -> float:
        """수로 읽습니다. 빈칸은 0 이고, 수가 아닌 문자는 `ValueError` 입니다."""
        if self.table.is_blank(self.row, self.column):
            return 0.0
        value = self.table.number(self.row, self.column)
        if math.isnan(value):
            raise ValueError(
                f"A numeric table read got a text value: {self.text()!r}; "
                "check whether the column should be read with the text form (*_text)"
            )
        return value

    def text(self) -> str:
        """문자로 읽습니다."""
        return self.table.text(self.row, self.column)


def key_count_ok(given: int, levels: int) -> bool:
    """키 수가 표의 키 레벨 수와 맞는지 확인합니다. 값 컬럼의 이름을 더하면 하나 더 많습니다."""
    return given in (levels, levels + 1)


def locate(table: Table, keys: Sequence[object]) -> Cell | None:
    """키로 원소를 찾습니다."""
    column = 0
    if len(keys) == table.n_keys + 1:
        *keys, label = keys
        column = table.column(label)
    row = table.row_of(keys)
    return None if MISSING in (row, column) else Cell(table, row, column)


def locate_row(table: Table, position: int, label: object) -> Cell | None:
    """행 번호와 컬럼 이름으로 원소를 찾습니다. 키 레벨도 이름으로 찾지만 첫 키 레벨은 찾지 못합니다."""
    row = int(position) - 1
    if row < 0:
        row += table.n_rows
    column = table.level_or_column(label)
    return Cell(table, row, column) if 0 <= row < table.n_rows and column != MISSING else None


# =============================================================================
# 월 격자
# =============================================================================
class MonthGrid(NamedTuple):
    """시나리오마다의 월별 값입니다."""

    #: 모양이 (시나리오, 달)인 값입니다. 시나리오 축이 없는 표는 행이 하나입니다.
    values: NDArray[np.float64]
    #: 첫 달(`연 * 12 + 월`)입니다.
    start: int

    def at(self, month: int) -> NDArray[np.float64]:
        """한 달의 값입니다. 표에 없는 달은 NaN 입니다. 0 이면 계산한 0 과 구분할 수 없습니다."""
        column = month - self.start
        if 0 <= column < self.values.shape[1]:
            return self.values[:, column]
        return np.full(len(self.values), math.nan)


def month_grid(table: Table, keys: Sequence[object]) -> MonthGrid:
    """컬럼이 달인 표에서 `keys` 에 맞는 격자를 읽습니다.

    시나리오 축은 격자 참조와 같은 규칙으로 정합니다(`uju.tables.grid.grid_ref`). 월 격자나 시나리오 축으로 읽을 수 없는
    표는 `ValueError` 이고, 맞는 행이 없으면 `KeyError` 입니다.
    """
    start = month_grid_start(table.name, table.col_names)
    keys = tuple(keys)
    levels = table.n_keys
    if len(keys) == levels:
        rows = [table.row_of(keys)]
    elif len(keys) != levels - 1:
        given = counted(len(keys), "key of the scenario read matches", "keys of the scenario read match")
        raise ValueError(
            f"{table.name}: the {given} neither the {levels} key levels of the table "
            f"({', '.join(table.key_names)}) nor the {levels - 1} without the scenario axis keys={keys}"
        )
    elif table.key_kinds[0] != KIND_INT:
        raise ValueError(
            f"{table.name}: the first key level ({table.key_names[0]}) is not an integer, so it cannot be read as "
            f"the scenario axis keys={keys}"
        )
    else:
        rows = [table.row_of((scenario, *keys)) for scenario in np.unique(table.keys[:, 0])]
    if MISSING in rows:
        raise KeyError(f"{table.name}: no row found to build the month grid from keys={keys}")
    return MonthGrid(table.numeric[rows], start)


# =============================================================================
# 전역 표
#
# 행이 변수이고 컬럼이 실행인 표입니다. 첫 키 레벨이 변수의 이름입니다.
# =============================================================================
def run_column(table: Table, run_id: int, pattern: str) -> int:
    """실행의 컬럼 번호입니다. 컬럼 이름은 `pattern`(`ModelSpec.run_column`)의 `{id}` 를 `run_id` 로 바꾼 것입니다.

    컬럼이 없으면 실행 입력과 표가 맞지 않는 것이므로 `KeyError` 입니다.
    """
    name = pattern.replace(RUN_ID_FIELD, str(int(run_id)))
    column = table.column(name)
    if column == MISSING:
        raise KeyError(
            f"{table.name}: no column {name!r} for run_id {int(run_id)} (uju_spec.run_column = {pattern!r}). "
            f"Available columns: {list(table.col_names)[:8]} …"
        )
    return column


def label_rows(table: Table) -> dict[str, int]:
    """변수의 이름마다 행입니다. 같은 이름이 여러 행에 있으면 첫 행입니다."""
    rows: dict[str, int] = {}
    for row in range(table.n_rows):
        rows.setdefault(table.text(row, -1), row)
    return rows


def labeled_value(table: Table, rows: Mapping[str, int], column: int, name: str, default: Any = RAISE) -> Any:
    """변수 하나의 값입니다. `rows` 는 :func:`label_rows` 입니다.

    한 컬럼에 문자와 수가 섞여 있으므로 `default` 의 자료형으로 읽습니다. 주지 않으면 수로 읽히지 않는 문자만 문자로
    읽습니다. 변수가 없으면 `default` 이고, 주지 않았으면 `KeyError` 입니다. 표의 문자가 접혀 있으므로 이름도 표의 키처럼 적고
    접어 찾습니다.
    """
    row = rows.get(fold_text(canonical_text(name)))
    if row is None:
        if default is RAISE:
            raise KeyError(f"{table.name}: no row named {name!r}; pass default= if it may be missing")
        return default
    cell = Cell(table, row, column)
    not_number = math.isnan(table.number(row, column)) and not table.is_blank(row, column)
    if isinstance(default, str) or (default is RAISE and not_number):
        text = cell.text().strip()
        # 문자와 수가 섞인 컬럼의 결측은 `nan` 이라는 문자로 읽힙니다.
        return "" if text.lower() == "nan" else text
    return cell.number()
