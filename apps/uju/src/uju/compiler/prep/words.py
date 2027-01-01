"""파이썬의 값과 C 의 8바이트 값을 서로 바꿉니다."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

import numpy as np

from ...definitions import ParsedReturnType
from ..layout import ValueShape

#: 실수로 바꿔도 값이 그대로인 정수의 상한입니다.
_EXACT = 2**53
_INT64 = np.iinfo(np.int64)


class Buffer:
    """C 와 함께 쓰는 메모리입니다. 같은 메모리를 실수와 정수로 읽습니다."""

    def __init__(self, size: int) -> None:
        """`size` 바이트를 0 으로 채워 만듭니다. 크기가 0 이어도 주소가 있게 8바이트는 만듭니다."""
        self.integers = np.zeros(max(size // 8, 1), dtype=np.int64)
        self.floats = self.integers.view(np.float64)

    @property
    def address(self) -> int:
        return self.integers.ctypes.data


#: 버퍼의 몇 번째 8바이트부터인지를 받아, 해석기가 내는 것과 같은 값을 만드는 함수입니다.
Decoder = Callable[[Buffer, int], Any]


def value_decoder(shape: ValueShape, returns: ParsedReturnType, unbounded: bool, text: Callable[[int], str]) -> Decoder:
    """정의의 값을 읽는 함수입니다.

    `text` 는 문자 코드를 문자로 바꿉니다. `unbounded` 이면 문자 배열은 객체 배열입니다.
    """
    if shape.record is None:
        dtype = np.dtype(object) if unbounded else returns.dtype
        decode = _decoder(shape.item or shape.kind, shape.shape, dtype, text)
        if shape.kind == "array":
            # 호스트는 배열의 주소를 커널에 넘깁니다. 버퍼는 다음 계약이 다시 쓰므로 복사합니다.
            return lambda buffer, at: decode(buffer, at).copy()
        return decode
    cls = shape.record.cls
    fields = [
        (field.name, field.leaf, _decoder(field.kind, field.shape, cls._field_info[field.name][0], text))
        for field in shape.record.fields
    ]

    def decode_record(buffer: Buffer, at: int) -> Any:
        record = cls()
        for name, leaf, decode in fields:
            record._values[name] = decode(buffer, at + leaf)
        return record

    return decode_record


def _decoder(kind: str, shape: tuple[int, ...], dtype: np.dtype, text: Callable[[int], str]) -> Decoder:
    """종류가 `kind` 인 스칼라나 배열을 읽는 함수입니다. 실수와 정수의 배열은 버퍼를 그대로 가리킵니다."""
    if not shape:
        match kind:
            case "f":
                return lambda buffer, at: buffer.floats[at]
            case "s":
                return lambda buffer, at: dtype.type(text(int(buffer.integers[at])))
            case _:
                # 정의가 돌려주는 bool 과 Record 의 bool 필드는 파이썬의 bool 입니다(`uju.definitions.shape_value`,
                # `uju.schema.Record`).
                scalar = bool if dtype.kind == "b" else dtype.type
                return lambda buffer, at: scalar(buffer.integers[at])
    count = math.prod(shape)
    match kind:
        case "f":
            return lambda buffer, at: buffer.floats[at : at + count].reshape(shape)
        case "s":
            return lambda buffer, at: np.array(
                [text(code) for code in buffer.integers[at : at + count].tolist()], dtype=dtype
            ).reshape(shape)
        case _:
            return lambda buffer, at: buffer.integers[at : at + count].reshape(shape).astype(dtype, copy=False)


def write_scalar(buffer: Buffer, at: int, kind: str, value: Any, intern: Callable[[str], int | None]) -> bool:
    """호스트가 읽은 값을 버퍼에 씁니다. 해석기와 같은 값을 C 가 낼 수 없으면 쓰지 않고 `False` 를 반환합니다.

    `intern` 은 문자를 코드로 바꿉니다. 바꾸지 못하면 `None` 입니다.
    """
    whole = isinstance(value, int | np.int64)
    match kind:
        case "f" if isinstance(value, float) or (whole and abs(int(value)) <= _EXACT):
            buffer.floats[at] = value
        case "i" if whole and _INT64.min <= int(value) <= _INT64.max:
            buffer.integers[at] = value
        case "b" if isinstance(value, bool | np.bool_):
            buffer.integers[at] = value
        case "s" if isinstance(value, str) and (code := intern(value)) is not None:
            buffer.integers[at] = code
        case _:
            return False
    return True
