"""모델 정보, 실행 탭, 계산, 보기 파일의 라우트입니다."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import AfterValidator, BaseModel, BeforeValidator

from uju.plural import counted

from ... import __version__
from ...errors import BoardError
from ...runtime import viewfile
from ...runtime.board import BoardRuntime
from ...runtime.inputs import list_policy_files
from ...runtime.status import InputsError, NothingToComputeError, RuntimeStatus
from ..origins import remote_account
from .errors import failure, refuse_proxied


def _text(value: Any) -> Any:
    """앞뒤 빈칸을 뺀 글자입니다. 비어 있으면 `None` 입니다."""
    return value.strip() or None if isinstance(value, str) else value


def _names(values: list[str]) -> list[str]:
    """앞뒤 빈칸, 빈 줄, 중복을 뺀 목록입니다."""
    return list(dict.fromkeys(filter(None, map(str.strip, values))))


type _Text = Annotated[str | None, BeforeValidator(_text)]
type _Names = Annotated[list[str], AfterValidator(_names)] | None


class InputsRequest(BaseModel):
    """실행 탭의 값입니다. 필드는 `runtime.inputs.RUN_TAB_KEYS` 입니다.

    보내지 않은 필드는 지금 값을 그대로 쓰고, `null` 을 보낸 필드는 비웁니다.
    """

    valuation_year: int | None = None
    valuation_month: int | None = None
    projection_months: int | None = None
    global_table_name: _Text = None
    run_id: int | None = None
    table_dirs: _Names = None
    policy_filepath: _Text = None
    policy_id: int | None = None
    scenario_id: int | None = None
    compute_vars: _Names = None
    policy_dir: _Text = None

    def given(self) -> dict[str, Any]:
        return self.model_dump(exclude_unset=True)


class ViewFileRequest(BaseModel):
    """보기 파일의 내용입니다. 브라우저가 파일을 읽어 보냅니다."""

    content: str


def model_document(board: BoardRuntime) -> dict[str, Any]:
    """모델과 실행 탭의 지금 상태입니다. 상태를 바꾸는 요청도 이 문서로 답합니다."""
    return {
        "package": board.model.package,
        "folder": board.model.model_dir,
        "version": board.model.version,
        # 모델 코드를 다시 읽으면 바뀝니다. 화면은 이 값이나 상품이 바뀌면 그래프와 소스를 다시 읽습니다.
        "digest": board.model.digest,
        "products": board.view.index.products,
        "product": board.view.index.product,
        "variable_count": len(board.view.index.graph),
        "initial_variable": board.initial_variable,
        "inputs": board.run_tab.shown(),
        "defaults": board.run_tab.shown_defaults(),
        "defaults_from": board.run_tab.source,
        "status": board.status,
        "problem": board.problem,
        "computed": board.computed,
        "computed_id": board.computed_id,
        "edited_tables": board.tables.edited() if board.tables else [],
        "unsaved_tables": board.tables.unsaved() if board.tables else [],
    }


def _compute_failure(board: BoardRuntime, error: Exception) -> HTTPException:
    """실패한 계산의 응답입니다. 이유는 보드의 상태와 「문제」에 있습니다."""
    is_input = isinstance(error, (InputsError, NothingToComputeError))
    return failure(400 if is_input else 500, board.status, board.problem)


def router(board: BoardRuntime) -> APIRouter:
    routes = APIRouter()
    local = APIRouter(dependencies=[Depends(refuse_proxied)])

    @routes.get("/me")
    def get_me(request: Request) -> dict:
        """화면을 연 계정과 보드의 버전입니다."""
        return {"account": remote_account(request), "version": __version__}

    @routes.get("/model")
    def get_model() -> dict:
        return model_document(board)

    @routes.get("/graph")
    def get_graph() -> dict:
        return board.view.graph

    # ---- 실행 탭 ----------------------------------------------------------------------------------

    @local.post("/model/compute")
    def post_compute(inputs: InputsRequest) -> dict:
        try:
            board.compute(inputs.given())
        except Exception as error:
            raise _compute_failure(board, error) from error
        return model_document(board)

    @local.post("/inputs")
    def post_inputs(inputs: InputsRequest) -> dict:
        """실행 탭의 값을 기억합니다. 계산하지 않습니다."""
        board.save_inputs(inputs.given())
        return model_document(board)

    @local.post("/inputs/reset")
    def post_inputs_reset() -> dict:
        board.reset_inputs()
        return model_document(board)

    @local.get("/policy-files")
    def get_policy_files(folder: str) -> dict:
        """계약 폴더의 파일입니다. 브라우저는 이 PC 의 폴더를 읽을 수 없습니다."""
        try:
            found, files = list_policy_files(folder)
        except FileNotFoundError as error:
            raise failure(404, RuntimeStatus("error", "Policy folder not found.", str(error))) from error
        return {"folder": found, "files": [{"name": path.name, "path": path} for path in files]}

    # ---- 보기 파일 --------------------------------------------------------------------------------

    @routes.get("/view-file")
    def get_view_file(variable: str | None = None) -> dict:
        """내려받을 보기 파일의 이름과 내용입니다."""
        view = board.view_file(variable)
        edited = board.tables.edited() if board.tables else []
        note = None
        if edited:
            note = (
                f"{counted(len(edited), 'edited table')} not included in the view file: {', '.join(edited)}. The "
                "recipient computes with the original tables."
            )
        return {"filename": viewfile.filename(view), "content": viewfile.render(view), "note": note}

    @local.post("/view-file")
    def post_view_file(given: ViewFileRequest) -> dict:
        """보기 파일을 이 보드에 적용하고 계산합니다. 이 보드에서 열 수 없는 파일이면 409 입니다."""
        try:
            view = viewfile.parse(given.content)
            board.open_view(view)
        except Exception as error:
            if isinstance(error, BoardError) and not isinstance(error, InputsError):
                status = RuntimeStatus("error", "Could not open the view file.", str(error))
                raise failure(409, status) from error
            raise _compute_failure(board, error) from error
        return {**model_document(board), "variable": view.variable}

    routes.include_router(local)
    return routes
