"""메모리에 읽은 표 하나입니다.

키 행렬과 값 행렬을 갖고, 키와 이름으로 행과 컬럼을 찾습니다. 찾지 못했을 때 무엇을 할지, 빈칸을 0 으로 읽을지는 표를
읽는 쪽(`uju.tables.reader`)이 정합니다.
"""

from __future__ import annotations

import functools
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import NamedTuple

import numpy as np
from numpy.typing import NDArray

from .codes import KIND_INT, KIND_TEXT, MISSING, NOT_MONTHS, SIM_IRREGULAR, SIM_NONE
from .strings import NameIndex, StringPool, canonical_text


class ScenarioAxis(NamedTuple):
    """첫 키 레벨을 시나리오 축으로 읽을 때의 행 배치입니다.

    나머지 키가 같은 행은 첫 시나리오의 행에서 `stride` 씩 떨어져 있습니다. 그래서 행을 한 번만 찾으면 모든 시나리오의
    행을 압니다. 읽을 수 없는 표는 `stride` 가 `SIM_NONE` 이나 `SIM_IRREGULAR` 입니다.
    """

    stride: int
    count: int
    #: 첫 시나리오의 번호입니다.
    first: float


@dataclass(eq=False, repr=False)
class Table:
    """표 하나입니다. 행 번호는 파일에 적힌 순서입니다.

    컬럼 번호가 음수면 키 레벨입니다. 첫 키 레벨이 -1, 다음이 -2 입니다.
    """

    name: str
    strings: StringPool
    key_names: tuple[str, ...]
    #: 키 레벨과 값 컬럼마다의 `KIND_TEXT`, `KIND_INT`, `KIND_FLOAT` 입니다.
    key_kinds: tuple[int, ...]
    #: 모양이 (행, 키 레벨)인 키입니다. 문자 레벨은 문자의 코드입니다.
    keys: NDArray[np.float64]
    col_names: tuple[str, ...]
    col_kinds: tuple[int, ...]
    #: 모양이 (행, 값 컬럼)인 수입니다. 빈칸과 수로 읽을 수 없는 문자는 NaN 입니다.
    numeric: NDArray[np.float64]
    #: 같은 모양의 문자의 코드와 빈칸 표시입니다. 수 컬럼의 코드는 `MISSING` 입니다. 문자 컬럼이 없으면 `None` 입니다.
    texts: NDArray[np.int32] | None
    blank: NDArray[np.bool_] | None

    def __repr__(self) -> str:
        return f"<Table {self.name!r} rows {self.n_rows} keys {self.n_keys} columns {self.n_cols}>"

    @property
    def n_rows(self) -> int:
        return len(self.keys)

    @property
    def n_keys(self) -> int:
        return len(self.key_names)

    @property
    def n_cols(self) -> int:
        return len(self.col_names)

    # =========================================================================
    # 행과 컬럼 찾기
    # =========================================================================
    def column(self, name: object) -> int:
        """값 컬럼의 번호입니다. 대소문자를 가리지 않습니다. 없으면 `MISSING` 입니다."""
        found = self._columns.get(canonical_text(name))
        return MISSING if found is None else found

    def level_or_column(self, name: object) -> int:
        """키 레벨이나 값 컬럼의 번호입니다. 이름이 같으면 키 레벨입니다. 없으면 `MISSING` 입니다.

        첫 키 레벨의 번호는 `MISSING` 과 같은 -1 입니다. 그래서 행 번호로 읽는 조회(`table_cell`)는 첫 키 레벨을 찾지
        못한 것으로 봅니다.
        """
        found = self._levels_and_columns.get(canonical_text(name))
        return MISSING if found is None else found

    @functools.cached_property
    def _columns(self) -> NameIndex[int]:
        return NameIndex((label, column) for column, label in enumerate(self.col_names))

    @functools.cached_property
    def _levels_and_columns(self) -> NameIndex[int]:
        levels = [(label, -level - 1) for level, label in enumerate(self.key_names)]
        return NameIndex(levels + [(label, column) for column, label in enumerate(self.col_names)])

    def row_of(self, keys: Sequence[object]) -> int:
        """키가 모두 맞는 행입니다. 같은 키가 여러 행에 있으면 첫 행입니다. 없으면 `MISSING` 입니다."""
        if len(keys) != self.n_keys:
            return MISSING
        wanted = tuple(key_value(self.strings, kind, key) for kind, key in zip(self.key_kinds, keys))
        return self._rows.get(wanted, MISSING)

    @functools.cached_property
    def _rows(self) -> dict[tuple[float, ...], int]:
        """키 → 첫 행입니다. 행 번호와 월 격자로만 읽는 표는 쓰지 않으므로 처음 찾을 때 만듭니다."""
        rows: dict[tuple[float, ...], int] = {}
        for row, key in enumerate(map(tuple, self.keys.tolist())):
            rows.setdefault(key, row)
        return rows

    # =========================================================================
    # 원소 읽기
    # =========================================================================
    def number(self, row: int, column: int) -> float:
        """수로 읽은 값입니다. 빈칸이거나 수로 읽을 수 없는 문자면 NaN 입니다."""
        if column >= 0:
            return float(self.numeric[row, column])
        level = -column - 1
        return math.nan if self.key_kinds[level] == KIND_TEXT else float(self.keys[row, level])

    def text(self, row: int, column: int) -> str:
        """문자로 읽은 값입니다. 정수 컬럼의 수는 소수점 없이 적습니다.

        이 문자열로 다른 표를 찾는 모델이 있어, `'3'` 을 `'3.0'` 으로 적으면 그 표를 찾지 못합니다.
        """
        if column >= 0:
            kind = self.col_kinds[column]
            value = (self.texts if kind == KIND_TEXT else self.numeric)[row, column]
        else:
            level = -column - 1
            kind, value = self.key_kinds[level], self.keys[row, level]
        if kind == KIND_TEXT:
            return self.strings.text(int(value))
        return str(int(value)) if kind == KIND_INT else str(value)

    def is_blank(self, row: int, column: int) -> bool:
        """빈칸인지 확인합니다. 키는 빈칸으로 보지 않습니다."""
        if column < 0:
            return False
        return bool(np.isnan(self.numeric[row, column]) if self.blank is None else self.blank[row, column])

    # =========================================================================
    # 표 풀을 만들 때 쓰는 사실
    # =========================================================================
    @functools.cached_property
    def sorted_rows(self) -> NDArray[np.int64]:
        """키의 사전순으로 정렬한 행 번호입니다. 키가 같은 행은 파일의 순서입니다."""
        return _sorted_rows(self.keys)

    @functools.cached_property
    def sorted_keys(self) -> NDArray[np.float64]:
        """`sorted_rows` 의 순서로 늘어놓은 키입니다."""
        return self.keys[self.sorted_rows]

    @property
    def duplicate_keys(self) -> int:
        """앞에 같은 키가 있는 행의 수입니다. 키가 없는 표는 0 입니다."""
        if not self.n_keys:
            return 0
        return int(np.count_nonzero(_same_as_previous(self.sorted_keys)))

    @property
    def month_start(self) -> int:
        """월 격자의 첫 달입니다. 컬럼이 연속된 달이 아니면 `NOT_MONTHS` 입니다."""
        try:
            return month_grid_start(self.name, self.col_names)
        except ValueError:
            return NOT_MONTHS

    @property
    def scenario_axis(self) -> ScenarioAxis:
        """첫 키 레벨을 시나리오 축으로 읽을 때의 행 배치입니다."""
        if not self.n_keys or self.key_kinds[0] != KIND_INT:
            return ScenarioAxis(SIM_NONE, 1, math.nan)
        return _scenario_axis(self.keys)


def key_value(strings: StringPool, kind: int, key: object) -> float:
    """조회하는 키를 키 행렬의 값으로 바꿉니다. 맞을 수 없는 키는 NaN 이고, NaN 은 어느 행의 키와도 같지 않습니다.

    수로 문자 레벨을 찾거나 문자(`"99"`)로 수 레벨을 찾아도, 표기나 값이 같으면 맞습니다.
    """
    if kind == KIND_TEXT:
        code = strings.get(canonical_text(key))
        return math.nan if code == MISSING else float(code)
    try:
        return float(key)
    except (TypeError, ValueError):
        return math.nan


def _sorted_rows(keys: NDArray[np.float64]) -> NDArray[np.int64]:
    if not keys.shape[1]:
        return np.arange(len(keys), dtype=np.int64)
    # `lexsort` 는 마지막 키를 먼저 비교합니다.
    return np.lexsort(keys.T[::-1]).astype(np.int64, copy=False)


def _same_as_previous(rows: NDArray[np.float64]) -> NDArray[np.bool_]:
    """둘째 행부터 앞 행과 같은지입니다. NaN 이 있는 행은 어느 행과도 같지 않습니다."""
    return np.all(rows[1:] == rows[:-1], axis=1)


def _scenario_axis(keys: NDArray[np.float64]) -> ScenarioAxis:
    scenarios = np.unique(keys[:, 0])
    count = scenarios.size
    if not count:
        return ScenarioAxis(0, 0, math.nan)
    first = float(scenarios[0])
    irregular = ScenarioAxis(SIM_IRREGULAR, count, first)
    if len(keys) % count:
        return irregular
    others = keys[:, 1:]
    order = _sorted_rows(others)
    # 나머지 키마다 행이 `count` 개씩 있어야 합니다.
    group_ends = np.flatnonzero(~_same_as_previous(others[order])) + 1
    if not np.array_equal(group_ends, np.arange(count, len(keys), count)):
        return irregular
    groups = order.reshape(-1, count)
    steps = np.unique(np.diff(groups, axis=1))
    if steps.size > 1 or not (keys[groups, 0] == scenarios).all():
        return irregular
    return ScenarioAxis(int(steps[0]) if steps.size else 0, count, first)


def month_grid_start(name: str, columns: Sequence[str]) -> int:
    """월 격자의 첫 달을 `연 * 12 + 월` 로 반환합니다.

    월 격자는 달의 뺄셈으로 컬럼을 찾습니다. 컬럼 이름이 `YYYYMM` 이고 한 달씩 이어지지 않으면 `ValueError` 입니다.
    """
    months = []
    for label in columns:
        text = label.strip()
        if len(text) != 6 or not text.isdigit() or not 1 <= int(text[4:]) <= 12:
            raise ValueError(
                f"{name}: the columns are not YYYYMM months, so it cannot be read as a month grid ({label!r})."
            )
        months.append(int(text[:4]) * 12 + int(text[4:]))
    if not months:
        raise ValueError(f"{name}: no columns.")
    if months != list(range(months[0], months[0] + len(months))):
        raise ValueError(
            f"{name}: the columns are not consecutive months, so a column position cannot be found by subtraction."
        )
    return months[0]
