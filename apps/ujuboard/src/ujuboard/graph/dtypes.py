"""numpy dtype 을 화면에 적는 타입 이름으로 바꿉니다."""

from __future__ import annotations

import numpy as np

#: numpy 의 dtype 종류 문자마다의 이름입니다. 문자 정의의 결과는 object 배열입니다.
_LABELS = {"b": "bool", "i": "int", "f": "float", "S": "bytes", "U": "str", "O": "str"}


def dtype_label(dtype: np.dtype | str) -> str:
    dtype = np.dtype(dtype)
    return _LABELS.get(dtype.kind, str(dtype))
