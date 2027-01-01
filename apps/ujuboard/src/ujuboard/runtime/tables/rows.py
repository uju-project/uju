"""표의 행을 거르고 정렬합니다."""

from __future__ import annotations

import operator
import re
from collections.abc import Mapping
from typing import NamedTuple

import numpy as np
import pandas as pd

from ...errors import BoardError
from .cells import ColumnKind, TableData, cell, kind_of

#: 화면이 열을 가리키는 이름입니다. `k0` 은 첫 키 열이고 `v2` 는 셋째 값 열입니다.
_COLUMN_ID = re.compile(r"(?P<part>[kv])(?P<number>\d+)")

#: 숫자 열을 거르는 비교 기호입니다. 두 글자 기호를 먼저 찾습니다.
_COMPARISONS = {
    ">=": operator.ge,
    "<=": operator.le,
    "!=": operator.ne,
    ">": operator.gt,
    "<": operator.lt,
    "=": operator.eq,
}


class _Column(NamedTuple):
    title: str
    kind: ColumnKind
    values: pd.Series

    @property
    def is_numeric(self) -> bool:
        return self.kind in ("integer", "number")

    def comparable(self) -> pd.Series:
        """비교할 수 있는 값입니다. 숫자 열은 실수이고 나머지는 글자입니다. 빈칸은 비교하지 못하는 값입니다."""
        if self.is_numeric:
            return pd.to_numeric(self.values, errors="coerce").astype(float)
        shown = (cell(value) for value in self.values)
        return pd.Series([None if value is None else str(value) for value in shown], dtype=object)


def select_rows(table: TableData, filters: Mapping[str, str], sort: str | None) -> np.ndarray:
    """조건에 맞는 행의 번호를 정렬한 순서로 반환합니다.

    `filters` 는 열마다의 조건이고, `sort` 는 정렬할 열입니다. 앞에 `-` 가 있으면 내림차순입니다. 빈칸은 맨 뒤입니다.
    """
    rows = np.arange(len(table.frame))
    for ident, condition in filters.items():
        if condition.strip():
            rows = rows[_matches(_column(table, ident, rows), condition.strip())]
    if sort:
        values = _column(table, sort.removeprefix("-"), rows).comparable()
        rows = rows[values.sort_values(ascending=not sort.startswith("-"), kind="stable").index]
    return rows


def _column(table: TableData, ident: str, rows: np.ndarray) -> _Column:
    """열의 이름과 종류, `rows` 행의 값입니다."""
    if match := _COLUMN_ID.fullmatch(ident):
        number = int(match["number"])
        if match["part"] == "k" and number < len(table.keys):
            level = table.frame.index.get_level_values(number)
            return _Column(table.keys[number], kind_of(level.dtype), pd.Series(level[rows]))
        if match["part"] == "v" and number < len(table.kinds):
            values = table.frame.iloc[rows, number].reset_index(drop=True)
            return _Column(str(table.frame.columns[number]), table.kinds[number], values)
    raise BoardError(f"Unknown column to filter or sort: {ident!r}")


def _matches(column: _Column, condition: str) -> np.ndarray:
    """조건에 맞는지를 행마다 확인합니다.

    숫자 열의 조건은 `1..5`(양 끝을 포함하고 한쪽을 비울 수 있음), `>=3`, `!=3`, `3` 같은 것입니다. 글자 열은 그 글자가
    있는 값을 찾고, `=` 로 시작하면 같은 값을 찾습니다. 대소문자는 구별하지 않습니다.
    """
    values = column.comparable()
    if not column.is_numeric:
        texts = values.fillna("").str.casefold()
        if condition.startswith("="):
            found = texts == condition[1:].casefold()
        else:
            found = texts.str.contains(condition.casefold(), regex=False)
        return found.to_numpy(dtype=bool)

    def bound(text: str, missing: float | None = None) -> float:
        if missing is not None and not text.strip():
            return missing
        try:
            return float(text.strip().replace(",", ""))
        except ValueError:
            raise BoardError(
                f"Unknown filter for column {column.title}: {condition!r}. Examples: 1..5, >=3, !=0"
            ) from None

    low, is_range, high = condition.partition("..")
    if is_range:
        return values.between(bound(low, -np.inf), bound(high, np.inf)).to_numpy()
    sign = next((sign for sign in _COMPARISONS if condition.startswith(sign)), "=")
    return _COMPARISONS[sign](values, bound(condition.removeprefix(sign))).to_numpy()
