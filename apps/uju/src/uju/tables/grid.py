"""격자 참조를 만들고 읽습니다.

격자 참조는 이어 붙인 표 풀(`FlatTables`)의 월 격자 하나를 가리키는 정수 다섯입니다(`uju.tables.codes` 의 `REF_*`).
계약마다 한 번 만들어 두면 시간 루프는 `(시나리오, 달)` 로 원소 하나만 읽으므로 격자를 복사하지 않습니다. C 엔진은 같은
참조를 `uju_rt.h` 의 `uju_grid_cell` 로 읽습니다. 두 구현은 규칙과 예외가 같아야 합니다.

예외에는 문구와 정수만 담습니다. `uju.tables.messages.describe_error` 가 정수를 이름과 달로 바꿉니다.
"""

from __future__ import annotations

import math
from collections.abc import MutableSequence, Sequence

import numpy as np
from numpy.typing import NDArray

from ..markers import RAISE
from . import codes
from .codes import MISSING
from .flat import FlatTables
from .strings import StringPool
from .table import key_value


# =============================================================================
# 참조 만들기
# =============================================================================
def grid_ref[Out: NDArray | MutableSequence[int]](
    out: Out, tables: FlatTables, strings: StringPool, name: str, keys: Sequence[object], lanes: int
) -> Out:
    """표 `name` 의 격자를 가리키는 참조를 `out` 에 적고 `out` 을 반환합니다.

    키 수가 표의 키 레벨 수와 같으면 시나리오 축이 없는 표이고, 모든 시나리오가 같은 행을 읽습니다. 하나 적으면 첫
    레벨이 시나리오 축입니다. 시나리오 s 는 첫 레벨의 s 번째로 작은 값입니다.

    표나 행이 없거나 시나리오가 `lanes` 보다 적으면 읽을 수 없는 참조를 적습니다. 계산하지 않는 가지의 참조도 만들기
    때문에 예외는 참조를 읽을 때 냅니다. 월 격자가 아닌 표만 여기서 `ValueError` 를 냅니다.
    """
    out[:] = _reference(tables, strings, strings.get(name), keys, lanes)
    return out


def _reference(
    tables: FlatTables, strings: StringPool, name: int, keys: Sequence[object], lanes: int
) -> tuple[int, int, int, int, int]:
    # 풀을 만든 뒤에 사전에 들어온 이름은 `code_table` 에 없습니다.
    table = int(tables.code_table[name]) if 0 <= name < len(tables.code_table) else MISSING
    if table == MISSING:
        return codes.REF_TABLE_ABSENT, name, 0, 0, 0
    start = int(tables.month_start[table])
    if start == codes.NOT_MONTHS:
        raise ValueError(codes.NOT_MONTH_GRID, name)

    given, levels = len(keys), int(tables.n_keys[table])
    stride, count = 0, 1
    if given == levels - 1:
        stride, count = int(tables.sim_stride[table]), int(tables.sim_count[table])
        if stride < 0:
            return codes.REF_NOT_INTEGER if stride == codes.SIM_NONE else codes.REF_IRREGULAR, name, given, levels, 0
        keys = (tables.sim_first[table], *keys)
    elif given != levels:
        return codes.REF_KEY_COUNT, name, given, levels, 0
    row = _first_row(tables, strings, table, keys)
    if row == MISSING:
        return codes.REF_ROW_ABSENT, name, 0, 0, 0
    if 1 != count < lanes:
        return codes.REF_LANES_SHORT, name, count, lanes, 0
    n_cols = int(tables.n_cols[table])
    # 시나리오가 하나이면 모든 레인이 같은 행을 읽습니다.
    return int(tables.val_off[table]) + row * n_cols, stride * n_cols if count != 1 else 0, count, start, n_cols


def _first_row(tables: FlatTables, strings: StringPool, table: int, keys: Sequence[object]) -> int:
    """키가 모두 맞는 첫 행입니다. 없으면 `MISSING` 입니다."""
    n_rows, first_level = int(tables.n_rows[table]), int(tables.kind_off[table])
    low, high = 0, n_rows
    for level, key in enumerate(keys):
        value = key_value(strings, tables.key_kinds[first_level + level], key)
        start = int(tables.key_off[table]) + level * n_rows
        found = tables.sorted_keys[start + low : start + high]
        low, high = low + int(np.searchsorted(found, value)), low + int(np.searchsorted(found, value, side="right"))
        # `searchsorted` 는 NaN 끼리 같다고 봅니다.
        if low == high or math.isnan(value):
            return MISSING
    return int(tables.sorted_rows[tables.row_off[table] + low]) if n_rows else MISSING


# =============================================================================
# 참조 읽기
# =============================================================================
def grid_cell(numeric: NDArray[np.float64], ref: Sequence[int], scenario_id: int, month: int, default=RAISE) -> float:
    """참조가 가리키는 격자에서 `(시나리오, 달)` 의 값을 읽습니다. `numeric` 은 `FlatTables.numeric` 입니다.

    행이나 달이 없으면 `default` 이고, 주지 않았으면 `KeyError` 입니다. 그 밖에 읽을 수 없는 이유는 표나 실행 설정이
    틀린 것이라 `default` 가 있어도 예외를 냅니다. 빈칸과 문자도 `ValueError` 입니다. `numeric` 에서는 둘 다 NaN 이라
    구분할 수 없습니다.

    `scenario_id` 는 0부터 세는 번호입니다. 참조의 시나리오 수를 벗어나면 달과 `default` 가 무엇이든 `IndexError`
    입니다. 확인하지 않으면 풀에서 이웃한 다른 행이나 다른 표를 읽습니다. 시나리오가 하나인 참조는 간격이 0 이라
    어느 번호로 읽어도 같은 행입니다.
    """
    base, stride, count, start, n_cols = map(int, ref)
    column = month - start
    if base >= 0 and stride and not 0 <= scenario_id < count:
        raise IndexError(codes.GRID_SCENARIO_OUTSIDE, scenario_id, count)
    if base >= 0 and 0 <= column < n_cols:
        value = float(numeric[base + scenario_id * stride + column])
        if math.isnan(value):
            raise ValueError(codes.GRID_CELL_NOT_NUMBER, month, start)
        return value
    if base < 0 and base != codes.REF_ROW_ABSENT:
        raise _unreadable(base, int(ref[codes.REF_NAME]), int(ref[codes.REF_COUNT]), int(ref[codes.REF_LANES]))
    if default is not RAISE:
        return default
    if base == codes.REF_ROW_ABSENT:
        raise KeyError(codes.GRID_ROW_MISSING, int(ref[codes.REF_NAME]))
    raise KeyError(codes.GRID_MONTH_MISSING, month, start, n_cols)


def _unreadable(reason: int, name: int, count: int, wanted: int) -> Exception:
    """읽을 수 없는 참조의 예외입니다. `count` 와 `wanted` 는 참조의 `REF_COUNT` 와 `REF_LANES` 원소입니다."""
    match reason:
        case codes.REF_TABLE_ABSENT:
            return codes.TableMissingError(codes.TABLE_MISSING, name)
        case codes.REF_LANES_SHORT:
            return codes.LaneMismatchError(codes.LANE_MISMATCH, name, count, wanted)
        case codes.REF_KEY_COUNT:
            return ValueError(codes.SCENARIO_KEY_COUNT, name, count, wanted)
        case codes.REF_NOT_INTEGER:
            return ValueError(codes.SIM_NOT_INTEGER, name)
        case _:
            return ValueError(codes.SIM_NOT_REGULAR, name)
