"""모델 소스를 파싱합니다. 분석기와 IR 이 함께 씁니다."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path
from typing import Any


def parse_source(source: str) -> ast.Module:
    """함수나 클래스 하나의 소스를 파싱합니다. 클래스 안에서 들여쓴 소스도 그대로 받고, 줄과 열은 받은 소스의 것입니다.

    `textwrap.dedent` 로 들여쓰기를 떼지 않습니다. 왼쪽 끝에서 시작하는 docstring 줄이 하나라도 있으면 떼지 못합니다.
    """
    if not source[:1].isspace():
        return ast.parse(source)
    block = ast.parse("if True:\n" + source).body[0]
    ast.increment_lineno(block, -1)
    return ast.Module(block.body, type_ignores=[])


def file_tree(path: Path) -> ast.Module | None:
    """파이썬 파일을 파싱합니다. UTF-8 이 아니거나 파싱할 수 없으면 `None` 입니다."""
    try:
        return ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, ValueError):
        return None


def source_tree(member: Any) -> ast.Module | None:
    """함수나 클래스의 소스를 찾아 파싱합니다. 내장 함수처럼 소스가 없거나 파싱할 수 없으면 `None` 입니다."""
    try:
        return parse_source(inspect.getsource(member))
    except (OSError, TypeError, SyntaxError):
        return None
