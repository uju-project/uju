"""소스 하나에서 `self.X` 를 읽거나 부르는 곳을 모읍니다."""

from __future__ import annotations

import ast


class SelfReads(ast.NodeVisitor):
    """`self.X` 와 `self.X(…)` 의 이름입니다."""

    def __init__(self, tree: ast.AST) -> None:
        #: 부르지 않고 읽기만 한 이름입니다.
        self.read: set[str] = set()
        #: 부른 이름과 그 호출이고 소스 순서입니다.
        self.calls: list[tuple[str, ast.Call]] = []
        self.visit(tree)

    @property
    def called(self) -> set[str]:
        return {name for name, _ in self.calls}

    def visit_Call(self, node: ast.Call) -> None:
        match node.func:
            case ast.Attribute(value=ast.Name(id="self"), attr=name):
                self.calls.append((name, node))
                for argument in (*node.args, *node.keywords):
                    self.visit(argument)
            case _:
                self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if isinstance(node.value, ast.Name) and node.value.id == "self":
            self.read.add(node.attr)
        self.generic_visit(node)
