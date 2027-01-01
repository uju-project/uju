"""컴파일한 준비 프로그램을 불러옵니다."""

from __future__ import annotations

import ctypes
import functools
import sys
from pathlib import Path

import numpy as np

_INTEGER, _POINTER = ctypes.c_int64, ctypes.c_void_p

#: 라이브러리의 함수마다의 반환 타입과 인자의 타입입니다(`runtime/uju_prep_defs.h`).
_SIGNATURES = {
    "uju_prep_init": (_INTEGER, [_POINTER] * 4),
    "uju_prep_buffers": (None, [_POINTER] * 6),
    "uju_prep_begin": (None, [_INTEGER] * 3),
    "uju_prep_set_run": (None, [_INTEGER] * 3),
    "uju_prep_set_end": (None, [_INTEGER]),
    "uju_prep_get": (_INTEGER, [_INTEGER] * 2),
    "uju_prep_intern": (_INTEGER, [ctypes.c_char_p, _INTEGER, ctypes.POINTER(_INTEGER)]),
    "uju_prep_text": (_POINTER, [_INTEGER, ctypes.POINTER(_INTEGER)]),
    "uju_prep_fallbacks": (ctypes.POINTER(_INTEGER), []),
    "uju_prep_reads": (_INTEGER, [ctypes.POINTER(ctypes.POINTER(_INTEGER))]),
}

#: 준비 프로그램이 부르는 수학 라이브러리의 함수입니다. 순서는 C 의 `uju_host_math` 와 같습니다.
MATH_FUNCTIONS = (
    *("pow", "fmod", "atan2"),
    *("exp", "expm1", "log", "log1p", "log2", "log10"),
    *("sin", "cos", "tan", "asin", "acos", "atan", "sinh", "cosh", "tanh", "erf", "erfc"),
)

#: 입력을 읽는 호스트 함수의 타입입니다(`uju_read_input`).
ReadInput = ctypes.CFUNCTYPE(_INTEGER, _INTEGER, _INTEGER)


class PrepLibrary(ctypes.CDLL):
    """준비 프로그램의 라이브러리입니다.

    라이브러리의 상태는 프로세스에 하나이므로 :func:`load_library` 로 불러옵니다.
    """

    #: 라이브러리를 마지막으로 초기화한 객체입니다. 다른 객체가 쓰려면 다시 초기화해야 합니다.
    owner: object = None

    def __init__(self, path: Path) -> None:
        super().__init__(str(path))
        for name, (result, arguments) in _SIGNATURES.items():
            function = getattr(self, name)
            function.restype, function.argtypes = result, arguments


@functools.cache
def load_library(path: Path) -> PrepLibrary:
    return PrepLibrary(path)


@functools.cache
def math_functions() -> ctypes.Array[ctypes.c_void_p]:
    """파이썬이 쓰는 라이브러리에 있는 :data:`MATH_FUNCTIONS` 의 주소입니다."""
    library = ctypes.CDLL("ucrtbase" if sys.platform == "win32" else None)
    return (_POINTER * len(MATH_FUNCTIONS))(*(ctypes.cast(library[name], _POINTER) for name in MATH_FUNCTIONS))


@ctypes.CFUNCTYPE(_INTEGER, _POINTER, _INTEGER, ctypes.c_double, _INTEGER, _POINTER)
def vector_power(base: int, count: int, power: float, whole: int, out: int) -> int:
    """벡터의 거듭제곱을 numpy 로 계산해 `out` 에 씁니다(`uju_host_vector_pow`)."""
    try:
        values, target = (np.ctypeslib.as_array((ctypes.c_double * count).from_address(at)) for at in (base, out))
        target[:] = values ** (int(power) if whole else power)
    except Exception:  # C 로는 예외를 낼 수 없습니다. 0 이 아니면 C 가 정의를 해석기에 넘깁니다.
        return 1
    return 0
