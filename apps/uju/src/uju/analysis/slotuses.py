"""정의가 반환할 Record 를 본문에서 어떻게 쓰는지 모읍니다."""

from __future__ import annotations

import ast
from collections.abc import Collection
from typing import NamedTuple

from ..callforms import CARRY_INTO, RETURN_VALUE


class SlotUses(NamedTuple):
    """`rec = return_value(…)` 로 받은 Record 를 쓰는 곳입니다."""

    #: Record 를 담은 지역 변수의 이름입니다.
    slot: str
    #: `carry_into(rec, self.X(s))` 호출과 그 시점 식 `s` 입니다. `X` 는 정의 자신입니다.
    carries: list[tuple[ast.Call, ast.expr]]
    #: 필드마다 대입하는 식입니다. `+=` 처럼 다른 방법으로도 쓰는 필드는 없습니다.
    writes: dict[str, list[ast.expr]]


def slot_uses(function: ast.FunctionDef | ast.AsyncFunctionDef, fields: Collection[str]) -> SlotUses | None:
    """`fields` 에 쓰는 값을 모두 알 수 있으면 모아 반환합니다. 본문 밖에서 필드를 바꿀 수 있으면 `None` 입니다."""
    for statement in function.body:
        match statement:
            case ast.Assign(targets=[ast.Name(id=slot)], value=ast.Call(func=ast.Name(id=name), args=[] | [_])) if (
                name == RETURN_VALUE and not statement.value.keywords
            ):
                visitor = _SlotVisitor(function.name, slot, statement, fields)
                try:
                    for other in function.body:
                        visitor.visit(other)
                except _UntraceableError:
                    return None
                writes = {name: found for name, found in visitor.writes.items() if name not in visitor.unclear}
                return SlotUses(slot, visitor.carries, writes)
    return None


class _UntraceableError(Exception):
    """필드에 쓰는 값을 다 알 수 없는 본문입니다."""


class _SlotVisitor(ast.NodeVisitor):
    """허용한 방법으로만 쓰는지 검사합니다.

    그 밖의 곳에서 Record 나 `self` 를 쓰면 :class:`_UntraceableError` 입니다.
    """

    def __init__(self, own_name: str, slot: str, created: ast.Assign, fields: Collection[str]) -> None:
        self.own_name = own_name
        self.slot = slot
        self.created = created
        self.fields = fields
        self.carries: list[tuple[ast.Call, ast.expr]] = []
        self.writes: dict[str, list[ast.expr]] = {name: [] for name in fields}
        #: 대입 말고 다른 방법으로도 쓰는 필드입니다.
        self.unclear: set[str] = set()

    def _give_up(self, node: ast.AST) -> None:
        raise _UntraceableError

    # 이름의 뜻을 바꾸는 문장입니다. 그 안의 `rec` 와 `t` 는 정의의 것이 아닐 수 있습니다.
    visit_FunctionDef = visit_AsyncFunctionDef = visit_Lambda = visit_ClassDef = _give_up
    visit_Import = visit_ImportFrom = visit_Global = visit_Nonlocal = visit_Match = _give_up

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        if node.name in (self.slot, "t"):
            raise _UntraceableError
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        # 허용한 방법으로 쓴 이름은 아래 메서드가 처리하므로 여기로 오지 않습니다.
        if node.id in (self.slot, "self", RETURN_VALUE) or (node.id == "t" and not isinstance(node.ctx, ast.Load)):
            raise _UntraceableError

    def visit_Return(self, node: ast.Return) -> None:
        match node.value:
            case None | ast.Name(id=self.slot):
                return
        raise _UntraceableError

    def visit_Assign(self, node: ast.Assign) -> None:
        if node is self.created:
            for argument in node.value.args:
                self.visit(argument)
            return
        for target in node.targets:
            match target:
                case ast.Attribute(value=ast.Name(id=self.slot), attr=field) if field in self.fields:
                    self.writes[field].append(node.value)
                case _:
                    self.visit(target)
        self.visit(node.value)

    def visit_Expr(self, node: ast.Expr) -> None:
        match node.value:
            case ast.Call(
                func=ast.Name(id=name),
                args=[
                    ast.Name(id=self.slot),
                    ast.Call(
                        func=ast.Attribute(value=ast.Name(id="self"), attr=self.own_name), args=[index], keywords=[]
                    ),
                ],
                keywords=[],
            ) if name == CARRY_INTO:
                self.carries.append((node.value, index))
                self.visit(index)
            case _:
                self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        match node:
            case ast.Attribute(value=ast.Name(id=self.slot), attr=field):
                if field in self.fields and not isinstance(node.ctx, ast.Load):
                    self.unclear.add(field)
            case ast.Attribute(value=ast.Name(id="self"), attr=name) if name != self.own_name:
                pass
            case ast.Attribute(
                value=ast.Call(func=ast.Attribute(value=ast.Name(id="self"), attr=self.own_name)) as other,
                attr=field,
                ctx=ast.Load(),
            ) if field in self.fields:
                # 앞 시점의 Record 에서 스칼라 필드를 읽기만 합니다.
                for argument in (*other.args, *other.keywords):
                    self.visit(argument)
            case _:
                self.generic_visit(node)
