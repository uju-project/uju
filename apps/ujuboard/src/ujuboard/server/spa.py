"""빌드한 React 화면을 보냅니다."""

from __future__ import annotations

import html
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from .origins import proxy_prefix


def mount_spa(app: FastAPI, static_dir: Path) -> None:
    """`static_dir` 의 화면을 보내는 라우트를 등록합니다. 화면을 빌드하지 않았으면 빌드하는 방법을 503 으로 알립니다."""
    index = static_dir / "index.html"
    if (static_dir / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=static_dir / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str, request: Request) -> Response:
        if not index.is_file():
            raise HTTPException(
                503,
                "The frontend bundle is missing. Run `npm ci` and `npm run build --workspace apps/ujuboard/frontend` "
                "at the repository root.",
            )
        file = (static_dir / path).resolve()
        if file.is_file() and file.is_relative_to(static_dir.resolve()):
            return FileResponse(file)
        # 해시가 있는 파일 이름이 적혀 있으므로 브라우저가 매번 다시 확인하게 합니다.
        return HTMLResponse(_index_html(index, proxy_prefix(request)), headers={"Cache-Control": "no-cache"})


def _index_html(index: Path, prefix: str | None) -> str:
    """`index.html` 입니다. 프록시의 서브패스와 읽기 전용 표시를 넣습니다.

    화면의 파일과 API 주소는 상대 경로이므로 `<base>` 로 어떤 서브패스에서도 찾습니다. 읽기 전용이면 화면이 실행 탭을
    숨깁니다.
    """
    head = f'<head><base href="{html.escape(prefix or "")}/">'
    if prefix is not None:
        head += "<script>window.__UJU_READONLY__=true</script>"
    return index.read_text(encoding="utf-8").replace("<head>", head, 1)
