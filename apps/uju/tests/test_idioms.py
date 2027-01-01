"""`uju.idioms` 의 배열 접근과 반올림을 파이썬으로 실행한 값입니다.

엔진의 C 함수와 같은 값인지는 `test_compiler_values` 가 확인합니다.
"""

import math

import numpy as np

from uju.idioms import (
    at,
    put,
)


def test_at_reads_every_arity_and_blanks_out_of_range() -> None:
    a1 = np.arange(3.0)
    a2 = np.arange(6.0).reshape(2, 3)
    a4 = np.arange(16.0).reshape(2, 2, 2, 2)
    assert at(a1, 2) == 2.0
    assert at(a1, -1) == 2.0  # 음수 첨자의 뜻은 파이썬과 같습니다.
    assert at(a1, 3) == 0.0  # 범위 밖은 0 입니다.
    assert at(a2, 1, 2) == 5.0
    assert at(a2, 2, 0) == 0.0
    assert at(a4, 1, 1, 1, 1) == 15.0
    assert at(a4, 1, 1, 1, 2) == 0.0


def test_at_text_array_blanks_to_empty_string() -> None:
    arr = np.array(["a", "b"], dtype=object)
    assert at(arr, 1) == "b"
    assert at(arr, 5) == ""


def test_put_writes_in_range_and_drops_out_of_range() -> None:
    arr = np.zeros(3)
    put(arr, 1, 7.0)
    put(arr, 9, 5.0)  # 범위 밖에는 쓰지 않습니다.
    assert arr.tolist() == [0.0, 7.0, 0.0]

    grid = np.zeros((2, 2))
    put(grid, 1, 1, 3.0)
    put(grid, 1, 2, 9.0)
    assert grid[1, 1] == 3.0 and grid.sum() == 3.0


def _rounding_outcome(fn, value, decimals):
    """값이면 (값, 0 의 부호), 예외면 예외 클래스의 이름입니다."""
    try:
        result = fn(value, decimals)
    except (ValueError, OverflowError, ZeroDivisionError) as exc:
        return type(exc).__name__
    return result, math.copysign(1.0, result)


def test_carry_into_copies_fields_without_aliasing() -> None:
    from uju import carry_into

    dtype = np.dtype([("X", "f8"), ("V", "f8", (2,))])
    src = np.zeros((), dtype=dtype)[()]
    dst = np.zeros((), dtype=dtype)[()]
    src["X"] = 3.0
    src["V"][:] = (1.0, 2.0)

    carry_into(dst, src)
    assert dst["X"] == 3.0 and dst["V"].tolist() == [1.0, 2.0]

    dst["V"][0] = 99.0  # 복사한 값이므로 앞의 기록은 그대로입니다.
    assert src["V"][0] == 1.0
