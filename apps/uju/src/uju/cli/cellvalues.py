"""모델이 계산한 값을 한 줄의 글이나 JSON 값으로 바꿉니다. `uju inspect policy` 가 씁니다."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

#: 원소가 이 수를 넘는 배열은 전부 적지 않고 모양과 개수만 적습니다.
SHOWN_CELLS = 8


def display(value: Any) -> str:
    """값을 한 줄로 적습니다.

    큰 배열은 모양, 0 이 아닌 원소의 수, 첫 원소를 적습니다. 문자 배열은 빈 문자열이 아닌 원소를 셉니다.
    """
    if np.ndim(value) == 0:
        return repr(_plain(value))
    array = np.asarray(value)
    if array.size <= SHOWN_CELLS:
        return f"array {array.shape} [{', '.join(map(repr, array.ravel().tolist()))}]"
    counted = "non-empty strings" if _is_text(array) else "non-zero cells"
    return f"array {array.shape}, {_count_filled(array)} {counted}, first cell {_plain(array.flat[0])!r}"


def json_value(value: Any) -> Any:
    """값을 JSON 에 넣을 수 있게 바꿉니다.

    NaN 과 무한대는 null 입니다. 큰 배열은 모양과 0 이 아닌 원소의 수만 넣습니다.
    """
    if np.ndim(value) == 0:
        return _json_scalar(_plain(value))
    array = np.asarray(value)
    text = _is_text(array)
    if not text and array.dtype.kind not in "fciub":
        return str(value)
    if array.size <= SHOWN_CELLS:
        return _json_lists(array.tolist())
    return {"shape": list(array.shape), "nonempty" if text else "nonzero": _count_filled(array)}


def _plain(value: Any) -> Any:
    return value.item() if hasattr(value, "item") else value


def _json_scalar(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value if value is None or isinstance(value, (int, float, str)) else str(value)


def _json_lists(value: Any) -> Any:
    return [_json_lists(item) for item in value] if isinstance(value, list) else _json_scalar(value)


def _is_text(array: np.ndarray) -> bool:
    """문자 배열인지 알아봅니다. `Uju.compute` 는 문자 정의의 값을 object 배열에 담습니다."""
    return array.dtype.kind == "U" or (array.dtype.kind == "O" and all(isinstance(item, str) for item in array.flat))


def _count_filled(array: np.ndarray) -> int:
    return int(np.count_nonzero(array if _is_text(array) else np.nan_to_num(array)))
