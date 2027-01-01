"""`if t >= 12:` 같은 조건이 그 안에서 보장하는 `t` 의 범위를 구합니다."""

from __future__ import annotations

import ast
import dataclasses
import math
from collections.abc import Sequence
from fractions import Fraction

from ..linear import Bound, TimeRange

_FLIPPED = {ast.Lt: ast.Gt, ast.Gt: ast.Lt, ast.LtE: ast.GtE, ast.GtE: ast.LtE, ast.Eq: ast.Eq, ast.NotEq: ast.NotEq}
_NEGATED = {ast.Lt: ast.GtE, ast.GtE: ast.Lt, ast.Gt: ast.LtE, ast.LtE: ast.Gt, ast.Eq: ast.NotEq, ast.NotEq: ast.Eq}


@dataclasses.dataclass(frozen=True)
class Guard:
    """소스의 한 위치에서 `t` 에 대해 언제나 참인 것입니다."""

    low: Bound = Fraction(0)
    high: Bound = math.inf
    #: `t >= E` 가 참인 식 `E` 의 `ast.dump` 입니다.
    floors: frozenset[str] = frozenset()

    @property
    def times(self) -> TimeRange:
        # 조건이 서로 어긋나 실행되지 않는 위치에서는 범위를 좁히지 않습니다.
        return TimeRange(self.low, self.high) if self.low <= self.high else TimeRange()

    def when(self, test: ast.expr, truth: bool) -> Guard:
        """조건 `test` 의 결과가 `truth` 인 쪽에서 보장하는 것을 더합니다. 알아보지 못하는 조건이면 그대로입니다."""
        match test:
            case ast.UnaryOp(op=ast.Not(), operand=operand):
                return self.when(operand, not truth)
            case ast.BoolOp(op=operator, values=values) if isinstance(operator, ast.And) == truth:
                # `and` 가 참이거나 `or` 가 거짓이면 모든 항의 결과가 같습니다. 반대쪽은 어느 항 때문인지 모릅니다.
                guard = self
                for value in values:
                    guard = guard.when(value, truth)
                return guard
            case ast.Compare(left=ast.Name(id="t"), ops=[operator], comparators=[other]):
                return self._compared(type(operator), other, truth)
            case ast.Compare(left=other, ops=[operator], comparators=[ast.Name(id="t")]):
                return self._compared(_FLIPPED.get(type(operator)), other, truth)
        return self

    def _compared(self, operator: type[ast.cmpop] | None, other: ast.expr, truth: bool) -> Guard:
        """`t <operator> other` 의 결과가 `truth` 인 쪽입니다."""
        if operator not in _NEGATED:
            return self
        if not truth:
            operator = _NEGATED[operator]
        bound = integer_literal(other)
        if bound is None:
            at_least = operator in (ast.Gt, ast.GtE, ast.Eq)
            return dataclasses.replace(self, floors=self.floors | {ast.dump(other)}) if at_least else self
        low, high = self.low, self.high
        if operator in (ast.Gt, ast.GtE, ast.Eq):
            low = max(low, Fraction(bound + (operator is ast.Gt)))
        if operator in (ast.Lt, ast.LtE, ast.Eq):
            high = min(high, Fraction(bound - (operator is ast.Lt)))
        if operator is ast.NotEq:
            # 범위의 끝과 다를 때만 좁힐 수 있습니다.
            low, high = low + (low == bound), high - (high == bound)
        return dataclasses.replace(self, low=low, high=high)


def integer_literal(expr: ast.expr) -> int | None:
    """`12` 나 `-1` 처럼 적은 정수입니다."""
    match expr:
        case ast.Constant(value=int(value)) if not isinstance(value, bool):
            return value
        case ast.UnaryOp(op=ast.USub(), operand=ast.Constant(value=int(value))) if not isinstance(value, bool):
            return -value
    return None


class GuardMap(ast.NodeVisitor):
    """소스의 노드마다 그 위치의 :class:`Guard` 를 구합니다. `if`, 조건식, 먼저 끝나는 가지를 알아봅니다."""

    def __init__(self, tree: ast.AST) -> None:
        self._guards: dict[int, Guard] = {}
        self._here = Guard()
        self.visit(tree)

    def at(self, node: ast.AST) -> Guard:
        return self._guards.get(id(node), Guard())

    def visit(self, node: ast.AST) -> None:
        self._guards[id(node)] = self._here
        super().visit(node)

    def generic_visit(self, node: ast.AST) -> None:
        for _, value in ast.iter_fields(node):
            if isinstance(value, ast.AST):
                self.visit(value)
            elif isinstance(value, list):
                self._visit_block([item for item in value if isinstance(item, ast.AST)], self._here)

    def _visit_block(self, nodes: Sequence[ast.AST], guard: Guard) -> None:
        """차례로 실행하는 문장을 봅니다. `if t == 0: return …` 다음 문장에서는 그 조건이 거짓입니다."""
        outside = self._here
        self._here = guard
        for node in nodes:
            self.visit(node)
            if isinstance(node, ast.If):
                if _ends(node.body):
                    self._here = self._here.when(node.test, False)
                elif _ends(node.orelse):
                    self._here = self._here.when(node.test, True)
        self._here = outside

    def visit_If(self, node: ast.If) -> None:
        self.visit(node.test)
        self._visit_block(node.body, self._here.when(node.test, True))
        self._visit_block(node.orelse, self._here.when(node.test, False))

    def visit_IfExp(self, node: ast.IfExp) -> None:
        self.visit(node.test)
        self._visit_block([node.body], self._here.when(node.test, True))
        self._visit_block([node.orelse], self._here.when(node.test, False))


def _ends(block: Sequence[ast.stmt]) -> bool:
    return bool(block) and isinstance(block[-1], (ast.Return, ast.Raise))
