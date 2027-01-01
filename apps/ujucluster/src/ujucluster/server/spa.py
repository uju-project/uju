"""빌드한 React 화면을 보냅니다. 화면의 파일과 API 주소는 상대 경로이므로 nginx 의 서브패스에서도 그대로 동작합니다."""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

#: 빌드한 화면의 폴더입니다.
STATIC_DIR = Path(__file__).resolve().parents[1] / "static"


def mount_spa(app: FastAPI, static_dir: Path = STATIC_DIR) -> None:
    """`static_dir` 의 화면을 보내는 라우트를 등록합니다. 화면을 빌드하지 않았으면 빌드하는 방법을 503 으로 알립니다."""
    if (static_dir / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=static_dir / "assets"), name="assets")

    @app.get("/")
    def index() -> Response:
        page = static_dir / "index.html"
        if not page.is_file():
            return PlainTextResponse(
                "The web UI bundle is missing. Run `npm ci` and `npm run build --workspace apps/ujucluster/frontend` "
                "at the repository root.",
                status_code=503,
            )
        # 해시가 있는 파일 이름이 적혀 있으므로 브라우저가 매번 다시 확인하게 합니다.
        return FileResponse(page, headers={"Cache-Control": "no-cache"})

    @app.get("/favicon.svg")
    def favicon() -> Response:
        icon = static_dir / "favicon.svg"
        return FileResponse(icon) if icon.is_file() else Response(status_code=404)
