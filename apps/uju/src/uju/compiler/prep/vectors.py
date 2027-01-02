"""시나리오 축 전체를 다루는 numpy 식입니다.

시나리오마다의 값을 배열로 계산하는 정의는 레인으로 나누지 않고 계약마다 한 번 계산합니다. 그런 정의의 1차원 실수 배열과
`lane_at`, `scenario_column` 의 값을 벡터라고 합니다. 벡터의 연산은 numpy 처럼 연산마다 새 벡터를 만들고 원소를 순서대로
계산합니다. 거듭제곱만 numpy 를 부릅니다. numpy 의 벡터 거듭제곱은 libm 의 `pow` 와 값이 다를 수 있습니다.
"""

from __future__ import annotations

import contextlib
import math
from collections.abc import Callable

from ...ir import nodes as ir
from ..emit.values import T, Val, leaf_type
from .texts import Texts


class Vectors(Texts):
    """벡터를 옮기는 메서드입니다."""

    def vector(self, value: Val) -> Val | None:
        """벡터로 계산하는 값입니다. 벡터가 아니면 `None` 입니다."""
        t = value.t
        if t.kind == "vector":
            return value
        if t.kind == "array" and t.item == "f" and len(t.shape) == 1:
            return Val(value.code, T("vector", item="f", shape=t.shape, stride="1"))
        return None

    # ---- 원소마다의 연산 -------------------------------------------------------------------------

    def _elementwise(self, item: str, formula: Callable[..., str], operands: list[Val], node: ir.Node) -> Val:
        """원소마다 `formula` 로 계산한 새 벡터입니다. 스칼라와 길이가 1 인 벡터는 모든 원소에 씁니다."""
        lengths = {operand.t.shape[0] for operand in operands if operand.t.kind == "vector"}
        if len(lengths) > 1:
            lengths.discard(1)
        if len(lengths) > 1:
            raise self.fail(node, f"mixes vectors of different lengths ({sorted(lengths)})")
        out = self._new_vector(item, lengths.pop())
        with self.counted(out.t.shape[0], "s") as s:
            self.line(f"{out.code}[{s}] = {formula(*(_element(operand, s) for operand in operands))};")
        return out

    def _new_vector(self, item: str, length: int) -> Val:
        name, leaf = self.fresh("vv"), leaf_type(item)
        self.line(f"{leaf} *{name} = ({leaf} *){self.scratch(length)};")
        return Val(name, T("vector", item=item, shape=(length,), stride="1", computed=True))

    def _operand(self, value: Val, node: ir.Node) -> Val:
        """연산에 쓸 벡터나 실수 하나입니다."""
        vector = self.vector(value)
        if vector is not None:
            if vector.t.item != "f":
                raise self.fail(node, "uses a bool vector as a number")
            return vector
        if not value.t.number:
            raise self.fail(node, f"mixes a vector and a non-numeric value ({value.t.kind})")
        return self.temp(self.to_kind(value, "f"), "vs")

    def unary(self, op: str, operand: Val, node: ir.Node) -> Val:
        if self.vector(operand) is None:
            return super().unary(op, operand, node)
        vector = self._operand(operand, node)
        return vector if op == "+" else self._elementwise("f", "-{}".format, [vector], node)

    def binary(self, op: str, left: Val, right: Val, node: ir.Node) -> Val:
        if self.vector(left) is None and self.vector(right) is None:
            return super().binary(op, left, right, node)
        if op == "**":
            return self._power(left, right, node)
        if op not in ("+", "-", "*", "/"):
            raise self.fail(node, f"The vector operation {op} cannot be compiled")
        operands = [self._operand(left, node), self._operand(right, node)]
        return self._elementwise("f", f"{{}} {op} {{}}".format, operands, node)

    def _power(self, base: Val, exponent: Val, node: ir.Node) -> Val:
        """`벡터 ** 스칼라` 입니다.

        numpy 는 배열이 메모리에 붙어 있는지에 따라 다른 루프로 계산합니다. 연산이 새로 만든 벡터만 해석기의 배열과 같은
        모양입니다.
        """
        if not base.t.computed:
            raise self.fail(node, "the base of a vector power is not a vector newly made by an operation")
        if exponent.t.kind not in ("f", "i") or exponent.t.maybe_int:
            raise self.fail(node, "the exponent of a vector must be a float or an integer")
        power, whole = self._operand(exponent, node), int(exponent.t.kind == "i")
        out = self._new_vector("f", base.t.shape[0])
        self.line(f"uju_p_vector_pow(ctx, {base.code}, {base.t.shape[0]}, {power.code}, {whole}, {out.code});")
        return out

    def compare(self, op: str, left: Val, right: Val, node: ir.Node) -> Val:
        if self.vector(left) is None and self.vector(right) is None:
            return super().compare(op, left, right, node)
        operands = [self._operand(left, node), self._operand(right, node)]
        return self._elementwise("b", f"{{}} {op} {{}}".format, operands, node)

    def np_maximum(self, a: Val, b: Val, node: ir.Call) -> Val:
        if self.vector(a) is None and self.vector(b) is None:
            return super().np_maximum(a, b, node)
        operands = [self._operand(a, node), self._operand(b, node)]
        return self._elementwise("f", "uju_p_np_maximum(ctx, {}, {})".format, operands, node)

    def call_numpy_where(self, node: ir.Call) -> Val:
        test, a, b = self.arguments(node, 3)
        chosen = [self.vector(a), self.vector(b)]
        if test.t.kind != "vector" and chosen == [None, None]:
            raise self.fail(node, "np.where on scalars returns a 0-D array")
        if chosen == [None, None] and "f" not in (a.t.kind, b.t.kind):
            raise self.fail(node, "np.where on integers returns an integer array")
        if (test.t.kind, test.t.item) != ("vector", "b"):
            test = self.truth(test)
        operands = [test, self._operand(a, node), self._operand(b, node)]
        return self._elementwise("f", "{} ? {} : {}".format, operands, node)

    def call_builtins_len(self, node: ir.Call) -> Val:
        (value,) = self.arguments(node, 1)
        if value.t.kind not in ("array", "vector"):
            raise self.fail(node, f"len() of a value of kind {value.t.kind}")
        return self.constant(value.t.shape[0])

    # ---- 시나리오 축 -----------------------------------------------------------------------------

    def call_uju_lane_at(self, node: ir.Call) -> Val:
        """`lane_at(배열, *인덱스)` 입니다. `배열[:, 인덱스…]` 을 가리키고, 인덱스가 범위 밖이면 0 인 벡터입니다."""
        array, *indices = self.arguments(node)
        rest = self._lane_shape(array, indices, node)
        index, inside = self.guarded_index(rest, indices, node)
        name, place, stride = self.fresh("lp"), f"{array.code} + ({index.code})", str(math.prod(rest))
        if inside is None:
            self.line(f"const double *{name} = {place};")
        else:
            step = self.fresh("ls")
            self.line(f"const double *{name} = ({inside}) ? {place} : uju_vector_zero;")
            self.line(f"const int64_t {step} = ({inside}) ? {stride} : 0;")
            stride = step
        return Val(name, T("vector", item="f", shape=array.t.shape[:1], stride=stride))

    def stmt_effect(self, node: ir.Effect) -> None:
        match node.call:
            case ir.Call(function="uju.lane_put") as call:
                self._lane_put(call)
            case _:
                super().stmt_effect(node)

    def _lane_put(self, call: ir.Call) -> None:
        """`lane_put(배열, *인덱스, 값)` 입니다. 인덱스가 범위 밖이면 쓰지 않습니다."""
        array, *indices, value = self.arguments(call)
        self.require_writable(array, call)
        index, inside = self.guarded_index(self._lane_shape(array, indices, call), indices, call)
        self._store_lanes(array, index, self._operand(value, call), call, inside=inside)

    def store_slices(self, array: Val, items: tuple[ir.Node, ...], value: Val, node: ir.Node, *, op: str = "") -> None:
        """`x[:, i, …] = 벡터` 를 더합니다."""
        if op:
            raise self.fail(node, "an augmented assignment to a slice")
        if value.t.kind != "vector" and not (value.t.kind == "array" and _selects_lanes(items)):
            super().store_slices(array, items, value, node)
            return
        vector = self.vector(value)
        if vector is None or not _selects_lanes(items):
            raise self.fail(node, "a scenario slice takes the form `x[:, i, …]` and a 1-D float array")
        indices = [self.expr(item) for item in items[1:]]
        index = self.element_index(self._lane_shape(array, indices, node), indices, node)
        self._store_lanes(array, index, self._operand(vector, node), node)

    def _lane_shape(self, array: Val, indices: list[Val], node: ir.Node) -> tuple[int, ...]:
        """시나리오 축 뒤의 모양입니다. 인덱스는 그 축마다 하나여야 합니다."""
        if array.t.kind != "array" or array.t.item != "f":
            raise self.fail(node, "a scenario slice of a value that is not a float array")
        if len(indices) != len(array.t.shape) - 1:
            raise self.fail(node, "the number of indices differs from the dimensions after the scenario axis")
        return array.t.shape[1:]

    def _store_lanes(self, array: Val, index: Val, value: Val, node: ir.Node, *, inside: str | None = None) -> None:
        """모든 시나리오의 `index` 번째 원소에 벡터나 스칼라를 씁니다. `inside` 가 거짓이면 쓰지 않습니다."""
        lanes, stride = array.t.shape[0], math.prod(array.t.shape[1:])
        if value.t.kind == "vector" and value.t.shape[0] not in (lanes, 1):
            raise self.fail(node, f"writes a vector of length {value.t.shape[0]} to {lanes} scenarios")
        first = self.temp(index, "vf").code
        guard = contextlib.nullcontext() if inside is None else self.block(f"if ({inside})")
        with guard, self.counted(lanes, "s") as s:
            self.line(f"{array.code}[({first}) + {s} * {stride}] = {_element(value, s)};")


def _element(value: Val, s: str) -> str:
    """벡터의 `s` 번째 원소입니다. 스칼라는 그대로입니다."""
    if value.t.kind != "vector":
        return value.code
    if value.t.shape == (1,):
        return f"{value.code}[0]"
    return f"{value.code}[{s}]" if value.t.stride == "1" else f"{value.code}[{s} * {value.t.stride}]"


def _selects_lanes(items: tuple[ir.Node, ...]) -> bool:
    """`x[:, i, …]` 의 인덱스인지입니다."""
    match items:
        case (ir.Slice(lower=None, upper=None, step=None), *rest):
            return not rest or ir.selects_element(tuple(rest))
    return False
