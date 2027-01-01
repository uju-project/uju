"""계산한 변수나 Record 필드의 값을 화면이 그리는 문서로 바꿉니다.

문서의 `kind` 가 화면의 모양을 정합니다.

- `scalar`: 값 하나입니다. `value`, `dtype`, `integer` 가 있습니다.
- `timeseries`: 시점마다의 값입니다. 차트의 계열(`series`)과, 시점마다 한 행인 표(`table`)가 있습니다. 문자 값은 표에만
  있습니다.
- `table`: 표 하나입니다. `transpose` 가 참이면 한 행의 표를 필드마다 한 줄로 보입니다.

배열에는 축을 고르는 `axes` 가 있습니다. 시간 축은 넣지 않습니다. 무한대와 NaN 은 `null` 로 보냅니다.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from typing import Any

import numpy as np

from .computed import Computed
from .dtypes import dtype_label

#: 한 번에 보내는 표의 행 수입니다. 화면은 「전체 복사」를 누를 때만 전부 받습니다.
DEFAULT_MAX_ROWS = 5_000

#: 시간 의존 배열의 원소마다 열을 하나씩 두는 상한입니다. 원소가 더 많으면 원소마다 한 행인 표로 보냅니다.
_MAX_COLUMNS = 400

#: 표의 열입니다. 이름과 값입니다.
_Column = tuple[str, np.ndarray]


def value_document(
    computed: Computed,
    name: str,
    *,
    field: str | None = None,
    picked: Sequence[int | None] = (),
    neighbors: Iterable[str] = (),
    max_rows: int | None = DEFAULT_MAX_ROWS,
) -> dict[str, Any]:
    """변수나 그 Record 필드의 문서입니다.

    필드를 고르지 않은 Record 는 스칼라 필드들을 함께 보입니다. 스칼라 필드가 없으면 첫 필드를 보입니다. `picked` 는
    축마다 고른 번호이고, `None` 이거나 생략한 축은 전부 보입니다. `neighbors` 는 시계열의 표에 함께 넣을 변수입니다.
    """
    fields = computed.field_names(name)
    if fields and field is None:
        scalars = [(item, computed.values(name, item)) for item in fields if not computed.shape(name, item)]
        if scalars and name in computed.time_methods:
            return {"name": name, **_timeseries(scalars, scalars, max_rows)}
        if scalars:
            row = [(item, values.reshape(1)) for item, values in scalars]
            return {"name": name, "kind": "table", "transpose": True, "table": _table(row, max_rows)}
        field = fields[0]
    label = f"{name}.{field}" if field else name
    values = computed.values(name, field)
    if name not in computed.time_methods:
        body = _array(values, picked, max_rows) if values.ndim else _scalar(values)
    elif values.ndim == 1:
        chart = [(label, values)]
        others = [(other, computed.values(other)) for other in neighbors if other in computed]
        body = _timeseries(chart, chart + [item for item in others if computed.is_series(item[0])], max_rows)
    else:
        body = _time_array(values, picked, max_rows)
    return {"name": label, **body}


# =============================================================================
# 값의 모양마다의 문서
# =============================================================================
def _scalar(values: np.ndarray) -> dict[str, Any]:
    return {
        "kind": "scalar",
        "dtype": dtype_label(values.dtype),
        "value": _plain(values.reshape(1))[0],
        "integer": _is_integer(values),
    }


def _timeseries(chart: list[_Column], columns: list[_Column], max_rows: int | None) -> dict[str, Any]:
    """차트에는 `chart` 의 수치 열만, 표에는 `columns` 를 모두 넣습니다."""
    times = np.arange(len(columns[0][1]))
    return {
        "kind": "timeseries",
        "x": times.tolist(),
        "series": [
            {"name": name, "values": _plain(values), "integer": _is_integer(values)}
            for name, values in chart
            if values.dtype.kind in "bif"
        ],
        "table": _table([("t", times), *columns], max_rows),
    }


def _time_array(values: np.ndarray, picked: Sequence[int | None], max_rows: int | None) -> dict[str, Any]:
    """시간 의존 배열입니다. 고르지 않은 축의 원소마다 열을 하나씩 둡니다."""
    axes = _picked_axes(values.shape[1:], picked)
    shown = values[(slice(None), *_selection(axes))]
    if math.prod(shown.shape[1:]) > _MAX_COLUMNS:
        table = _long_table(values, [None, *(axis["index"] for axis in axes)], max_rows)
        table["columns"][0]["name"] = "t"
        return {"kind": "table", "table": table, "axes": axes}
    columns = [
        (", ".join(map(str, position)) or "value", shown[(slice(None), *position)])
        for position in np.ndindex(shown.shape[1:])
    ]
    return {**_timeseries(columns, columns, max_rows), "axes": axes}


def _array(values: np.ndarray, picked: Sequence[int | None], max_rows: int | None) -> dict[str, Any]:
    axes = _picked_axes(values.shape, picked)
    return {"kind": "table", "table": _long_table(values, [axis["index"] for axis in axes], max_rows), "axes": axes}


# =============================================================================
# 축과 표
# =============================================================================
def _picked_axes(shape: tuple[int, ...], picked: Sequence[int | None]) -> list[dict[str, int | None]]:
    """축마다의 크기와 고른 번호입니다. 범위를 벗어난 번호는 가장 가까운 번호로 바꿉니다."""
    given = [*picked, *[None] * len(shape)]
    return [
        {"size": size, "index": None if index is None else max(0, min(index, size - 1))}
        for size, index in zip(shape, given, strict=False)
    ]


def _selection(axes: list[dict[str, int | None]]) -> tuple[slice | int, ...]:
    return tuple(slice(None) if axis["index"] is None else axis["index"] for axis in axes)


def _long_table(values: np.ndarray, picked: list[int | None], max_rows: int | None) -> dict[str, Any]:
    """배열의 원소마다 한 행인 표입니다. 축마다 번호 열이 있고 마지막 열이 값입니다."""
    chosen = values[tuple(slice(None) if index is None else index for index in picked)]
    count = chosen.size if max_rows is None else min(chosen.size, max_rows)
    free = iter(np.unravel_index(np.arange(count), chosen.shape) if chosen.ndim else ())
    numbers = [np.full(count, index) if index is not None else next(free) for index in picked]
    columns = [(f"dim_{axis}", column) for axis, column in enumerate(numbers)]
    return {**_table([*columns, ("value", chosen.reshape(-1)[:count])], None), "total": chosen.size}


def _table(columns: list[_Column], max_rows: int | None) -> dict[str, Any]:
    """같은 길이의 열들을 표로 만듭니다. `total` 은 자르기 전의 행 수입니다."""
    return {
        "columns": [{"name": name, "integer": _is_integer(values)} for name, values in columns],
        "rows": list(zip(*(_plain(values[:max_rows]) for _name, values in columns), strict=True)),
        "total": len(columns[0][1]),
    }


def _is_integer(values: np.ndarray) -> bool:
    return values.dtype.kind == "i"


def _plain(values: np.ndarray) -> list:
    """JSON 으로 적을 수 있는 값의 목록으로 바꿉니다."""
    if values.dtype.kind == "f":
        return [value if math.isfinite(value) else None for value in values.tolist()]
    return values.tolist()
