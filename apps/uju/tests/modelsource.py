"""모델 소스를 보는 점검의 테스트가 함께 쓰는 함수입니다."""

from __future__ import annotations

import ast
import textwrap
from pathlib import Path


def marked_line(path: str, marker: str) -> int:
    """`# <marker>` 로 끝나는 하나뿐인 줄의 번호입니다."""
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    (number,) = [number for number, line in enumerate(lines, 1) if line.rstrip().endswith(f"# {marker}")]
    return number


def function_node(body: str, head: str = "def loaded(self, t: int) -> float:") -> ast.FunctionDef:
    """본문만 적은 정의의 AST 입니다."""
    (function,) = ast.parse(f"{head}\n{textwrap.indent(body, '    ')}").body
    assert isinstance(function, ast.FunctionDef)
    return function
