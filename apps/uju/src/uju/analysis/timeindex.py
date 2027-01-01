"""시간 메서드를 읽는 시점이 `t` 보다 앞인지 뒤인지 정합니다."""

from __future__ import annotations

import ast
import functools
import math
from collections import defaultdict
from fractions import Fraction
from typing import Any, NamedTuple

from ..linear import TIME, UNKNOWN, Linear, TimeRange, any_of, between, calculated, extreme_of, truncated
from ..schema import Record
from .astscope import definition_node
from .slotuses import SlotUses, slot_uses
from .timeguards import GuardMap, integer_literal

#: 값을 어림하는 연산과 그 기호입니다.
_OPERATORS = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.FloorDiv: "//", ast.Mod: "%"}


class _Span(NamedTuple):
    """`for s in range(first, last + 1)` 의 `s` 처럼 `first` 이상 `last` 이하인 정수입니다."""

    first: ast.expr
    last: ast.expr


class TimeIndexScope:
    """정의 하나에서 시점 식과 `t` 의 차이를 구합니다.

    식의 값을 `기울기 × t + [하한, 상한]` 으로 어림합니다(:class:`uju.linear.Linear`). 상수와 `t` 의 사칙연산, `%`,
    `int()`, `min()`, `max()`, 조건식, 지역 변수, `range` 를 도는 변수를 압니다. 프로퍼티와 표와 모듈 전역에서 온 값,
    `+=` 로 바꾸는 변수는 모릅니다. 모르는 값의 구간은 무한대라, 확실하지 않은 읽기를 안전하다고 하지 않습니다. 읽는
    위치를 감싼 `if t >= 12:` 나 `if t == 0: return …` 은 그 위치에서 `t` 의 범위를 좁힙니다.
    """

    def __init__(self, tree: ast.AST, *, record: Any = None) -> None:
        """`record` 에 정의가 반환하는 Record 클래스를 주면 `rec.last_month` 같은 필드의 값도 어림합니다."""
        self._tree = tree
        self._record = record
        #: 지역 변수에 대입하는 값입니다. 모르면 `None` 입니다.
        self._values: defaultdict[str, list[ast.expr | _Span | None]] = defaultdict(list)
        #: 지역 변수의 값을 만드는 식입니다. `t` 에서 나온 값인지 볼 때 씁니다.
        self._sources: defaultdict[str, list[ast.expr]] = defaultdict(list)
        for node in ast.walk(tree):
            match node:
                case ast.Assign(targets=targets, value=value):
                    for target in targets:
                        self._bind(target, value, value)
                case (
                    ast.AnnAssign(target=target, value=ast.expr() as value) | ast.NamedExpr(target=target, value=value)
                ):
                    self._bind(target, value, value)
                case ast.AugAssign(target=target, value=value):
                    self._bind(target, None, value)
                case ast.For(target=target, iter=source) | ast.comprehension(target=target, iter=source):
                    self._bind(target, _range_span(source), source)
                case ast.withitem(context_expr=source, optional_vars=ast.expr() as target):
                    self._bind(target, None, source)

    def _bind(self, target: ast.expr, value: ast.expr | _Span | None, source: ast.expr) -> None:
        match target:
            case ast.Name(id=name):
                self._values[name].append(value)
                self._sources[name].append(source)
            case ast.Tuple(elts=elements) | ast.List(elts=elements):
                for element in elements:
                    self._bind(element, None, source)
            case ast.Starred(value=inner):
                self._bind(inner, None, source)

    # ---- 시점의 관계 -----------------------------------------------------------------------------

    def depends_on_t(self, expr: ast.expr) -> bool:
        """식의 값이 `t` 에 따라 달라지는지 봅니다. `t` 에서 나온 지역 변수도 따라갑니다."""
        seen: set[str] = set()
        pending: list[ast.AST] = [expr]
        while pending:
            names = {node.id for node in ast.walk(pending.pop()) if isinstance(node, ast.Name)} - seen
            if "t" in names:
                return True
            seen |= names
            pending += [source for name in names if name in self._sources for source in self._sources[name]]
        return False

    def relation(self, expr: ast.expr, at: ast.AST | None = None) -> tuple[float, float]:
        """`식 - t` 의 최솟값과 최댓값입니다.

        `at` 에 식이 있는 호출을 주면 그 위치에서 가능한 `t` 만 봅니다. 최솟값이 1 이상이면 언제나 뒤 시점이고, 최댓값이
        -1 이하면 언제나 앞 시점입니다. 0 이 들어 있으면 같은 시점일 수 있습니다.
        """
        guard = self._guards.at(at)
        low, high = self._value(expr, guard.times).from_t(guard.times)
        if not guard.floors.isdisjoint({ast.dump(expr), ast.dump(_without_int(expr))}) and not self._reads_local(expr):
            # `if t >= E:` 안에서 `X(E)` 와 `X(int(E))` 는 `t` 보다 뒤가 아닙니다. 지역 변수가 있는 `E` 는 조건과 읽기
            # 사이에 값이 바뀔 수 있어 그렇게 보지 않습니다.
            high = min(high, 0)
        return float(low), float(high)

    def least(self, expr: ast.expr) -> float:
        """식을 계산할 때 나올 수 있는 가장 작은 값입니다. 모르면 음의 무한대입니다.

        지역 변수가 있는 식은 모르는 것으로 봅니다. `for s in range(t + 60, end)` 의 반복은 한 번도 실행되지 않을 수
        있고, `u = t + 60` 은 `if u < end:` 안에서만 쓸 수 있습니다.
        """
        if self._reads_local(expr):
            return -math.inf
        times = TimeRange()
        return float(self._value(expr, times).least(times))

    @functools.cached_property
    def _guards(self) -> GuardMap:
        return GuardMap(self._tree)

    def _reads_local(self, expr: ast.expr) -> bool:
        return any(isinstance(node, ast.Name) and node.id in self._values for node in ast.walk(expr))

    # ---- 식의 값 ---------------------------------------------------------------------------------

    def _value(self, expr: ast.expr, times: TimeRange, seen: frozenset[str] = frozenset()) -> Linear:
        """식의 값을 어림합니다. `seen` 은 값을 구하는 중인 지역 변수입니다."""

        def value(inner: ast.expr) -> Linear:
            return self._value(inner, times, seen)

        match expr:
            case ast.Constant(value=int() | float() as number) if type(number) is not bool and math.isfinite(number):
                return Linear.constant(number)
            case ast.Name(id=name):
                return self._name_value(name, times, seen)
            case ast.Attribute(value=ast.Name(id=owner), attr=field) if owner == self._record_fields.slot:
                return self._record_fields.values.get(field, UNKNOWN)
            case ast.UnaryOp(op=ast.USub(), operand=operand):
                return -value(operand)
            case ast.UnaryOp(op=ast.UAdd(), operand=operand):
                return value(operand)
            case ast.IfExp(body=body, orelse=orelse):
                return any_of([value(body), value(orelse)], times)
            case ast.BinOp(left=left, op=operator, right=right):
                return calculated(_OPERATORS.get(type(operator)), value(left), value(right))
            case ast.Call(func=ast.Name(id="int"), args=[operand], keywords=[]):
                return truncated(value(operand))
            case ast.Call(func=ast.Name(id="min" | "max" as name), args=[_, _, *_] as operands, keywords=[]):
                return extreme_of(min if name == "min" else max, [value(operand) for operand in operands], times)
        return UNKNOWN

    def _name_value(self, name: str, times: TimeRange, seen: frozenset[str]) -> Linear:
        if name == "t" and name not in self._values:
            return TIME
        if name not in self._values or name in seen:
            return UNKNOWN
        inside = seen | {name}
        found: list[Linear] = []
        for assigned in self._values[name]:
            match assigned:
                case None:
                    return UNKNOWN
                case _Span(first=first, last=last):
                    found.append(between(self._value(first, times, inside), self._value(last, times, inside), times))
                case _:
                    found.append(self._value(assigned, times, inside))
        return any_of(found, times)

    # ---- 반환하는 Record 의 필드 -----------------------------------------------------------------

    @functools.cached_property
    def _record_fields(self) -> _RecordFields:
        kinds = _scalar_fields(self._record)
        function = definition_node(self._tree) if isinstance(self._tree, ast.Module) else None
        uses = slot_uses(function, kinds) if function is not None and kinds else None
        if uses is None:
            return _RecordFields("", {})
        # 필드를 읽는 대입식은 아래에서 모르는 값으로 셉니다.
        self.__dict__["_record_fields"] = _RecordFields("", {})
        return self._bounded_fields(uses, kinds)

    def _bounded_fields(self, uses: SlotUses, kinds: dict[str, str]) -> _RecordFields:
        """필드마다 `필드 ≤ t + H` 인 `H` 를 귀납법으로 구합니다.

        시점 `t` 에서 필드의 값은 셋 가운데 하나입니다. 처음 값인 0, 앞 시점 `s` 에서 옮겨 온 값, 이 시점에 대입한
        값입니다. 앞 시점의 값은 귀납 가정에 따라 `s + H` 이하이고, `s < t` 이므로 `t + H` 보다 작습니다. 그래서 `H` 는
        0 과, 대입식마다 구한 `식 - t` 의 최댓값 가운데 가장 큰 것입니다. 최솟값은 구하지 않습니다.
        """
        if not all(self._is_past(index, at=call) for call, index in uses.carries):
            return _RecordFields("", {})
        fields: dict[str, Linear] = {}
        for name, assigned in uses.writes.items():
            high = Fraction(0)
            integral = True
            for expr in assigned:
                times = self._guards.at(expr).times
                value = self._value(expr, times)
                high = max(high, value.from_t(times)[1])
                integral = integral and value.integral
            # 정수 필드에 실수를 대입하면 0 쪽으로 잘려 음수가 커질 수 있습니다.
            if math.isfinite(high) and (integral or kinds[name] != "i"):
                fields[name] = Linear(Fraction(1), -math.inf, high, integral)
        return _RecordFields(uses.slot, fields)

    def _is_past(self, index: ast.expr, *, at: ast.AST) -> bool:
        """시점 식이 언제나 0 이상 `t - 1` 이하의 정수인지 봅니다."""
        times = self._guards.at(at).times
        value = self._value(index, times)
        return value.integral and value.least(times) >= 0 and value.from_t(times)[1] <= -1


class _RecordFields(NamedTuple):
    """반환할 Record 를 담은 지역 변수의 이름과, 값을 어림한 필드입니다."""

    slot: str
    values: dict[str, Linear]


def _scalar_fields(record: Any) -> dict[str, str]:
    """Record 의 스칼라 필드와 dtype 의 종류입니다.

    부호 없는 정수와 불리언은 넣은 값과 읽은 값이 다를 수 있어 뺍니다.
    """
    if not (isinstance(record, type) and issubclass(record, Record)):
        return {}
    return {
        name: dtype.kind for name, (dtype, shape) in record._field_info.items() if shape == () and dtype.kind in "fi"
    }


def _range_span(source: ast.expr) -> _Span | None:
    """`range(…)` 가 만드는 정수의 범위입니다. `range` 가 아니거나 간격의 부호를 모르면 `None` 입니다."""

    def shifted(expr: ast.expr, amount: int) -> ast.expr:
        return ast.BinOp(expr, ast.Add(), ast.Constant(amount))

    match source:
        case ast.Call(func=ast.Name(id="range"), args=[stop], keywords=[]):
            return _Span(ast.Constant(0), shifted(stop, -1))
        case ast.Call(func=ast.Name(id="range"), args=[start, stop, *rest], keywords=[]):
            step = integer_literal(rest[0]) if rest else 1
            if step:
                return _Span(start, shifted(stop, -1)) if step > 0 else _Span(shifted(stop, 1), start)
    return None


def _without_int(expr: ast.expr) -> ast.expr:
    """`int(…)` 를 벗깁니다. `t >= E` 이고 `t >= 0` 이면 `int(E)` 도 `t` 이하입니다."""
    match expr:
        case ast.Call(func=ast.Name(id="int"), args=[inner], keywords=[]):
            return _without_int(inner)
    return expr
