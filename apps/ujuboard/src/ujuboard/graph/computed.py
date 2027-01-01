"""모델을 계산한 결과에서 변수와 Record 필드의 값을 배열로 꺼냅니다."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import numpy as np

from uju.definitions import DefinitionKind

from .dtypes import dtype_label


@dataclass(frozen=True)
class Computed:
    """계산 결과(`Uju.compute` 의 0차원 recarray)와 시간 의존 변수의 이름입니다.

    시간 의존 변수의 배열은 첫 축이 시간입니다. Record 안의 Record 는 필드 이름을 점으로 이어 `바깥.안` 으로 읽습니다.
    """

    result: np.recarray
    time_methods: frozenset[str]

    @classmethod
    def of(cls, result: np.recarray, analyzer: Any) -> Computed:
        kinds = analyzer.attributes.items()
        return cls(result, frozenset(name for name, info in kinds if info.kind is DefinitionKind.TIME_METHOD))

    def __contains__(self, name: str) -> bool:
        return name in (self.result.dtype.names or ())

    def values(self, name: str, field: str | None = None) -> np.ndarray:
        values = np.asarray(self.result[name])
        for part in field.split(".") if field else ():
            values = values[part]
        return values

    def field_names(self, name: str) -> list[str]:
        """Record 변수의 필드 이름입니다. Record 가 아니면 비어 있습니다."""
        dtype = self.values(name).dtype
        return list(_leaf_names(dtype)) if dtype.names else []

    def shape(self, name: str, field: str | None = None) -> tuple[int, ...]:
        """시간 축을 뺀 모양입니다."""
        shape = self.values(name, field).shape
        return shape[1:] if name in self.time_methods else shape

    def is_series(self, name: str) -> bool:
        """시점마다 값이 하나인 변수인지 판정합니다. Record 는 아닙니다."""
        return name in self.time_methods and not self.shape(name) and not self.field_names(name)

    def fields(self, name: str) -> list[dict]:
        """Record 변수의 필드 목록입니다. 필드 선택 상자가 씁니다."""
        return [
            {
                "name": field,
                "data_kind": "array" if self.shape(name, field) else "scalar",
                "dtype": dtype_label(self.values(name, field).dtype),
                "shape": list(self.shape(name, field)) or None,
            }
            for field in self.field_names(name)
        ]


def _leaf_names(dtype: np.dtype, prefix: str = "") -> Iterator[str]:
    for name in dtype.names or ():
        inner = dtype[name].base
        if inner.names is None:
            yield prefix + name
        else:
            yield from _leaf_names(inner, f"{prefix}{name}.")
