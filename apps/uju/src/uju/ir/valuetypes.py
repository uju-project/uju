"""값의 타입과, 타입을 합치고 계산하는 규칙입니다. 타입 추론(:mod:`uju.ir.infer`)이 씁니다."""

from __future__ import annotations

import dataclasses
import enum
import functools
import typing
from collections.abc import Iterable
from typing import Any

import numpy as np

from ..definitions import ParsedReturnType, parse_return_type
from ..schema import Record


@dataclasses.dataclass(frozen=True)
class ValueType:
    """값의 타입입니다."""

    #: `int`, `float`, `bool`, `str`, `none`, `array`, `record`, `tuple`, `series`(시점 없이 읽은 시간 메서드),
    #: `class`(Record 클래스), `unknown` 중 하나입니다.
    kind: str
    #: 배열 원소의 종류입니다. 모르면 `None` 입니다.
    item: str | None = None
    #: 배열의 차원 수입니다. 모르면 `None` 입니다.
    ndim: int | None = None
    #: `record` 와 `class` 의 Record 클래스입니다.
    record: type | None = None
    #: 튜플 원소의 타입입니다.
    items: tuple[ValueType, ...] = ()

    @property
    def is_number(self) -> bool:
        return self.kind in _NUMBERS


INT = ValueType("int")
FLOAT = ValueType("float")
BOOL = ValueType("bool")
STR = ValueType("str")
NONE = ValueType("none")
SERIES = ValueType("series")
UNKNOWN = ValueType("unknown")

#: 수의 종류입니다. 섞이면 뒤의 것이 됩니다.
_NUMBERS = ("bool", "int", "float")
#: bool 끼리 계산하면 bool 인 연산입니다. 다른 연산은 bool 을 정수로 계산합니다.
BIT_OPERATIONS = frozenset("&|^")
#: 종류의 이름만으로 정해지는 타입입니다.
SCALARS = {"int": INT, "float": FLOAT, "bool": BOOL, "str": STR, "none": NONE}
#: numpy 자료형의 종류와 원소의 종류입니다.
_DTYPE_KINDS = {"f": "float", "i": "int", "u": "int", "b": "bool", "U": "str", "S": "str", "O": "str"}


def array_of(item: str | None, ndim: int | None) -> ValueType:
    return ValueType("array", item=item, ndim=ndim)


def join(left: ValueType, right: ValueType) -> ValueType:
    """두 타입의 값을 모두 담는 타입입니다. 합칠 수 없으면 :data:`UNKNOWN` 입니다."""
    if left == right:
        return left
    if left.is_number and right.is_number:
        return SCALARS[widest(left.kind, right.kind)]
    if left.kind == right.kind == "array":
        return array_of(widest(left.item, right.item), left.ndim if left.ndim == right.ndim else None)
    return UNKNOWN


def joined(types: Iterable[ValueType]) -> ValueType:
    return functools.reduce(join, types)


def widest(*kinds: str | None) -> str | None:
    """모든 종류를 담는 종류입니다. 수가 아닌 것이 섞이면 모두 같을 때만 정해집니다."""
    if all(kind in _NUMBERS for kind in kinds):
        return max(kinds, key=_NUMBERS.index)
    return kinds[0] if len(set(kinds)) == 1 else None


def item_of(side: ValueType) -> str | None:
    """배열과 섞어 계산할 때의 원소 종류입니다. 스칼라는 그 종류입니다."""
    return side.item if side.kind == "array" else side.kind


def stretched_ndim(values: Iterable[ValueType]) -> int | None:
    """배열과 수를 늘려 맞춘 배열의 차원 수입니다. 모르는 값이 있으면 `None` 입니다."""
    ndims = [0 if value.is_number else value.ndim for value in values]
    return None if None in ndims else max(ndims, default=None)


def arithmetic(op: str, left: ValueType, right: ValueType) -> ValueType:
    """산술 결과의 타입입니다. 파이썬과 numpy 처럼 `/` 는 실수이고 bool 은 정수로 계산합니다.

    조건 배열에 조건 배열이나 bool 을 곱한 것만은 조건 배열입니다. numpy 와 커널 모두 「그리고」로 계산합니다.
    """
    if op == "+" and left == right == STR:
        return STR
    if op == "@":
        return product(left, right)
    arrays = [side for side in (left, right) if side.kind == "array"]
    if not arrays and not (left.is_number and right.is_number):
        return UNKNOWN
    item = widest(item_of(left), item_of(right))
    if item not in _NUMBERS:
        return array_of(None, None)
    if op == "/":
        item = "float"
    elif item == "bool" and op not in BIT_OPERATIONS and not (arrays and op == "*"):
        item = "int"
    return array_of(item, stretched_ndim((left, right))) if arrays else SCALARS[item]


def product(left: ValueType, right: ValueType) -> ValueType:
    """배열 둘의 행렬곱입니다."""
    if left.kind != "array" or right.kind != "array":
        return UNKNOWN
    item = widest(left.item, right.item)
    if left.ndim is None or right.ndim is None:
        return array_of(item, None)
    ndim = left.ndim + right.ndim - 2
    return array_of(item, ndim) if ndim else SCALARS.get(item, UNKNOWN)


# =============================================================================
# 주석과 상수의 타입
# =============================================================================


def parsed_type(parsed: ParsedReturnType | None) -> ValueType:
    """반환 주석의 타입입니다."""
    if parsed is None:
        return UNKNOWN
    if parsed.is_record:
        return ValueType("record", record=parsed.record_cls)
    item = dtype_item(parsed.dtype)
    return array_of(item, len(parsed.shape)) if parsed.shape else SCALARS.get(item, UNKNOWN)


@functools.cache
def record_fields(record_cls: type) -> dict[str, ValueType]:
    """Record 의 필드마다의 타입입니다."""
    try:
        hints = typing.get_type_hints(record_cls, include_extras=True)
    except (NameError, TypeError):
        return {}
    return {name: parsed_type(parse_return_type(hint)) for name, hint in hints.items() if not name.startswith("__")}


def value_type(value: Any) -> ValueType:
    """파이썬 값의 타입입니다. 소스의 상수와 모듈 상수에 씁니다."""
    if isinstance(value, enum.Enum):
        return value_type(value.value)
    match value:
        case None:
            return NONE
        # `bool` 은 `int` 의 자식 클래스이므로 먼저 봅니다.
        case bool() | np.bool_():
            return BOOL
        case str():
            return STR
        case int() | np.integer():
            return INT
        case float() | np.floating():
            return FLOAT
        case tuple():
            return ValueType("tuple", items=tuple(map(value_type, value)))
    return ValueType("class", record=value) if isinstance(value, type) and issubclass(value, Record) else UNKNOWN


def dtype_item(dtype: Any) -> str | None:
    """numpy 자료형의 원소 종류입니다. 자료형이 아니면 `None` 입니다."""
    try:
        return None if dtype is None else _DTYPE_KINDS.get(np.dtype(dtype).kind)
    except TypeError:
        return None
