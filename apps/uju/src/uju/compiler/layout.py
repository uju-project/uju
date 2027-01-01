"""값을 메모리에 두는 배치입니다.

스칼라는 모두 8바이트이고 종류는 한 글자로 적습니다. `f` 는 실수(`double`), `i` 는 정수, `b` 는 bool, `s` 는 문자
코드이고 뒤의 셋은 `int64_t` 입니다. 배열은 C 순서로 두고 Record 는 필드를 선언 순서로 이어서 둡니다. 레인 값은
스칼라마다 시나리오 `W` 개를 이어서 두므로 `W × 8` 바이트를 씁니다.

호스트가 넘기는 Record 는 배치가 다릅니다. 파이썬 경로가 만든 numpy 구조체의 바이트를 그대로 읽으므로 필드의 위치는 그
dtype 의 오프셋입니다. 문자 필드는 커널이 읽는 것만 호스트가 코드로 바꿔 따로 넘깁니다.

모델이 `lane_axis()` 로 받은 차원은 빌드할 때의 시나리오 수입니다. 빌드가 그 수를 기록하고, 실행기는 이번 실행의
시나리오 수와 같은지 확인합니다.
"""

from __future__ import annotations

import dataclasses
import functools
import math

import numpy as np

from ..definitions import ParsedReturnType

#: numpy 자료형의 종류마다의 스칼라 종류입니다.
_DTYPE_KINDS = {"f": "f", "i": "i", "u": "i", "b": "b", "U": "s", "S": "s", "O": "s"}
#: 추론한 타입(:class:`uju.ir.infer.InferredType`)마다의 스칼라 종류입니다. 배열과 Record 는 없습니다.
INFERRED_KINDS = {"float": "f", "int": "i", "bool": "b", "str": "s"}


@dataclasses.dataclass(frozen=True)
class Field:
    """Record 의 필드 하나입니다."""

    name: str
    kind: str
    #: 배열 필드의 모양입니다. 스칼라 필드는 비어 있습니다.
    shape: tuple[int, ...]
    #: 필드 앞에 있는 스칼라의 수입니다.
    leaf: int
    #: 호스트의 Record 에서 필드의 바이트 위치입니다.
    host_offset: int

    @property
    def leaves(self) -> int:
        """필드가 담는 스칼라의 수입니다."""
        return math.prod(self.shape)


@dataclasses.dataclass(frozen=True)
class RecordLayout:
    """Record 클래스 하나의 배치입니다."""

    cls: type
    fields: tuple[Field, ...]
    #: 필드가 담는 스칼라의 수입니다.
    leaves: int
    #: 호스트의 Record 가 쓰는 바이트 수입니다.
    host_size: int

    @property
    def name(self) -> str:
        return self.cls.__name__

    def field(self, name: str) -> Field:
        for field in self.fields:
            if field.name == name:
                return field
        raise KeyError(f"{self.name} has no field {name}")


@functools.cache
def record_layout(cls: type) -> RecordLayout:
    """Record 클래스의 배치입니다."""
    fields: list[Field] = []
    leaves = 0
    for name, (dtype, dims) in cls._field_info.items():
        shape = tuple(int(n) for n in dims)
        fields.append(Field(name, _dtype_kind(dtype), shape, leaves, cls._dtype.fields[name][1]))
        leaves += fields[-1].leaves
    return RecordLayout(cls, tuple(fields), leaves, cls._dtype.itemsize)


@dataclasses.dataclass(frozen=True)
class ValueShape:
    """정의가 돌려주는 값의 모양입니다."""

    #: 스칼라의 종류이거나 `array`, `record` 입니다.
    kind: str
    #: 배열의 원소 종류입니다.
    item: str = ""
    shape: tuple[int, ...] = ()
    record: RecordLayout | None = None

    @property
    def leaves(self) -> int:
        """값이 담는 스칼라의 수입니다."""
        return math.prod(self.shape) if self.record is None else self.record.leaves

    @property
    def scalar(self) -> bool:
        return self.kind not in ("array", "record")


def value_shape(returns: ParsedReturnType | None) -> ValueShape:
    """반환 어노테이션이 정하는 모양입니다."""
    if returns is None:
        raise ValueError("a definition without a return annotation cannot be in a kernel")
    if returns.is_record:
        return ValueShape("record", record=record_layout(returns.record_cls))
    kind = _dtype_kind(returns.dtype)
    shape = tuple(int(n) for n in returns.shape)
    return ValueShape("array", item=kind, shape=shape) if shape else ValueShape(kind)


def _dtype_kind(dtype: np.dtype) -> str:
    kind = _DTYPE_KINDS.get(np.dtype(dtype).kind)
    if kind is None:
        raise ValueError(f"The kernel cannot handle this dtype: {dtype}")
    return kind


def align(offset: int, to: int = 64) -> int:
    """`offset` 이상인 첫 `to` 의 배수입니다."""
    return (offset + to - 1) // to * to
