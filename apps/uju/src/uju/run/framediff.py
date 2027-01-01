"""산출물 표 두 개를 셀마다 비교합니다. 비교하는 규칙은 :mod:`uju.run.compare` 가 정합니다."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd

from uju.plural import counted

if TYPE_CHECKING:
    from .compare import Rule

#: 결과에 적는 셀의 수입니다. 차이가 큰 것부터 적습니다.
WORST_LIMIT = 5

#: 값을 비교하지 못한 이유입니다. `--json` 의 `problem` 에 적습니다.
PROBLEM_MISSING = "missing"
PROBLEM_ROWS = "rows"
PROBLEM_COLUMNS = "columns"
PROBLEM_INDEX = "index"
PROBLEM_DTYPES = "dtypes"


@dataclass(frozen=True)
class Cell:
    """값이 다른 셀입니다. 한쪽만 NaN 이거나 기준이 0 이라 차이를 수로 나타낼 수 없으면 무한대입니다."""

    index: tuple[Any, ...]
    column: str
    a: Any
    b: Any
    abs_diff: float
    rel_diff: float
    outside: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "index": list(self.index),
            "column": self.column,
            "a": plain(self.a),
            "b": plain(self.b),
            "abs": plain(self.abs_diff),
            "rel": plain(self.rel_diff),
            "outside": self.outside,
        }


@dataclass(frozen=True)
class FrameComparison:
    """표 두 개를 비교한 결과입니다. `problem` 이 있으면 값을 비교하지 않았습니다."""

    problem: str | None = None
    detail: str = ""
    rows: int = 0
    columns: int = 0
    index_names: tuple[str | None, ...] = ()
    #: 두 값이 모두 유한한 셀의 가장 큰 차이입니다.
    max_abs: float = 0.0
    max_rel: float = 0.0
    #: 규칙을 벗어난 셀의 수입니다. 한쪽만 NaN 인 셀도 들어갑니다.
    cells_outside: int = 0
    nan_mismatches: int = 0
    worst: tuple[Cell, ...] = ()

    @property
    def passed(self) -> bool:
        return self.problem is None and self.cells_outside == 0

    def as_dict(self) -> dict[str, object]:
        return {
            "passed": self.passed,
            "problem": self.problem,
            "rows": self.rows,
            "columns": self.columns,
            "index_names": list(self.index_names),
            "max_abs": plain(self.max_abs),
            "max_rel": plain(self.max_rel),
            "cells_outside": self.cells_outside,
            "nan_mismatches": self.nan_mismatches,
            "worst": [cell.as_dict() for cell in self.worst],
        }


def compare_frames(a: pd.DataFrame, b: pd.DataFrame, rule: Rule) -> FrameComparison:
    """두 표를 규칙으로 비교합니다. 행 수, 컬럼, 인덱스가 다르면 값을 비교하지 않습니다."""
    shape = {"rows": len(a), "columns": len(a.columns), "index_names": tuple(a.index.names)}
    problem, detail = _shape_problem(a, b, rule)
    if problem is not None:
        return FrameComparison(problem, detail, **shape)

    max_abs = max_rel = 0.0
    cells_outside = nan_mismatches = 0
    ranked: list[tuple[tuple[bool, float, float], Cell]] = []
    for position, name in enumerate(a.columns):
        left, right = a.iloc[:, position].to_numpy(), b.iloc[:, position].to_numpy()
        diff = _compare_column(left, right, rule)
        max_abs = max(max_abs, diff.absolute[diff.finite].max(initial=0.0))
        max_rel = max(max_rel, diff.relative[diff.finite].max(initial=0.0))
        cells_outside += int(diff.outside.sum())
        nan_mismatches += diff.nan_mismatches
        for row in diff.worst_rows():
            cell = Cell(
                index=_index_values(a.index[row]),
                column=str(name),
                a=_python_value(left[row]),
                b=_python_value(right[row]),
                abs_diff=float(diff.absolute[row]),
                rel_diff=float(diff.relative[row]),
                outside=bool(diff.outside[row]),
            )
            ranked.append(((cell.outside, float(diff.excess[row]), cell.abs_diff), cell))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return FrameComparison(
        **shape,
        max_abs=float(max_abs),
        max_rel=float(max_rel),
        cells_outside=cells_outside,
        nan_mismatches=nan_mismatches,
        worst=tuple(cell for _rank, cell in ranked[:WORST_LIMIT]),
    )


def plain(value: Any) -> Any:
    """JSON 문서에 넣을 수 있는 값으로 바꿉니다. NaN 과 무한대는 `None` 이 됩니다."""
    value = _python_value(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if value is None or isinstance(value, bool | int | str):
        return value
    return None if pd.isna(value) else str(value)


def _python_value(value: Any) -> Any:
    return value.item() if isinstance(value, np.generic) else value


def _index_values(value: Any) -> tuple[Any, ...]:
    """인덱스의 한 행입니다. 인덱스가 여러 컬럼이면 값도 여럿입니다."""
    return tuple(plain(item) for item in (value if isinstance(value, tuple) else (value,)))


# =============================================================================
# 표의 모양
# =============================================================================
def _shape_problem(a: pd.DataFrame, b: pd.DataFrame, rule: Rule) -> tuple[str | None, str]:
    """두 표의 셀을 짝지을 수 없으면 `(이유, 설명)` 입니다. 자료형은 바이트까지 같아야 하는 규칙에서만 비교합니다."""
    if len(a) != len(b):
        return PROBLEM_ROWS, f"row counts differ: A {len(a)}, B {len(b)}"
    if list(a.columns) != list(b.columns):
        return PROBLEM_COLUMNS, f"columns differ: A {_names(a.columns)}, B {_names(b.columns)}"
    if list(a.index.names) != list(b.index.names):
        return PROBLEM_INDEX, f"index names differ: A {_names(a.index.names)}, B {_names(b.index.names)}"
    if not a.index.equals(b.index):
        return PROBLEM_INDEX, _index_detail(a.index, b.index)
    if rule.exact:
        dtypes = [
            f"{column} A {left}, B {right}"
            for column, left, right in zip(a.columns, a.dtypes, b.dtypes)
            if left != right
        ]
        if dtypes:
            return PROBLEM_DTYPES, "dtypes differ: " + ", ".join(dtypes[:WORST_LIMIT])
    return None, ""


def _names(values: Any) -> str:
    items = [str(value) for value in values]
    shown = ", ".join(items[:8]) + (f", … ({len(items)})" if len(items) > 8 else "")
    return f"[{shown}]"


def _index_detail(left: pd.Index, right: pd.Index) -> str:
    """인덱스가 처음 다른 행을 설명합니다. 다른 행이 없으면 자료형만 다른 것입니다."""
    a, b = left.to_frame(index=False), right.to_frame(index=False)
    differing = np.flatnonzero(~(a.eq(b) | (a.isna() & b.isna())).all(axis=1))
    if not differing.size:
        return f"index dtypes differ: A {left.dtype}, B {right.dtype}"
    row = differing[0]
    return (
        f"indexes differ: first at row {row}: A {_index_values(left[row])}, B {_index_values(right[row])} "
        f"({counted(len(differing), 'row differs', 'rows differ')})"
    )


# =============================================================================
# 컬럼의 값
# =============================================================================
@dataclass(frozen=True)
class _ColumnDiff:
    """컬럼 하나를 비교한 결과입니다. 배열은 모두 행마다 값 하나입니다."""

    differs: np.ndarray
    #: 규칙을 벗어났는지입니다.
    outside: np.ndarray
    #: `|A - B|` 와 `|A - B| / |B|` 입니다. 같은 셀은 0, 수로 나타낼 수 없는 차이는 무한대입니다.
    absolute: np.ndarray
    relative: np.ndarray
    #: 절대 차이를 허용오차로 나눈 값입니다. 차이가 큰 셀을 고를 때 씁니다.
    excess: np.ndarray
    #: 두 값이 모두 유한한지입니다.
    finite: np.ndarray
    nan_mismatches: int

    def worst_rows(self) -> np.ndarray:
        """값이 다른 행을 차이가 큰 것부터 최대 :data:`WORST_LIMIT` 개 고릅니다."""
        rows = np.flatnonzero(self.differs)
        order = np.lexsort((self.absolute[rows], self.excess[rows], self.outside[rows]))
        return rows[order[::-1][:WORST_LIMIT]]


def _compare_column(left: np.ndarray, right: np.ndarray, rule: Rule) -> _ColumnDiff:
    if left.dtype.kind not in "biuf" or right.dtype.kind not in "biuf":
        return _compare_text(left, right)
    a, b = left.astype(np.float64, copy=False), right.astype(np.float64, copy=False)
    a_nan, b_nan = np.isnan(a), np.isnan(b)
    if rule.exact and left.dtype.kind == "f":
        # 부동소수는 비트로 비교합니다. `0.0` 과 `-0.0` 도 다릅니다.
        equal = _bits(left) == _bits(right)
    else:
        equal = left == right
    differs = ~(equal | (a_nan & b_nan))
    finite = np.isfinite(a) & np.isfinite(b)
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        absolute = np.where(differs, np.where(finite, np.abs(a - b), np.inf), 0.0)
        tolerance = rule.atol + rule.rtol * np.abs(b)
        # 한쪽만 NaN 이거나 무한대인 셀은 허용오차가 아무리 커도 규칙을 벗어난 것입니다.
        outside = differs if rule.exact else differs & (~finite | (absolute > tolerance))
        relative, excess = _ratio(absolute, np.abs(b)), _ratio(absolute, tolerance)
    return _ColumnDiff(differs, outside, absolute, relative, excess, finite, int((a_nan ^ b_nan).sum()))


def _compare_text(left: np.ndarray, right: np.ndarray) -> _ColumnDiff:
    """수가 아닌 컬럼을 비교합니다. 규칙과 관계없이 값이 같아야 합니다."""
    differs = ~(np.asarray(left == right, dtype=bool) | (pd.isna(left) & pd.isna(right)))
    distance = np.where(differs, np.inf, 0.0)
    return _ColumnDiff(differs, differs, distance, distance, distance, np.zeros(len(left), dtype=bool), 0)


def _ratio(difference: np.ndarray, base: np.ndarray) -> np.ndarray:
    """차이를 기준으로 나눕니다. 차이가 0 이면 0 이고, 기준이 0 이거나 무한대라 나눌 수 없으면 무한대입니다."""
    ratio = np.where(difference == 0.0, 0.0, difference / base)
    return np.where(np.isnan(ratio), np.inf, ratio)


def _bits(values: np.ndarray) -> np.ndarray:
    """부동소수 배열의 비트를 같은 크기의 정수로 읽습니다."""
    return np.ascontiguousarray(values).view(f"u{values.itemsize}")
