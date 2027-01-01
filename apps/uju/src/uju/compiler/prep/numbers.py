"""해석기와 같은 값을 내는 수의 연산입니다.

해석기가 계산하는 수에는 파이썬의 수와 numpy 스칼라가 섞여 있고, 둘은 몇몇 경우에 값이 다릅니다. 예를 들어 정수가
64비트를 넘으면 파이썬은 큰 정수를 만들고 numpy 는 넘친 값을 냅니다. C 는 값이 어느 쪽인지 모르므로 이런 경우를 모두
해석기에 넘깁니다. 정수 넘침, 0 으로 나누기, 음수의 거듭제곱이 그렇습니다. 확인하고 넘기는 런타임 함수의 이름은 `uju_p_`
로 시작합니다.

C 에서 실수로 계산하는 값도 해석기에서는 정수일 수 있습니다. 분기마다 정수와 실수를 대입한 이름이나, `default=0` 으로
읽은 값이 그렇습니다. 이런 값(`T.maybe_int`)끼리 계산할 때는 정수로 계산한 값과 같은지도 확인합니다.
"""

from __future__ import annotations

import dataclasses
import math

from ...ir import nodes as ir
from ..emit.gathers import Gathers
from ..emit.values import T, Val, c_float
from ..failures import CompileError

#: 정수 연산의 런타임 함수입니다.
_INTEGER_FUNCTIONS = {"+": "add", "-": "sub", "*": "mul"}
#: 실패할 수 있는 실수 연산의 런타임 함수입니다.
_FLOAT_FUNCTIONS = {"/": "div_f", "//": "floordiv_f", "%": "mod_f", "**": "pow_f"}
#: 실수로 바꿔도 값이 그대로인 정수의 상한입니다.
_EXACT = 2**53


class Numbers(Gathers):
    """수를 옮기는 메서드입니다."""

    def checked(self, function: str, arguments: str, node: ir.Node, detail: str, *, lane: bool) -> str:
        return f"uju_p_{function}(ctx, {arguments})"

    # ---- 타입 ------------------------------------------------------------------------------------

    def common_type(self, left: T, right: T, node: ir.Node) -> T:
        t = super().common_type(left, right, node)
        if left.kind != right.kind and "b" in (left.kind, right.kind):
            raise self.fail(node, "mixes a bool and a number")
        maybe_int = t.kind == "f" and (left.kind != right.kind or left.maybe_int or right.maybe_int)
        return dataclasses.replace(t, maybe_int=maybe_int)

    def to_kind(self, value: Val, kind: str) -> Val:
        if kind != "f" or value.t.kind not in ("i", "b"):
            return super().to_kind(value, kind)
        t = T("f", maybe_int=True)
        if value.known:
            number = int(value.const)
            if abs(number) > _EXACT:
                raise CompileError(f"{self.name}: mixes the integer {number}, which exceeds 2^53, with a float")
            return Val(c_float(number), t, float(number))
        if value.t.kind == "b":
            return Val(f"((double)({value.code}))", t)
        return Val(f"uju_p_int_to_f(ctx, {value.code})", t)

    def cast_int(self, value: Val, node: ir.Node) -> Val:
        if value.known and math.isfinite(value.const):
            return super().cast_int(value, node)
        return Val(self.checked("cast_f", value.code, node, "", lane=False), T("i"))

    def integer_index(self, index: Val, node: ir.Node) -> Val:
        if index.t.kind == "b":
            raise self.fail(node, "a bool index is a mask in numpy")
        return super().integer_index(index, node)

    def load(self, array: Val, index: Val, *, inside: str | None = None, uniform: bool = False) -> Val:
        if inside is None or array.t.item not in ("i", "b"):
            return super().load(array, index, inside=inside, uniform=uniform)
        # `at` 은 정수 배열에서도 범위 밖이면 실수 0.0 을 반환합니다.
        place = f"(({inside}) ? {array.code}[{index.code}] : uju_p_at_miss(ctx))"
        return self.from_leaf(place, array.t.item)

    # ---- 연산 ------------------------------------------------------------------------------------

    def unary(self, op: str, operand: Val, node: ir.Node) -> Val:
        t = operand.t
        if t.kind == "b":
            raise self.fail(node, f"unary {op} on a bool differs between Python and numpy")
        if op == "+" or operand.known or not (t.kind == "i" or t.maybe_int):
            return super().unary(op, operand, node)
        return Val(f"uju_p_neg_{t.kind}(ctx, {operand.code})", t)

    def binary(self, op: str, left: Val, right: Val, node: ir.Node) -> Val:
        if left.t.kind == right.t.kind == "b":
            raise self.fail(node, "arithmetic between bools differs between Python and numpy")
        return super().binary(op, left, right, node)

    def arithmetic(self, op: str, left: Val, right: Val, node: ir.Node) -> Val:
        if left.t.kind == "i":
            if op not in _INTEGER_FUNCTIONS:
                return super().arithmetic(op, left, right, node)
            return Val(f"uju_p_{_INTEGER_FUNCTIONS[op]}(ctx, {left.code}, {right.code})", T("i"))
        if not (left.t.maybe_int and right.t.maybe_int) or op == "/":
            return Val(_float_operation(op, left.code, right.code), T("f"))
        t = T("f", maybe_int=True)
        a, b = self.in_order(left).code, self.in_order(right).code
        if op == "**":
            return Val(f"uju_p_whole_pow(ctx, {a}, {b})", t)
        return Val(f"uju_p_whole(ctx, {a}, {b}, {_float_operation(op, a, b)})", t)

    # ---- 함수 ------------------------------------------------------------------------------------

    def expr_index(self, node: ir.Index) -> Val:
        match node.value:
            case ir.Call(function="calendar.monthrange") as call:
                return self._monthrange(call, node)
            case _:
                return super().expr_index(node)

    def _monthrange(self, call: ir.Call, node: ir.Index) -> Val:
        """`calendar.monthrange(연, 월)[위치]` 입니다. 위치 0 은 첫날의 요일이고 1 은 그달의 날 수입니다."""
        year, month = self.arguments(call, 2)
        if not year.t.kind == month.t.kind == "i":
            raise self.fail(node, "an argument of calendar.monthrange is not an integer")
        which = self.expr(node.items[0]) if len(node.items) == 1 else None
        if which is None or not which.known or which.t.kind != "i" or not -2 <= which.const < 2:
            raise self.fail(node, "the index of calendar.monthrange must be the constant 0 or 1")
        return Val(f"uju_p_monthrange(ctx, {year.code}, {month.code}, {which.const % 2})", T("i"))

    def float_of(self, value: Val, node: ir.Call) -> Val:
        if value.known:
            return super().float_of(value, node)
        code = value.code if self.number(value, node).t.kind == "f" else f"((double)({value.code}))"
        return Val(code, T("f"))

    def call_builtins_abs(self, node: ir.Call) -> Val:
        (value,) = self.arguments(node, 1)
        if self.number(value, node).t.kind == "b":
            raise self.fail(node, "abs() of a bool differs between Python and numpy")
        return Val(f"uju_p_abs(ctx, {value.code})" if value.t.kind == "i" else f"fabs({value.code})", value.t)

    def extreme(self, name: str, left: Val, right: Val, node: ir.Node) -> Val:
        if "b" in (left.t.kind, right.t.kind):
            raise self.fail(node, f"{name}() of a bool differs between Python and numpy")
        t = self.common_type(left.t, right.t, node)
        return Val(super().extreme(name, left, right, node).code, t)

    def rounded(self, node: ir.Call, function: str) -> Val:
        value, digits = self.arguments(node, 2)
        # 값이 정수일 수 있으면 배율을 곱한 값도 정수로 계산한 것과 같아야 합니다.
        whole = int(self.number(value, node).t.kind != "f" or value.t.maybe_int)
        value, digits = self.to_kind(value, "f"), self.whole(digits, node)
        return Val(f"uju_p_{function}(ctx, {value.code}, {digits.code}, {whole})", T("f"))


def _float_operation(op: str, a: str, b: str) -> str:
    function = _FLOAT_FUNCTIONS.get(op)
    return f"({a} {op} {b})" if function is None else f"uju_p_{function}(ctx, {a}, {b})"
