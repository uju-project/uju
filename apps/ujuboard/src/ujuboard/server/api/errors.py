"""실패한 요청의 응답입니다.

본문의 `detail` 은 상태 줄과 같은 `level`, `title`, `detail` 입니다. 모델 코드의 예외이면 `problem` 도 있습니다.
라우트가 그대로 발생시킨 `BoardError` 는 `board_error_response` 가 응답으로 바꿉니다. 표 폴더의 파일 이름이 겹쳐 표를
찾지 못한 `SameTableNameError` 도 같습니다.
"""

from __future__ import annotations

from dataclasses import asdict

from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse

from uju.tables.files import SameTableNameError

from ...errors import BoardError
from ...runtime.problems import Problem
from ...runtime.status import RecomputedError, RuntimeStatus
from ...runtime.tables.edits import OriginalChangedError, TableNotFoundError
from ..origins import is_proxied

#: 예외마다의 상태 코드입니다. 여기에 없는 `BoardError` 는 400 입니다.
_STATUS_CODES = {TableNotFoundError: 404, OriginalChangedError: 409, RecomputedError: 409}


def failure(status_code: int, status: RuntimeStatus, problem: Problem | None = None) -> HTTPException:
    detail = asdict(status)
    if problem is not None:
        detail["problem"] = asdict(problem)
    return HTTPException(status_code, detail)


def board_error_response(_request: Request, error: BoardError | SameTableNameError) -> JSONResponse:
    detail = asdict(RuntimeStatus("warning", str(error)))
    return JSONResponse({"detail": detail}, status_code=_STATUS_CODES.get(type(error), 400))


def refuse_proxied(request: Request) -> None:
    """프록시를 거친 요청을 403 으로 막습니다. 계산하거나 값을 바꾸거나 이 PC 의 폴더를 보이는 라우트가 씁니다."""
    if is_proxied(request):
        title = "Read-only mode. Computing and changing settings work only on the local board."
        raise failure(403, RuntimeStatus("error", title))
