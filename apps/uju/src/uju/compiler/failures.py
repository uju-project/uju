"""컴파일할 때와 계산할 때의 실패입니다.

C 는 예외를 내지 못합니다. 계산하다 실패하면 실패 코드를 기록하고 돌아옵니다. :class:`Failure` 가 그 코드이고,
:data:`CATCHABLE` 이 코드마다 파이썬 경로가 내는 예외 종류입니다.
"""

from __future__ import annotations

import enum
from collections.abc import Collection

from ..tables.codes import LaneMismatchError


class CompileError(ValueError):
    """정의를 C 로 옮길 수 없습니다."""

    def __init__(self, message: str, names: Collection[str] = ()) -> None:
        super().__init__(message)
        #: 옮길 수 없는 정의의 이름입니다.
        self.names = frozenset(names)


class Failure(enum.IntEnum):
    """실패 코드입니다. 런타임(`runtime/uju_rt.h`, `runtime/uju_prep.h`)의 `UJU_E_*` 와 같은 값입니다."""

    INDEX = 1
    VALUE = 2
    OVERFLOW = 3
    ZERO_DIVISION = 4
    KEY = 5
    FILE_NOT_FOUND = 6
    RUNTIME = 7
    NOT_IMPLEMENTED = 8
    LANE_MISMATCH = 9
    #: 같은 시간 루프가 아직 계산하지 않은 시점을 읽었습니다.
    TIME_ORDER = 10
    #: 값을 대입하지 않은 지역 이름을 읽었습니다.
    UNBOUND = 11
    #: 호스트가 계산하지 못한 값을 읽었습니다. 그 예외는 호스트가 가지고 있습니다.
    HOST = 12
    #: 호스트가 넘긴 호스트 식의 값이 모자랍니다. 컴파일러의 결함입니다.
    TRACE = 13
    #: 이 목록에 없는 종류의 예외입니다.
    OTHER = 99
    #: 준비 프로그램이 해석기와 같은 값을 낼 수 없어 그 정의를 해석기에 넘깁니다.
    FALLBACK = 100


#: 모델의 `try` 가 잡을 수 있는 실패의 예외 종류입니다. 하위 종류가 상위 종류보다 앞에 있습니다. `TIME_ORDER` 와 `TRACE`
#: 는 파이썬 경로에서 나지 않는 실패라 잡지 않습니다.
CATCHABLE: dict[Failure, type[Exception]] = {
    Failure.LANE_MISMATCH: LaneMismatchError,
    Failure.NOT_IMPLEMENTED: NotImplementedError,
    Failure.UNBOUND: UnboundLocalError,
    Failure.FILE_NOT_FOUND: FileNotFoundError,
    Failure.ZERO_DIVISION: ZeroDivisionError,
    Failure.OVERFLOW: OverflowError,
    Failure.KEY: KeyError,
    Failure.INDEX: IndexError,
    Failure.VALUE: ValueError,
    Failure.RUNTIME: RuntimeError,
    Failure.OTHER: Exception,
}


def failure_of(error: BaseException) -> Failure:
    """예외의 실패 코드입니다."""
    return next((code for code, kind in CATCHABLE.items() if isinstance(error, kind)), Failure.OTHER)


def error_type(code: int) -> type[Exception]:
    """실패 코드를 사용자에게 알릴 때 쓰는 예외 종류입니다."""
    if code == Failure.TIME_ORDER:
        return IndexError
    if code in CATCHABLE and code != Failure.OTHER:
        return CATCHABLE[Failure(code)]
    return RuntimeError
