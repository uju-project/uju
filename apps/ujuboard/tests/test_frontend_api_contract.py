"""화면이 부르는 API 와 서버의 라우트가 같은지 확인합니다.

화면의 호출은 `frontend/src/api/client.ts` 의 `request<…>(경로, …)` 에서 읽습니다.
"""

from __future__ import annotations

import re
from pathlib import Path

from boards import Board

_CLIENT = Path(__file__).resolve().parents[1] / "frontend" / "src" / "api" / "client.ts"

#: `request` 를 부르는 곳입니다. 함수의 정의는 아닙니다.
_REQUEST = re.compile(r"(?<!function )\brequest<[^>]*>\(\s*")
_LITERAL = re.compile(r"""`(?P<template>[^`]*)`|"(?P<text>[^"\n]*)\"""")
_METHOD = re.compile(r'\bmethod:\s*"(\w+)"')
#: 템플릿의 `${…}` 입니다. 안에 중괄호가 한 겹 더 있을 수 있습니다(`${qs({ folder })}`).
_SLOT = re.compile(r"(?P<segment>/?)\$\{(?:[^{}]|\{[^{}]*\})*\}")


def _screen_calls() -> set[tuple[str, str]]:
    """화면이 부르는 `(메서드, 경로)` 입니다."""
    _head, *calls = _REQUEST.split(_CLIENT.read_text(encoding="utf-8"))
    found = set()
    for call in calls:
        literal = _LITERAL.match(call)
        assert literal, f"request 의 첫 인자가 문자열이 아닙니다: {call[:60]}"
        method = _METHOD.search(call, literal.end())
        # 경로에 넣는 값은 `{}` 로 적고, 쿼리 문자열은 뺍니다.
        path = _SLOT.sub(lambda slot: "/{}" if slot["segment"] else "", literal["template"] or literal["text"])
        found.add((method[1] if method else "GET", f"/api{path}"))
    return found


def test_the_screen_and_the_server_have_the_same_api(board: Board) -> None:
    routes = {
        (method.upper(), re.sub(r"\{\w+\}", "{}", path))
        for path, methods in board.app.openapi()["paths"].items()
        if path.startswith("/api/")
        for method in methods
    }
    assert _screen_calls() == routes
