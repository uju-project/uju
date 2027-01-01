"""변수의 목록, 의존 관계, 소스, 계산한 값의 라우트입니다."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request

from ...graph.computed import Computed
from ...graph.values import DEFAULT_MAX_ROWS, value_document
from ...runtime.board import BoardRuntime, VariableTable
from ...runtime.status import RecomputedError, RuntimeStatus
from ..origins import is_proxied
from .errors import failure, refuse_proxied


def _picked(dim: str) -> list[int | None]:
    """축마다 고른 번호입니다. `all,3` 처럼 적고, `all` 은 그 축의 전부입니다."""
    try:
        return [None if part == "all" else int(part) for part in dim.split(",")] if dim else []
    except ValueError as error:
        raise HTTPException(400, f"Unknown dimensions: {dim}") from error


def _require_computed(board: BoardRuntime, request: Request) -> None:
    """아직 계산하지 않았으면 409 로 할 일을 알립니다. 변수를 고르는 것만으로 첫 계산을 하지 않습니다."""
    if board.computed is not None:
        return
    if board.problem is not None:
        status = RuntimeStatus(
            "error",
            "The last compute failed.",
            "Check the location in the Problem box on the Run tab, fix it, then press Compute.",
        )
    elif is_proxied(request):
        hint = "Values appear once a compute runs where the board was started."
        status = RuntimeStatus("info", "Nothing has been computed yet.", hint)
    else:
        hint = "Check the inputs on the Run tab and press Compute."
        status = RuntimeStatus("info", "Nothing has been computed yet.", hint)
    raise failure(409, status)


def router(board: BoardRuntime) -> APIRouter:
    routes = APIRouter()

    def require_known(name: str) -> None:
        if name not in board.view:
            raise HTTPException(404, f"Variable not found: {name}")

    variable = APIRouter(prefix="/variables/{name}", dependencies=[Depends(require_known)])

    def computed(name: str, request: Request, computed_id: int | None = None) -> Computed:
        """변수의 값이 있는 계산 결과입니다. 화면이 읽은 계산(`computed_id`)이 지금 계산이 아니면 409 입니다."""
        _require_computed(board, request)
        try:
            return board.computed_values([name], computed_id)
        except RecomputedError:
            raise
        except Exception as error:
            status = RuntimeStatus("error", "Could not compute this variable.")
            raise failure(500, status, board.describe(error)) from error

    @routes.get("/variables")
    def get_variables() -> list[dict]:
        return board.view.variables

    @variable.get("/dependencies")
    def get_dependencies(name: str) -> dict:
        return board.view.dependencies(name)

    @variable.get("/source")
    def get_source(name: str) -> dict:
        return board.view.definition(name)

    @variable.get("/fields")
    def get_fields(name: str, values: Annotated[Computed, Depends(computed)]) -> list[dict]:
        """Record 변수의 필드입니다."""
        return values.fields(name)

    @variable.get("/value")
    def get_value(
        name: str,
        values: Annotated[Computed, Depends(computed)],
        field: str | None = None,
        dim: str = "",
        full: bool = False,
    ) -> dict:
        """변수나 그 Record 필드(`field`)의 값입니다. `full` 이 거짓이면 표의 행 수를 줄여 보냅니다."""
        uses = board.view.dependencies(name)["uses"]
        return value_document(
            values,
            name,
            field=field,
            picked=_picked(dim),
            neighbors=sorted({*uses["strong"], *uses["weak"]} - {name}),
            max_rows=None if full else DEFAULT_MAX_ROWS,
        )

    @variable.get("/tables", dependencies=[Depends(refuse_proxied)])
    def get_tables(name: str) -> list[VariableTable]:
        """변수가 읽는 표입니다."""
        return board.variable_tables(name)

    routes.include_router(variable)
    return routes
