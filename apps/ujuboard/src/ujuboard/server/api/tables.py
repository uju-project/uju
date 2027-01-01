"""표를 보고 고치는 라우트입니다. 이 PC 의 폴더를 보이므로 프록시를 거친 요청에는 답하지 않습니다."""

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, TypeAdapter, ValidationError

from ...errors import BoardError
from ...runtime.board import BoardRuntime
from ...runtime.filemanager import open_in_file_manager
from ...runtime.status import RuntimeStatus
from ...runtime.tables.edits import CellEdit, TablePage
from ..origins import is_local
from .errors import failure, refuse_proxied

_FILTERS = TypeAdapter(dict[str, str])


class TableEditRequest(BaseModel):
    """한 번에 고치는 값들입니다. 하나라도 고칠 수 없으면 아무것도 고치지 않습니다."""

    edits: list[CellEdit]


def _filters(text: str) -> dict[str, str]:
    """열마다의 조건입니다. `{"k0": "1..5", "v2": "abc"}` 같은 JSON 으로 받습니다."""
    try:
        return _FILTERS.validate_json(text) if text else {}
    except ValidationError as error:
        raise BoardError(f"Unknown filter: {text!r}") from error


def router(board: BoardRuntime) -> APIRouter:
    routes = APIRouter(prefix="/tables", dependencies=[Depends(refuse_proxied)])

    def state(**result) -> dict:
        """표를 바꾼 뒤의 목록들입니다. 모델 정보의 같은 이름의 값과 같습니다."""
        return {**result, "edited_tables": board.tables.edited(), "unsaved_tables": board.tables.unsaved()}

    @routes.get("")
    def get_tables(request: Request) -> dict:
        """실행 탭의 표 폴더와 표 목록입니다. `can_open_folder` 는 고친 표 폴더를 파일 탐색기로 열 수 있는지입니다."""
        return {**vars(board.tables.listing()), "can_open_folder": is_local(request)}

    @routes.post("/open-folder")
    def post_open_folder(request: Request) -> dict:
        """고친 표 폴더를 서버의 파일 탐색기로 엽니다. 같은 PC 의 브라우저가 보낸 요청에만 엽니다."""
        if not is_local(request):
            status = RuntimeStatus(
                "warning",
                "The board server runs on another PC, so the folder cannot be opened on this PC.",
                'Copy the path of the "Edited tables folder" and open it on the PC that runs the board server.',
            )
            raise failure(403, status)
        folder = board.tables.folder
        folder.mkdir(parents=True, exist_ok=True)
        open_in_file_manager(folder)
        return {"opened": folder}

    @routes.post("/save")
    def post_save_all() -> dict:
        board.tables.save_all()
        return state()

    @routes.get("/{name}")
    def get_table(name: str, offset: int = 0, limit: int = 200, filter: str = "", sort: str | None = None) -> TablePage:
        """표의 일부입니다. `sort` 는 정렬할 열이고, 앞에 `-` 가 있으면 내림차순입니다."""
        return board.tables.page(name, offset, limit, _filters(filter), sort)

    @routes.post("/{name}/cells")
    def post_cells(name: str, request: TableEditRequest) -> dict:
        board.tables.edit(name, request.edits)
        return state()

    @routes.post("/{name}/undo")
    def post_undo(name: str) -> dict:
        board.tables.undo(name)
        return state()

    @routes.post("/{name}/redo")
    def post_redo(name: str) -> dict:
        board.tables.redo(name)
        return state()

    @routes.post("/{name}/save")
    def post_save(name: str) -> dict:
        board.tables.save(name)
        return state()

    @routes.delete("/{name}/draft")
    def delete_draft(name: str) -> dict:
        """저장하지 않은 수정을 버립니다."""
        board.tables.discard(name)
        return state()

    @routes.delete("/{name}/edits")
    def delete_edits(name: str) -> dict:
        """고친 표를 지우고 원본으로 되돌립니다."""
        board.tables.revert(name)
        return state()

    @routes.post("/{name}/apply")
    def post_apply(name: str, overwrite_changed: bool = False) -> dict:
        """고친 표를 원본 파일에 반영합니다.

        고친 뒤 원본이 바뀌었으면 409 입니다. 사용자가 확인하면 화면이 `overwrite_changed` 로 다시 요청합니다.
        """
        return state(**vars(board.tables.apply(name, overwrite_changed=overwrite_changed)))

    return routes
