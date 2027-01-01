"""계산한 값을 CSV 로 씁니다.

값 하나가 한 행이고 열은 `variable`, `field`, `t`, `index`, `value` 입니다. 배열의 `index` 는 축마다의 번호를 `|` 로
이은 것입니다. 해당하지 않는 열은 비웁니다.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

import numpy as np

from .computed import Computed

_HEADER = ("variable", "field", "t", "index", "value")


def write_values_csv(path: Path, computed: Computed, names: Iterable[str] | None = None) -> int:
    """변수들의 값을 쓰고 행 수를 반환합니다. `names` 를 생략하면 계산한 변수를 이름 순으로 씁니다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(_HEADER)
        for name in sorted(computed.result.dtype.names) if names is None else names:
            for row in _rows(computed, name):
                writer.writerow(row)
                count += 1
    return count


def _rows(computed: Computed, name: str) -> Iterator[tuple[Any, ...]]:
    has_time = name in computed.time_methods
    for field in computed.field_names(name) or [None]:
        values = computed.values(name, field)
        for position, value in zip(np.ndindex(values.shape), values.reshape(-1).tolist(), strict=True):
            time, index = (position[0], position[1:]) if has_time else ("", position)
            yield name, field or "", time, "|".join(map(str, index)), value
