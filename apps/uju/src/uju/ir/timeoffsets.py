"""시간 메서드를 읽는 시점과 `t` 의 차이를 IR 에서 구합니다."""

from __future__ import annotations

import functools
import math
from collections import defaultdict
from typing import NamedTuple

from ..linear import TIME, UNKNOWN, Bound, Linear, TimeRange, any_of, between, calculated, extreme_of, truncated
from . import nodes as ir

#: `t` 는 0 이상입니다.
_TIMES = TimeRange()


class _Span(NamedTuple):
    """`for s in range(first, last + 1)` 의 `s` 처럼 `first` 이상 `last` 이하인 정수입니다."""

    first: ir.Node
    last: ir.Node


class TimeOffsets:
    """시간 메서드 하나에서 시점 식과 `t` 의 차이를 구합니다.

    식의 값을 `기울기 × t + [하한, 상한]` 으로 어림합니다(:class:`uju.linear.Linear`). 상수와 `t` 의 사칙연산, `%`,
    `int()`, `min()`, `max()`, 조건식, 지역 변수, `range` 를 도는 변수를 압니다. 모르는 값의 구간은 무한대입니다.
    """

    def __init__(self, definition: ir.Definition) -> None:
        self.definition = definition

    def relation(self, index: ir.Node) -> tuple[Bound, Bound]:
        """`시점 - t` 의 최솟값과 최댓값입니다."""
        return self._value(index, frozenset()).from_t(_TIMES)

    @functools.cached_property
    def _assigned(self) -> defaultdict[str, list[ir.Node | _Span | None]]:
        """지역 변수에 대입하는 값입니다. 모르면 `None` 입니다."""
        found: defaultdict[str, list[ir.Node | _Span | None]] = defaultdict(list)
        for node in ir.walk(self.definition.body):
            match node:
                case ir.Assign(target=ir.Local(name=name), value=value):
                    found[name].append(value)
                case ir.AugAssign(target=ir.Local(name=name)):
                    found[name].append(None)
                case ir.ForRange(var=name) | ir.Gather(var=name):
                    found[name].append(_range_span(node))
        return found

    def _value(self, node: ir.Node, seen: frozenset[str]) -> Linear:
        """식의 값을 어림합니다. `seen` 은 값을 구하는 중인 지역 변수입니다."""

        def value(inner: ir.Node) -> Linear:
            return self._value(inner, seen)

        match node:
            case ir.Const(value=int() | float() as number) | ir.Global(value=int() | float() as number) if (
                not isinstance(number, bool) and math.isfinite(number)
            ):
                return Linear.constant(number)
            case ir.Local(name=name):
                return self._local(name, seen)
            case ir.Unary(op="-", operand=operand):
                return -value(operand)
            case ir.Unary(op="+", operand=operand):
                return value(operand)
            case ir.Choose(body=body, orelse=orelse):
                return any_of([value(body), value(orelse)], _TIMES)
            case ir.Binary(op=op, left=left, right=right):
                return calculated(op, value(left), value(right))
            case ir.Call(function="builtins.int", args=(operand,)):
                return truncated(value(operand))
            case ir.Call(function="builtins.min" | "builtins.max", args=(_, _, *_) as operands):
                return extreme_of(node.target, [value(operand) for operand in operands], _TIMES)
        return UNKNOWN

    def _local(self, name: str, seen: frozenset[str]) -> Linear:
        if name == "t" and name not in self._assigned:
            return TIME
        if name not in self._assigned or name in seen:
            return UNKNOWN
        inside = seen | {name}
        found: list[Linear] = []
        for assigned in self._assigned[name]:
            match assigned:
                case None:
                    return UNKNOWN
                case _Span(first=first, last=last):
                    found.append(between(self._value(first, inside), self._value(last, inside), _TIMES))
                case _:
                    found.append(self._value(assigned, inside))
        return any_of(found, _TIMES)


def _range_span(node: ir.ForRange | ir.Gather) -> _Span | None:
    """`range(…)` 가 만드는 정수의 범위입니다. 간격의 부호를 모르면 `None` 입니다."""

    def shifted(bound: ir.Node, amount: int) -> ir.Node:
        return ir.Binary(node.line, "+", bound, ir.Const(node.line, amount))

    match node.step:
        case ir.Const(value=int(step)) if step > 0:
            return _Span(node.start, shifted(node.stop, -1))
        case ir.Const(value=int(step)) if step < 0:
            return _Span(shifted(node.stop, 1), node.start)
    return None
