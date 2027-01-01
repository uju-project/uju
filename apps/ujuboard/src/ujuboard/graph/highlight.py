"""코드 화면에서 색을 나눌 이름과, 누르면 다른 변수를 여는 이름을 찾습니다.

키워드, 글자, 숫자, 주석의 색은 화면이 문법으로 정합니다. 여기서는 문법만으로 알 수 없는 이름의 종류와 괄호의 깊이를
정합니다. 모델을 import 하지 않고 소스와 색인만 읽습니다.
"""

from __future__ import annotations

import ast
import io
import tokenize
from collections.abc import Iterator

from uju.sourcetree import parse_source

from ..artifacts.index import ProductIndex

#: 괄호의 색은 이 수만큼의 깊이마다 되풀이합니다.
_BRACKET_COLORS = 3


class Highlighter:
    """상품 하나의 소스에서 이름과 괄호를 찾습니다."""

    def __init__(self, index: ProductIndex) -> None:
        self._variables = index.graph
        self._records = {
            record["name"]: {field["name"]: field["data_kind"] for field in record.get("fields", [])}
            for record in index.records
        }
        self._enums = {enum["name"] for enum in index.enums}

    def marks(self, source: str) -> list[dict]:
        """색을 나눌 곳마다의 줄(0 부터), 시작과 끝, 종류입니다. 변수의 이름에는 누르면 열 변수와 필드가 있습니다."""
        lines = source.splitlines()

        def mark(line: int, end: int, name: str, kind: str, link: dict[str, str]) -> dict:
            # `ast` 의 위치는 UTF-8 바이트 단위이고, 화면이 쓰는 위치는 UTF-16 단위입니다.
            text = lines[line - 1].encode()[:end].decode()
            stop = len(text.encode("utf-16-le")) // 2
            return {"line": line - 1, "start": stop - len(name), "end": stop, "kind": kind} | link

        return [mark(*found) for found in self._names(parse_source(source))] + list(_brackets(source))

    def _names(self, tree: ast.AST) -> Iterator[tuple[int, int, str, str, dict[str, str]]]:
        """이름마다의 줄, 끝 위치, 글자, 종류, 여는 변수입니다."""
        nodes = list(ast.walk(tree))
        called = {node.func for node in nodes if isinstance(node, ast.Call)}
        bound = {node.id for node in nodes if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)}
        bound |= {node.arg for node in nodes if isinstance(node, ast.arg)}
        # 이 정의에서 값을 넣지 않은 이름의 속성을 읽으면 그 이름은 모듈이나 클래스입니다(`np.zeros`, `enums.Product`).
        owners = {node.value for node in nodes if isinstance(node, ast.Attribute)}

        for node in nodes:
            match node:
                case ast.Attribute(value=owner, attr=name):
                    if _last_name(owner) in self._enums:
                        kind = "constant"
                    elif self._is_class(name):
                        kind = "type"
                    else:
                        kind = "function" if node in called else "variable"
                    yield node.end_lineno, node.end_col_offset, name, kind, self._link(owner, name)
                case ast.Name(id=name) if name != "self":
                    if self._is_class(name) or (node in owners and name not in bound):
                        kind = "type"
                    elif node in called:
                        continue
                    else:
                        kind = "constant" if name.isupper() else "variable"
                    yield node.lineno, node.end_col_offset, name, kind, {}
                case ast.arg(arg=name) | ast.keyword(arg=str(name)) if name != "self":
                    yield node.lineno, node.col_offset + len(name.encode()), name, "variable", {}

    def _is_class(self, name: str) -> bool:
        return name in self._records or name in self._enums

    def _link(self, owner: ast.expr, name: str) -> dict[str, str]:
        """`self.PREMIUM` 은 변수 `PREMIUM` 을, `self.FLOW(t).amount` 는 변수 `FLOW` 의 필드 `amount` 를 엽니다."""
        if _last_name(owner) == "self":
            return {"variable": name} if name in self._variables else {}
        while isinstance(owner, ast.Call | ast.Subscript):
            owner = owner.func if isinstance(owner, ast.Call) else owner.value
        if (
            not isinstance(owner, ast.Attribute)
            or owner.attr not in self._variables
            or _last_name(owner.value) != "self"
        ):
            return {}
        kind = self._records.get(self._variables[owner.attr].get("record"), {}).get(name)
        if kind is None:
            return {}
        # 스칼라 필드는 한 표에 함께 보이므로 변수만 엽니다.
        return {"variable": owner.attr} if kind == "scalar" else {"variable": owner.attr, "field": name}


def _last_name(node: ast.expr) -> str | None:
    """`enums.Product` 의 `Product` 처럼 점으로 이은 이름의 마지막 이름입니다."""
    match node:
        case ast.Name(id=name) | ast.Attribute(attr=name):
            return name
    return None


def _brackets(source: str) -> Iterator[dict]:
    """코드의 괄호와 그 깊이입니다. 글자와 주석 안의 괄호는 세지 않습니다."""
    depth = 0
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type != tokenize.OP or token.string not in "()[]{}":
            continue
        depth -= token.string in ")]}"
        line, start = token.start
        yield {"line": line - 1, "start": start, "end": start + 1, "kind": f"bracket{depth % _BRACKET_COLORS}"}
        depth += token.string in "([{"
