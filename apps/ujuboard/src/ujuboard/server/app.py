"""FastAPI 앱을 만들고 uvicorn 서버를 실행합니다. 프로세스 하나가 모델 하나를 엽니다."""

from __future__ import annotations

import contextlib
import logging
import socket
import threading
from pathlib import Path

import uvicorn
from fastapi import FastAPI

from uju.tables.files import SameTableNameError

from .. import settings as board_settings
from ..errors import BoardError
from ..runtime import recent
from ..runtime.board import BoardRuntime
from ..runtime.snapshot import ModelSnapshot
from ..runtime.tables.edits import edits_folder
from ..runtime.viewfile import ViewFile
from .api import model as model_api
from .api import tables as table_api
from .api import variables as variable_api
from .api.errors import board_error_response
from .origins import BoardHosts, refuse_other_sites
from .spa import mount_spa

#: 빌드한 화면의 폴더입니다.
_STATIC_DIR = Path(__file__).resolve().parents[1] / "static"


def create_app(
    model: ModelSnapshot, *, view: ViewFile | None = None, hosts: BoardHosts | None = None, prewarm: bool = True
) -> FastAPI:
    """모델을 여는 앱을 만듭니다. `view` 를 주면 그 보기 파일의 값으로 바로 계산합니다.

    `hosts` 는 변경 요청의 `Host` 헤더로 받을 주소입니다. 주지 않으면 확인하지 않습니다. `prewarm` 이 거짓이면 첫
    「계산」에 쓸 코드를 미리 컴파일하지 않습니다.

    `uju.toml` 의 축이나 기록 변수가 모델에 없으면 `BoardError` 입니다.
    """
    board = BoardRuntime(
        model,
        view=view,
        recent_path=recent.path_for(model.model_dir, board_settings.work_dir()),
        edits_dir=edits_folder(model.model_dir),
    )
    board.check_run_inputs()
    if view is not None:
        # 계산하지 못해도 보드를 엽니다. 이유는 보드의 상태에 있습니다.
        with contextlib.suppress(Exception):
            board.compute_view(view)
    elif prewarm:
        threading.Thread(target=board.prewarm, name="ujuboard-prewarm", daemon=True).start()
    app = FastAPI(title="ujuboard")
    app.state.hosts = hosts
    app.middleware("http")(refuse_other_sites)
    for api in (model_api, variable_api, table_api):
        app.include_router(api.router(board), prefix="/api")
    app.add_exception_handler(BoardError, board_error_response)
    app.add_exception_handler(SameTableNameError, board_error_response)
    mount_spa(app, _STATIC_DIR)
    return app


def launch(model: ModelSnapshot, *, sock: socket.socket, host: str, view: ViewFile | None = None) -> None:
    """앱을 만들고 `sock`(`sockets.bind`)에서 서버를 실행합니다. `host` 는 `--host` 의 값입니다.

    Ctrl-C 를 한 번 누르면 진행 중인 요청을 마치고 반환합니다. 기다리는 중에 한 번 더 누르면 `KeyboardInterrupt` 를
    발생시킵니다.
    """
    address, port = sock.getsockname()[:2]
    app = create_app(model, view=view, hosts=BoardHosts.bound(port, host, address))
    # 앱에 시작과 종료 처리기가 없습니다. lifespan 을 켜면 Ctrl-C 를 두 번 눌렀을 때 uvicorn 이 취소 오류를 출력합니다.
    server = uvicorn.Server(uvicorn.Config(app, workers=1, lifespan="off"))
    # 소켓을 주면 uvicorn 은 주소를 출력하지 않으므로 같은 로거로 같은 줄을 출력합니다.
    shown = f"[{address}]" if ":" in address else address
    logging.getLogger("uvicorn.error").info("Uvicorn running on http://%s:%d (Press CTRL+C to quit)", shown, port)
    try:
        # uvicorn 은 서버를 닫은 뒤 받은 SIGINT 를 다시 발생시킵니다. SIGINT 를 무시하는 프로세스에서는 예외가 되지
        # 않습니다.
        with contextlib.suppress(KeyboardInterrupt):
            server.run(sockets=[sock])
    finally:
        sock.close()
    if server.force_exit:
        raise KeyboardInterrupt
