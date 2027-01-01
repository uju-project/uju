"""실패한 계약 하나의 이유를 만들고 로그에 적습니다."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from uju.compiler.failures import Failure
from uju.compiler.kernel.artifact import KernelError
from uju.lanes import current_lanes
from uju.tables.codes import (
    GRID_CELL_NOT_NUMBER,
    GRID_MONTH_MISSING,
    GRID_ROW_MISSING,
    GRID_SCENARIO_OUTSIDE,
    LANE_MISMATCH,
    REF_IRREGULAR,
    REF_KEY_COUNT,
    REF_NOT_INTEGER,
    SCENARIO_KEY_COUNT,
    SIM_NOT_INTEGER,
    SIM_NOT_REGULAR,
    TABLE_MISSING,
)
from uju.tables.messages import describe_error

logger = logging.getLogger(__name__)

#: 읽을 수 없는 격자 참조가 남긴 이유(`REF_*`)마다의 문구입니다.
_UNREADABLE_REFERENCE = {
    REF_KEY_COUNT: SCENARIO_KEY_COUNT,
    REF_NOT_INTEGER: SIM_NOT_INTEGER,
    REF_IRREGULAR: SIM_NOT_REGULAR,
}

#: 프로세스 하나가 traceback 과 함께 적는 실패의 수입니다.
TRACEBACK_LIMIT = 3


def describe_kernel_error(error: KernelError, model: Any) -> str:
    """C 엔진의 표 읽기 실패를, 해석기와 같은 메시지로 설명합니다. 표 읽기의 실패가 아니면 빈 문자열입니다.

    커널은 표 이름 대신 문자열 사전의 코드를 남깁니다. 이름은 모델의 표 풀에서 찾습니다.
    """
    grid = error.detail == "grid_cell"
    if error.code == Failure.LANE_MISMATCH:
        args = (LANE_MISMATCH, error.ints[0], error.ints[1], current_lanes())
    elif error.code == Failure.FILE_NOT_FOUND:
        args = (TABLE_MISSING, error.ints[0])
    elif grid and error.code == Failure.KEY:
        # 행이 없으면 표 이름의 코드를, 표에 없는 달이면 그 달을 남깁니다(`runtime/uju_rt.h` 의 `uju_grid_miss`).
        args = (GRID_ROW_MISSING, error.ints[0]) if error.ints[1] < 0 else (GRID_MONTH_MISSING, error.ints[0])
    elif grid and error.code == Failure.INDEX:
        args = (GRID_SCENARIO_OUTSIDE, error.ints[0], error.ints[1])
    elif grid and error.code == Failure.VALUE and error.ints[1] >= 0:
        args = (GRID_CELL_NOT_NUMBER, error.ints[0], error.ints[1])
    elif grid and error.code == Failure.VALUE and error.ints[1] in _UNREADABLE_REFERENCE:
        # 읽을 수 없는 참조이면 표 이름의 코드와 그 이유를 남깁니다.
        args = (_UNREADABLE_REFERENCE[error.ints[1]], error.ints[0])
    else:
        return ""
    return describe_error(error.error_type(*args), model._get_table_pool().strings)


def _cause_text(cause: BaseException | None) -> str:
    """호스트가 계산하다 난 예외의 메시지입니다. 표 읽기가 설명을 메모로 붙였으면 그 메모입니다."""
    if cause is None:
        return ""
    notes = getattr(cause, "__notes__", None)
    return str(notes[-1]) if notes else str(cause)


def describe_failure(error: Exception, model: Any) -> tuple[str, str]:
    """예외를 샤드 기록의 `(error, detail)` 로 바꿉니다. `detail` 은 커널이 실패한 정의와 행과 시점입니다."""
    if not isinstance(error, KernelError):
        return f"{type(error).__name__}: {error}", ""
    where = f"{error.definition} (line {error.line}, t={error.t}, scenario {error.scenario})"
    reason = describe_kernel_error(error, model) or _cause_text(error.cause)
    if not reason:
        return str(error), where
    return f"{error.error_type.__name__}: {reason}", f"{reason}; {where}"


class FailureLog:
    """실패한 계약을 로그에 적습니다. 처음 :data:`TRACEBACK_LIMIT` 건에만 traceback 을 붙입니다.

    표 하나가 없으면 모든 계약이 같은 이유로 실패하고, 계약마다 traceback 을 적으면 로그가 수십 MB 가 됩니다. 계약마다의
    이유는 샤드 기록의 `failed_policies` 에 있고, 계약 하나를 자세히 볼 때는 `uju inspect policy` 를 씁니다.
    """

    def __init__(self) -> None:
        self._tracebacks_left = TRACEBACK_LIMIT

    def write(self, policy_id: int, position: str, policy_file: Path, reason: str) -> None:
        """예외를 처리하는 중에 부릅니다."""
        message = "policy_id=%d (%s) exception while running (file=%s)"
        if not self._tracebacks_left:
            logger.error(message + ": %s", policy_id, position, policy_file.name, reason)
            return
        self._tracebacks_left -= 1
        logger.exception(message, policy_id, position, policy_file.name)
        if not self._tracebacks_left:
            logger.error(
                "tracebacks of failed policies are written for the first %d only; later failures get one line with "
                "the reason",
                TRACEBACK_LIMIT,
            )
