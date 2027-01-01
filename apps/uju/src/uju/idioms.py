"""모델의 식에서 쓰는 함수입니다. 결과는 인자로만 정해집니다.

배열의 범위 밖을 읽으면(`at`, `text_at`, `lane_at`) 빈 값(수는 0, 문자열은 `''`)이고, 범위 밖에 쓰면(`put`, `lane_put`)
아무 일도 하지 않습니다. `lane_` 으로 시작하는 함수는 첫 축이 시나리오인 배열을 읽고 씁니다.

해석기는 이 함수를 그대로 부르고, C 엔진은 같은 값을 계산하는 C 코드를 만듭니다(`uju.compiler.emit`).
"""

import math

import numpy as np

# =============================================================================
# 배열 읽기와 쓰기
# =============================================================================


def _outside(shape, idx) -> bool:
    """첨자가 하나라도 축의 범위를 벗어났는지 반환합니다. 음수 첨자는 파이썬처럼 뒤에서 셉니다."""
    for axis, i in enumerate(idx):
        size = shape[axis]
        if not -size <= i < size:
            return True
    return False


def _blank(array):
    """배열의 자료형에 맞는 빈 값입니다."""
    return "" if array.dtype.kind in "USO" else 0.0


def at(array, *idx):
    """Reads an array element; out of range on any axis gives the empty value (0 for numbers, '' for text).

    A negative index counts from the end, as in Python, so -1 to -n are in range on an axis of length n.
    """
    # 범위 밖을 읽는 일은 드물므로 먼저 읽고, 읽지 못했을 때만 범위를 확인합니다.
    try:
        return array[idx]
    except IndexError:
        if _outside(array.shape, idx):
            return _blank(array)
        raise


def put(array, *args):
    """Writes an array element, `put(array, i[, j…], value)`; a write out of range is dropped.

    It pairs with `at`, where a read out of range gives 0.
    """
    *idx, value = args
    if not _outside(array.shape, idx):
        array[tuple(idx)] = value


def text_array(*shape):
    """Makes a text array filled with empty strings."""
    return np.full(shape, "", dtype=object)


def text_at(array, *idx):
    """Reads an element of a text array; out of range gives an empty string.

    It is separate from `at` because the out-of-range value decides the type: 0.0 for `at`, an empty string here.
    """
    try:
        return array[idx]
    except IndexError:
        if _outside(array.shape, idx):
            return ""
        raise


def lane_at(array, *idx):
    """Reads an array whose scenario axis comes first, `array[:, i, …]`, with the out-of-range rule of `at`.

    Out of range gives 0, but the result is a vector over scenarios rather than a scalar. Sizes are compared
    from the second axis on, which is why `at` cannot be used as it is.
    """
    if _outside(array.shape[1:], idx):
        return np.zeros(array.shape[0])
    return array[(slice(None), *idx)]


def lane_put(array, *args):
    """Writes to an array whose scenario axis comes first.

    `lane_put(array, i[, j…], value)` is `array[:, i, …] = value`.
    It follows the rule of `put` (a write out of range is dropped) and pairs with `lane_at`. Sizes are
    compared from the second axis on. The value is a vector over scenarios or a scalar; a scalar goes to
    every scenario.
    """
    *idx, value = args
    if not _outside(array.shape[1:], idx):
        array[(slice(None), *idx)] = value


# =============================================================================
# 정수 검사 캐스트
# =============================================================================


def exact_int(value):
    """Converts a value that must be an integer to `int`; stops on a fraction, NaN or infinity.

    `int()` silently turns 88.5 into 88. A fraction in a term, a count or a code is a data error, so the
    policy is left as failed instead: in a run the exception is recorded under `failed_policies` and the run
    goes on to the next policy.
    """
    if not (math.isfinite(value) and value == math.floor(value)):
        raise ValueError(f"A fraction or NaN arrived where an integer is required: {value!r}")
    return int(value)


# =============================================================================
# 반올림
# =============================================================================
# 배율 `10 ** int(decimals)` 는 자릿수가 음수이면 실수입니다. -324 이하이면 0 이 되어 `ZeroDivisionError` 가 납니다.


def round_half_away(value, decimals):
    """Rounds to the given number of decimals, with halves away from zero.

    Python's `round()` rounds halves to even, which differs. A negative number of decimals rounds above the
    decimal point (`round_half_away(35.0, -1)` is 40.0).
    """
    scale = 10 ** int(decimals)
    scaled = value * scale
    return math.copysign(math.floor(abs(scaled) + 0.5), scaled) / scale


def round_away(value, decimals):
    """Rounds away from zero at the given number of decimals.

    A negative number of decimals rounds above the decimal point (`round_away(31.0, -1)` is 40.0).
    """
    scale = 10 ** int(decimals)
    scaled = value * scale
    return math.copysign(math.ceil(abs(scaled)), scaled) / scale


def round_toward_zero(value, decimals):
    """Rounds toward zero at the given number of decimals.

    A negative number of decimals rounds above the decimal point (`round_toward_zero(39.0, -1)` is 30.0).
    """
    scale = 10 ** int(decimals)
    scaled = value * scale
    return math.copysign(math.floor(abs(scaled)), scaled) / scale


# =============================================================================
# 문자
# =============================================================================


def num_to_text(value, decimals) -> str:
    """Formats a number as text with a fixed number of decimals."""
    return f"{value:.{int(decimals)}f}"


def text_to_num(text) -> float:
    """Converts text to a number; stops if it does not read as a number."""
    return float(text)


def text_left(text: str, n) -> str:
    """The first `n` characters."""
    return str(text)[: int(n)]


def text_right(text: str, n) -> str:
    """The last `n` characters. If `n` is 0 it is an empty string.

    The slice `[-0:]` would be the whole string, so that case is handled separately.
    """
    n = int(n)
    return str(text)[-n:] if n > 0 else ""


def text_length(text: str) -> int:
    """The number of characters."""
    return len(str(text))


def text_mid(text: str, offset, length) -> str:
    """A piece from the middle; `offset` is a 0-based index (the slice `text[offset : offset + length]`).

    A spreadsheet `MID` is 1-based, so the same number would start one character later. For a 1-based index
    the caller subtracts 1.
    """
    offset = int(offset)
    return str(text)[offset : offset + int(length)]


# =============================================================================
# 이월
# =============================================================================


def carry_into(dst, src) -> None:
    """Copies the values of the Record of the previous time step (`src`) into the Record of this step (`dst`).

    Use it for a Record variable whose values persist over time: what one step wrote is carried into the
    next. A new Record is taken at every step, so the previous values must be brought over.

        rec = return_value(records.Benefit)
        if t > 0:
            carry_into(rec, self.benefit(t - 1))

    It takes the destination as an argument. The target of this step is one cell of the result array, so if
    a new Record were made and returned, later writes would not reach the result.

    It copies. The previous value stays in the time cache (or the result array), so sharing the same array
    would change the past.
    """
    names = getattr(type(src), "_field_names", None) or src.dtype.names  # Record 이거나 numpy 구조화 스칼라입니다.
    for name in names:
        value = src[name]
        dst[name] = value.copy() if isinstance(value, np.ndarray) else value
