"""정의가 이름으로 읽는 문자열 상수를 리터럴로 바꿉니다.

`self.policy_field(fields.AGE)` 처럼 상수의 이름으로 적은 필드와 표도 분석기가 리터럴처럼 읽게 합니다.
"""

from __future__ import annotations

import ast
import enum
from collections.abc import Collection, Mapping
from types import ModuleType
from typing import Any

from ..nameorigin import function_namespace
from ..sourcetree import parse_source
from .astscope import definition_node, locally_bound_names


def definition_tree(source: str, function: Any) -> ast.Module:
    """정의의 소스를 파싱하고 문자열 상수를 리터럴로 바꿉니다. 파싱할 수 없으면 빈 모듈입니다."""
    try:
        tree = parse_source(source)
    except SyntaxError:
        return ast.Module([], type_ignores=[])
    _inline_text_constants(tree, function_namespace(function))
    return tree


def _inline_text_constants(tree: ast.Module, namespace: Mapping[str, Any]) -> None:
    """정의 본문에서 모듈의 문자열 상수를 읽는 식을 리터럴로 바꿉니다. 받은 트리를 고칩니다.

    `namespace` 는 정의가 보는 전역 이름입니다. 정의 안에서 다시 정하는 이름은 바꾸지 않습니다.
    """
    function = definition_node(tree)
    if function is not None:
        inliner = _Inliner(namespace, locally_bound_names(tree))
        function.body = [inliner.visit(statement) for statement in function.body]


class _Inliner(ast.NodeTransformer):
    def __init__(self, namespace: Mapping[str, Any], local_names: Collection[str]) -> None:
        self.namespace = namespace
        self.local_names = local_names

    def visit_Name(self, node: ast.Name) -> ast.AST:
        return self._literal(node) or node

    def visit_Attribute(self, node: ast.Attribute) -> ast.AST:
        return self._literal(node) or self.generic_visit(node)

    def _literal(self, node: ast.expr) -> ast.expr | None:
        text = _text_value(self._object(node))
        if text is None:
            return None
        constants = [ast.Constant(item) for item in ([text] if isinstance(text, str) else text)]
        literal = constants[0] if isinstance(text, str) else ast.Tuple(constants, ast.Load())
        return ast.fix_missing_locations(ast.copy_location(literal, node))

    def _object(self, node: ast.expr) -> Any:
        """모듈 전역의 이름이나 `모듈.이름` 이 가리키는 객체입니다. 다른 식이면 `None` 입니다."""
        match node:
            case ast.Name(id=name, ctx=ast.Load()) if name not in self.local_names:
                return self.namespace.get(name)
            case ast.Attribute(value=owner, attr=name, ctx=ast.Load()):
                module = self._object(owner)
                return getattr(module, name, None) if isinstance(module, ModuleType) else None
        return None


def _text_value(value: object) -> str | tuple[str, ...] | None:
    """값이 문자열이거나 문자열만 든 튜플이면 그 값입니다. 문자열 열거형의 멤버는 그 멤버의 값으로 봅니다."""
    if isinstance(value, str) and isinstance(value, enum.Enum):
        value = value.value
    if type(value) is str:
        return value
    if type(value) is tuple and value:
        items = [_text_value(item) for item in value]
        if all(type(item) is str for item in items):
            return tuple(items)
    return None
