"""C 식과 그 타입입니다.

종류는 한 글자로 적습니다. `f` 는 실수, `i` 는 정수, `b` 는 bool, `s` 는 문자 코드입니다. 이 넷이 스칼라이고 메모리에서
8바이트를 씁니다. 그 밖의 종류는 `array`, `record`, 준비 프로그램의 시나리오 벡터 `vector`, 그리고 컴파일할 때만 있는
`tuple`, `class`, `none` 입니다.

C 의 타입은 레인 값이면 벡터(`uju_vf`, `uju_vi`)이고 아니면 `double`, `int64_t` 입니다. 레인 bool 은 참인 레인이 -1 인
마스크이고, 메모리에는 0 과 1 로 저장합니다.
"""

from __future__ import annotations

import dataclasses
import math
from typing import Any

import numpy as np

from ..failures import CompileError
from ..layout import RecordLayout, ValueShape

SCALAR_KINDS = ("b", "i", "f", "s")
NUMBER_KINDS = ("b", "i", "f")
#: 배열과 Record 를 가리키는 값의 C 이름 앞에 붙이는 타입입니다.
RECORD_POINTER = "char *"


@dataclasses.dataclass(frozen=True)
class T:
    """값의 타입입니다."""

    kind: str
    lane: bool = False
    #: 배열과 벡터의 원소 종류입니다.
    item: str = ""
    shape: tuple[int, ...] = ()
    record: RecordLayout | None = None
    #: 호스트가 넘긴 Record 이면 그 정의의 이름입니다. 필드의 배치가 커널의 Record 와 다릅니다.
    host: str = ""
    #: 실수로 계산하지만 해석기에서는 파이썬 정수일 수 있는 값입니다. 준비 프로그램만 씁니다.
    maybe_int: bool = False
    #: 길이에 제한이 없는 문자를 담는 배열(`text_array`)인지입니다. 다른 문자 배열은 numpy 가 64자에서 자릅니다. 아직 알
    #: 수 없으면 `None` 입니다. 준비 프로그램만 씁니다.
    unbounded: bool | None = False
    #: 벡터에서 이웃한 원소의 간격을 나타내는 C 식입니다. `"1"` 이면 붙어 있습니다.
    stride: str = ""
    #: 연산이 새로 만든 벡터인지입니다. 아니면 다른 배열의 한 부분입니다.
    computed: bool = False

    @property
    def scalar(self) -> bool:
        return self.kind in SCALAR_KINDS

    @property
    def number(self) -> bool:
        return self.kind in NUMBER_KINDS

    @classmethod
    def of(cls, shape: ValueShape, *, lane: bool = False, host: str = "") -> T:
        """정의가 돌려주는 값의 타입입니다."""
        if shape.kind == "array":
            return cls("array", lane=lane, item=shape.item, shape=shape.shape)
        if shape.kind == "record":
            return cls("record", lane=lane, record=shape.record, host=host)
        return cls(shape.kind, lane=lane)


#: 컴파일할 때 값을 모른다는 표시입니다. `None` 은 모델의 값일 수 있어 따로 둡니다.
UNKNOWN = object()


@dataclasses.dataclass(frozen=True)
class Val:
    """C 식 하나입니다."""

    code: str
    t: T
    #: 컴파일할 때 아는 값입니다.
    const: Any = UNKNOWN
    #: 다른 정의의 값을 가리키는 포인터인지입니다. 그 값에는 쓸 수 없습니다.
    borrowed: bool = False

    @property
    def known(self) -> bool:
        return self.const is not UNKNOWN

    @property
    def fixed(self) -> bool:
        """배열의 길이를 컴파일할 때 아는지입니다."""
        return True


def letter(kind: str) -> str:
    """런타임의 타입과 함수 이름에 붙는 글자입니다. 실수는 `f` 이고 나머지 스칼라는 `i` 입니다."""
    return "f" if kind == "f" else "i"


def leaf_type(kind: str, lane: bool = False) -> str:
    """스칼라의 C 타입입니다."""
    if lane:
        return f"uju_v{letter(kind)}"
    return "double" if kind == "f" else "int64_t"


def c_type(t: T) -> str:
    """값을 담는 C 이름의 타입입니다."""
    if t.scalar:
        return leaf_type(t.kind, t.lane)
    if t.kind == "array":
        return f"{leaf_type(t.item, t.lane)} *"
    if t.kind == "record":
        return RECORD_POINTER
    raise CompileError(f"No C type for this value: {t}")


def declare(t: T, name: str) -> str:
    """`타입 이름` 입니다."""
    ctype = c_type(t)
    return ctype + name if ctype.endswith("*") else f"{ctype} {name}"


def zero(kind: str, lane: bool = False) -> str:
    """스칼라의 0 입니다."""
    code = "0.0" if kind == "f" else "0"
    return splat(kind, code) if lane else code


def splat(kind: str, code: str) -> str:
    """스칼라 하나를 모든 레인에 넣은 벡터입니다."""
    return f"uju_splat_{letter(kind)}({code})"


def select(kind: str, mask: str, chosen: str, other: str) -> str:
    """마스크가 참인 레인은 `chosen`, 나머지는 `other` 인 벡터입니다."""
    return f"uju_sel_{letter(kind)}({mask}, {chosen}, {other})"


def c_float(value: float) -> str:
    """실수 상수입니다. 비트가 그대로 남게 16진수로 적습니다."""
    sign = "-" if math.copysign(1.0, value) < 0 else ""
    if math.isnan(value):
        return f"({sign}NAN)" if sign else "NAN"
    if math.isinf(value):
        return f"({sign}INFINITY)" if sign else "INFINITY"
    if value == 0.0:
        return f"({sign}0.0)" if sign else "0.0"
    return float(value).hex()


def c_int(value: int) -> str:
    """정수 상수입니다."""
    if not -(2**63) <= value < 2**63:
        raise CompileError(f"The integer constant {value} does not fit in 64 bits")
    return "INT64_MIN" if value == -(2**63) else f"INT64_C({value})"


def constant_kind(value: Any) -> str:
    """상수의 스칼라 종류입니다."""
    if isinstance(value, bool | np.bool_):
        return "b"
    if isinstance(value, str):
        return "s"
    if isinstance(value, int | np.integer):
        return "i"
    if isinstance(value, float | np.floating):
        return "f"
    raise CompileError(f"The kernel cannot handle this constant: {value!r}")


def wider_kind(left: str, right: str) -> str | None:
    """두 값을 함께 담는 종류입니다. 문자와 수처럼 함께 담을 수 없으면 `None` 입니다."""
    if left == right:
        return left
    if left in NUMBER_KINDS and right in NUMBER_KINDS:
        return max(left, right, key=NUMBER_KINDS.index)
    return None
