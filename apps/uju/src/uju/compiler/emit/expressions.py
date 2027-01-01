"""IR 의 식을 C 식으로 옮깁니다.

`expr_<노드 종류>` 가 노드 하나를, `call_<모듈>_<함수>` 가 함수 호출 하나를 옮깁니다. 정의·입력 읽기처럼 프로그램마다
다른 식은 커널(:mod:`uju.compiler.kernel`)과 준비 프로그램(:mod:`uju.compiler.prep.emitter`)이 옮깁니다.
"""

from __future__ import annotations

import contextlib
import dataclasses
import math
import operator
from collections.abc import Callable, Iterator
from typing import Any

import numpy as np

from ...ir import nodes as ir
from ...ir.vocabulary import REAL_FUNCTIONS
from .storage import Storage
from .values import T, Val, declare, letter, select

_FOLDABLE: dict[str, Callable[[Any, Any], Any]] = {"+": operator.add, "-": operator.sub, "*": operator.mul}
#: 정수의 비트와 bool 의 연산입니다.
_BIT_OPERATIONS = frozenset("&|^")
#: C 의 연산자와 뜻이 달라 런타임 함수로 계산하는 연산입니다. 함수의 이름과, 정수일 때 실패하는 이유입니다.
_RUNTIME_OPERATIONS = {
    "//": ("floordiv", "integer division or modulo by zero"),
    "%": ("mod", "integer division or modulo by zero"),
    "**": ("pow", "Integers to negative integer powers are not allowed."),
}
_COMPARISONS: dict[str, Callable[[Any, Any], bool]] = {
    "==": operator.eq,
    "!=": operator.ne,
    "<": operator.lt,
    "<=": operator.le,
    ">": operator.gt,
    ">=": operator.ge,
}
#: `np.zeros` 가 받는 자료형과 원소의 종류입니다. 모두 원소 하나가 8바이트의 스칼라 하나와 같은 값입니다.
_ZEROS_KINDS = {np.dtype(np.float64): "f", np.dtype(np.int64): "i", np.dtype(np.bool_): "b"}
#: 문장이나 대입의 값으로만 쓰는 함수입니다.
_NOT_EXPRESSIONS = {
    "uju.text_array": "text_array is accepted only when assigned to a local name",
    "uju.put": "put is used only as a statement",
    "uju.lane_put": "lane_put is used only as a statement",
    "uju.carry_into": "carry_into is used only as a statement",
}


class Expressions(Storage):
    """식을 옮기는 메서드입니다."""

    def expr(self, node: ir.Node) -> Val:
        method = getattr(self, f"expr_{ir.kind_name(node)}", None)
        if method is None:
            raise self.fail(node, f"This expression cannot be compiled: {type(node).__name__}")
        return method(node)

    def probe(self, node: ir.Node) -> Val:
        """식의 타입만 봅니다. 쓴 줄은 버립니다."""
        with self.discarded():
            return self.expr(node)

    # ---- 프로그램마다 다른 식 --------------------------------------------------------------------

    def is_uniform(self, node: ir.Node) -> bool:
        """레인 Record 에서 모든 레인이 같은 값을 읽는 식인지입니다."""
        return False

    def read_property(self, node: ir.ModelRead) -> Val:
        """프로퍼티의 값입니다."""
        raise NotImplementedError

    def read_time(self, node: ir.ModelRead, index: Val) -> Val:
        """시간 메서드의 `index` 시점 값입니다."""
        raise NotImplementedError

    # ---- 상수와 이름 -----------------------------------------------------------------------------

    def expr_const(self, node: ir.Const) -> Val:
        return self.constant(node.value)

    def expr_global(self, node: ir.Global) -> Val:
        if isinstance(node.value, np.ndarray):
            raise self.fail(node, f"Module array {node.name} cannot be compiled")
        return self.constant(node.value)

    def expr_pack(self, node: ir.Pack) -> Val:
        values = [self.expr(item) for item in node.items]
        if not all(value.known for value in values):
            raise self.fail(node, "a tuple must hold constants only")
        return self.constant(tuple(value.const for value in values))

    def expr_model_read(self, node: ir.ModelRead) -> Val:
        name = node.name
        if not node.called:
            if self.unit.is_time_method(name):
                raise self.fail(node, "reads a time method without a time")
            return self.read_property(node)
        if node.index is None:
            raise self.fail(node, "a time method called without a time")
        if not self.unit.is_time_method(name):
            raise self.fail(node, "calls a property with a time")
        return self.read_time(node, self.integer_index(self.expr(node.index), node))

    # ---- 배열과 Record ---------------------------------------------------------------------------

    def expr_field(self, node: ir.Field) -> Val:
        record = self.expr(node.value)
        return self.field_value(record, self.field_of(record, node.name, node), node, uniform=self.is_uniform(node))

    def expr_index(self, node: ir.Index) -> Val:
        return self.item(self.expr(node.value), node)

    def item(self, base: Val, node: ir.Index) -> Val:
        """`base[…]` 의 값입니다."""
        if base.t.kind == "tuple":
            return self._tuple_item(base, node)
        if base.t.kind != "array":
            raise self.fail(node, f"an index on a value that is not an array ({base.t.kind})")
        if not ir.selects_element(node.items):
            raise self.fail(node, "a slice read cannot be compiled (slices are accepted only as assignment targets)")
        indices = [self.expr(item) for item in node.items]
        shape = base.t.shape
        if len(indices) > len(shape):
            raise self.fail(node, "more indices than array dimensions")
        if len(indices) < len(shape):
            return self.partial_array(base, indices, node)
        return self.load(base, self.element_index(shape, indices, node), uniform=self.is_uniform(node))

    def _tuple_item(self, base: Val, node: ir.Index) -> Val:
        if len(node.items) != 1:
            raise self.fail(node, "a tuple constant takes one index")
        index = self.expr(node.items[0])
        if not (index.known and index.t.kind == "i" and -len(base.const) <= index.const < len(base.const)):
            raise self.fail(node, "the index of a tuple constant must be a constant inside the tuple")
        return self.constant(base.const[index.const])

    def partial_array(self, base: Val, indices: list[Val], node: ir.Node) -> Val:
        """앞의 축만 고른 배열입니다. 원래 배열의 한 부분을 가리킵니다."""
        if any(index.t.lane for index in indices):
            raise self.fail(node, "the index of a partial array is a lane value")
        chosen, rest = base.t.shape[: len(indices)], base.t.shape[len(indices) :]
        start = self.element_index(chosen, indices, node)
        code = f"({base.code} + ({start.code}) * {math.prod(rest)})"
        return Val(code, dataclasses.replace(base.t, shape=rest), borrowed=base.borrowed)

    # ---- 연산 ------------------------------------------------------------------------------------

    def expr_unary(self, node: ir.Unary) -> Val:
        operand = self.expr(node.operand)
        if node.op == "not":
            truth = self.truth(operand)
            if truth.known:
                return self.constant(not truth.const)
            return Val(f"(~{truth.code})" if truth.t.lane else f"(!{truth.code})", truth.t)
        return self.unary(node.op, operand, node)

    def unary(self, op: str, operand: Val, node: ir.Node) -> Val:
        """부호 `+`, `-` 입니다."""
        if not operand.t.number:
            raise self.fail(node, f"unary {op} is applied to a non-numeric value")
        if operand.t.kind == "b":
            operand = self.to_kind(operand, "i")
        if op == "+":
            return operand
        if operand.known:
            return self.constant(-operand.const)
        return Val(f"(-{operand.code})", operand.t)

    def expr_binary(self, node: ir.Binary) -> Val:
        return self.binary(node.op, self.expr(node.left), self.expr(node.right), node)

    def binary(self, op: str, left: Val, right: Val, node: ir.Node) -> Val:
        """수의 이항 연산입니다. bool 은 정수로 계산하고 `/` 는 실수로 계산합니다."""
        for side in (left, right):
            if not side.t.number:
                raise self.fail(node, f"Arithmetic ({op}) on a non-numeric value: {side.t.kind}")
        if op in _BIT_OPERATIONS:
            return self._bitwise(op, left, right, node)
        if op == "@":
            raise self.fail(node, "@ takes arrays")
        kind = "f" if op == "/" or "f" in (left.t.kind, right.t.kind) else "i"
        left, right = self.to_kind(left, kind), self.to_kind(right, kind)
        if op in _FOLDABLE and left.known and right.known:
            value = _FOLDABLE[op](left.const, right.const)
            if kind == "f" or -(2**63) <= value < 2**63:
                return self.constant(value)
        return self.arithmetic(op, left, right, node)

    def _bitwise(self, op: str, left: Val, right: Val, node: ir.Node) -> Val:
        """`&`, `|`, `^` 입니다. 둘 다 bool 이면 bool 이고, 아니면 정수의 비트를 계산합니다."""
        kind = "b" if left.t.kind == right.t.kind == "b" else "i"
        if "f" in (left.t.kind, right.t.kind):
            raise self.fail(node, f"{op} on a float")
        t = T(kind, lane=left.t.lane or right.t.lane)
        return Val(f"({self.cast(left, t).code} {op} {self.cast(right, t).code})", t)

    def arithmetic(self, op: str, left: Val, right: Val, node: ir.Node) -> Val:
        """둘 다 실수이거나 둘 다 정수인 값의 연산입니다."""
        t = T(left.t.kind, lane=left.t.lane or right.t.lane)
        a, b = self.cast(left, t).code, self.cast(right, t).code
        if op in _FOLDABLE or op == "/":
            return Val(f"({a} {op} {b})", t)
        function, detail = _RUNTIME_OPERATIONS[op]
        if t.kind == "f":
            return Val(f"uju_{'v' if t.lane else ''}{function}_f({a}, {b})", t)
        return Val(self.checked(f"{function}_i", f"{a}, {b}", node, detail, lane=t.lane), t)

    def expr_compare(self, node: ir.Compare) -> Val:
        return self.compare(node.op, self.expr(node.left), self.expr(node.right), node)

    def compare(self, op: str, left: Val, right: Val, node: ir.Node) -> Val:
        """비교입니다. 문자는 같은지만 비교합니다. 문자와 수는 같지 않습니다."""
        kinds = {left.t.kind, right.t.kind}
        if "s" in kinds:
            if op not in ("==", "!="):
                raise self.fail(node, "an order comparison of strings cannot be compiled")
            if len(kinds) > 1:
                return self.constant(op == "!=")
        elif not (left.t.number and right.t.number):
            raise self.fail(node, "a comparison of a non-numeric value")
        else:
            kind = "f" if "f" in kinds else "i"
            left, right = self.to_kind(left, kind), self.to_kind(right, kind)
        if left.known and right.known:
            return self.constant(_COMPARISONS[op](left.const, right.const))
        if left.t.lane or right.t.lane:
            return Val(f"((uju_vi)({self.to_lane(left).code} {op} {self.to_lane(right).code}))", T("b", lane=True))
        return Val(f"({left.code} {op} {right.code})", T("b"))

    # ---- 고르기 ----------------------------------------------------------------------------------

    @contextlib.contextmanager
    def only_lanes(self, mask: str) -> Iterator[None]:
        """마스크가 참인 활성 레인만 계산합니다. 그런 레인이 없으면 계산하지 않습니다."""
        saved, divergent = self.fresh("sv"), self.divergent
        self.line(f"uju_vi {saved} = act;")
        self.line(f"act &= {mask};")
        self.divergent = True
        with self.block("if (uju_any(act))"):
            yield
        self.divergent = divergent
        self.line(f"act = {saved};")

    def expr_logic(self, node: ir.Logic) -> Val:
        """`and`, `or` 입니다. 값은 마지막으로 계산한 피연산자입니다."""
        first, *rest = node.values
        result = self.expr(first)
        for value in rest:
            result = self._logic(node.op, result, value, node)
        return self.as_inferred(result, self.inference.type_of(node))

    def _logic(self, op: str, left: Val, right: ir.Node, node: ir.Node) -> Val:
        if left.known:
            return self.expr(right) if bool(left.const) == (op == "and") else left
        t = self.common_type(left.t, self.probe(right).t, node)
        out = self.fresh("o")
        self.line(f"{declare(t, out)} = {self.cast(left, t).code};")
        test = self.truth(left)
        if test.t.lane:
            branch = self.only_lanes(test.code if op == "and" else f"~{test.code}")
        else:
            branch = self.block(f"if ({'' if op == 'and' else '!'}{test.code})")
        with branch:
            self.assign(out, t, self.cast(self.expr(right), t).code)
        return Val(out, t)

    def expr_choose(self, node: ir.Choose) -> Val:
        """`a if 조건 else b` 입니다. 고른 쪽만 계산합니다."""
        test = self.expr(node.test)
        if test.known:
            chosen = self.expr(node.body if test.const else node.orelse)
            return self.as_inferred(chosen, self.inference.type_of(node))
        t = self.common_type(self.probe(node.body).t, self.probe(node.orelse).t, node)
        t = dataclasses.replace(t, lane=t.lane or test.t.lane)
        out = self.variable(t, "o")
        for arm in self.either(test, node.body, node.orelse):
            self.assign(out, t, self.cast(self.expr(arm), t).code)
        return Val(out, t)

    def either(self, test: Val, body: ir.Node, orelse: ir.Node) -> Iterator[ir.Node]:
        """조건이 고르는 쪽만 계산하는 두 블록을 엽니다. 블록마다 그 안에서 계산할 식을 줍니다."""
        if test.t.lane:
            mask = self.temp(self.truth(test), "c").code
            with self.only_lanes(mask):
                yield body
            with self.only_lanes(f"~{mask}"):
                yield orelse
        else:
            with self.block(f"if ({self.truth(test).code})"):
                yield body
            with self.otherwise():
                yield orelse

    # ---- 함수 ------------------------------------------------------------------------------------

    def expr_call(self, node: ir.Call) -> Val:
        name = node.function
        if name in _NOT_EXPRESSIONS:
            raise self.fail(node, _NOT_EXPRESSIONS[name])
        method = getattr(self, "call_" + name.replace(".", "_"), None)
        if method is not None:
            return method(node)
        module, _, function = name.partition(".")
        if module == "math" and function in REAL_FUNCTIONS:
            return self.real_function(node, function)
        raise self.fail(node, f"Function {name} cannot be compiled")

    def arguments(self, node: ir.Call, count: int | None = None) -> list[Val]:
        """위치 인자입니다. 키워드 인자는 받지 않습니다."""
        if node.keywords:
            raise self.fail(node, f"{node.function} does not accept keyword arguments")
        if count is not None and len(node.args) != count:
            raise self.fail(node, f"{node.function} takes {count} arguments")
        return [self.expr(arg) for arg in node.args]

    def number(self, value: Val, node: ir.Call) -> Val:
        """수인지 확인합니다."""
        if not value.t.number:
            raise self.fail(node, f"{node.function} is applied to a non-numeric value ({value.t.kind})")
        return value

    def whole(self, value: Val, node: ir.Call) -> Val:
        """`int(x)` 의 값입니다."""
        value = self.number(value, node)
        return self.int_of(value, node) if value.t.kind == "f" else self.to_kind(value, "i")

    def call_builtins_int(self, node: ir.Call) -> Val:
        (value,) = self.arguments(node, 1)
        return self.whole(value, node)

    def call_builtins_float(self, node: ir.Call) -> Val:
        (value,) = self.arguments(node, 1)
        return self.float_of(value, node)

    def float_of(self, value: Val, node: ir.Call) -> Val:
        """`float(x)` 의 값입니다."""
        if value.t.kind == "s" and value.known:
            return self.constant(float(value.const))
        return self.to_kind(self.number(value, node), "f")

    def call_builtins_abs(self, node: ir.Call) -> Val:
        (value,) = self.arguments(node, 1)
        value = self.number(value, node)
        if value.t.kind == "b":
            value = self.to_kind(value, "i")
        return Val(f"uju_{'v' if value.t.lane else ''}abs_{letter(value.t.kind)}({value.code})", value.t)

    def call_builtins_min(self, node: ir.Call) -> Val:
        return self._extreme(node, "min")

    def call_builtins_max(self, node: ir.Call) -> Val:
        return self._extreme(node, "max")

    def _extreme(self, node: ir.Call, name: str) -> Val:
        first, *rest = (self.number(value, node) for value in self.arguments(node))
        if not rest:
            raise self.fail(node, f"{node.function} takes two or more arguments")
        for value in rest:
            first = self.extreme(name, first, value, node)
        return first

    def extreme(self, name: str, left: Val, right: Val, node: ir.Node) -> Val:
        """두 수의 `min` 이나 `max` 입니다. 같으면 앞의 값입니다."""
        t = T("f" if "f" in (left.t.kind, right.t.kind) else "i", lane=left.t.lane or right.t.lane)
        left, right = self.to_kind(left, t.kind), self.to_kind(right, t.kind)
        if left.known and right.known:
            return self.constant({"min": min, "max": max}[name](left.const, right.const))
        a, b = self.cast(left, t).code, self.cast(right, t).code
        return Val(f"uju_{'v' if t.lane else ''}{name}_{letter(t.kind)}({a}, {b})", t)

    def call_math_log(self, node: ir.Call) -> Val:
        """`math.log(x)` 이거나 `math.log(x, 밑)` 입니다."""
        if len(node.args) != 2:
            return self.real_function(node, "log")
        value, base = (self._real("log", [arg], node) for arg in self.arguments(node))
        return self.binary("/", value, base, node)

    def real_function(self, node: ir.Call, name: str) -> Val:
        """실수를 받아 실수를 내는 `math` 함수입니다."""
        return self._real(name, self.arguments(node, REAL_FUNCTIONS[name]), node)

    def _real(self, name: str, values: list[Val], node: ir.Call) -> Val:
        t = T("f", lane=any(value.t.lane for value in values))
        arguments = ", ".join(self.cast(self.number(value, node), t).code for value in values)
        detail = "math domain error or math range error"
        return Val(self.checked(f"math_{name}", arguments, node, detail, lane=t.lane), t)

    def call_math_floor(self, node: ir.Call) -> Val:
        return self._to_whole(node, "floor")

    def call_math_ceil(self, node: ir.Call) -> Val:
        return self._to_whole(node, "ceil")

    def call_math_trunc(self, node: ir.Call) -> Val:
        return self._to_whole(node, "trunc")

    def _to_whole(self, node: ir.Call, function: str) -> Val:
        """실수를 정수로 만드는 `math` 함수입니다. 정수는 그대로입니다."""
        (value,) = self.arguments(node, 1)
        if self.number(value, node).t.kind == "f":
            value = Val(f"uju_{'v' if value.t.lane else ''}{function}({value.code})", value.t)
        return self.whole(value, node)

    def call_math_isnan(self, node: ir.Call) -> Val:
        return self._classified(node, "isnan")

    def call_math_isinf(self, node: ir.Call) -> Val:
        return self._classified(node, "isinf")

    def call_math_isfinite(self, node: ir.Call) -> Val:
        return self._classified(node, "isfinite")

    def _classified(self, node: ir.Call, function: str) -> Val:
        """실수가 NaN 이나 무한인지 보는 함수입니다."""
        (value,) = self.arguments(node, 1)
        value = self.to_kind(self.number(value, node), "f")
        return Val(f"uju_{'v' if value.t.lane else ''}{function}({value.code})", T("b", lane=value.t.lane))

    def call_numpy_zeros(self, node: ir.Call) -> Val:
        raise self.fail(node, "np.zeros is accepted only when assigned to a local name")

    def call_numpy_maximum(self, node: ir.Call) -> Val:
        return self.np_maximum(*self.arguments(node, 2), node)

    def np_maximum(self, a: Val, b: Val, node: ir.Call) -> Val:
        """`np.maximum(a, b)` 의 값입니다."""
        a, b = (self.to_kind(self.number(value, node), "f") for value in (a, b))
        t = T("f", lane=a.t.lane or b.t.lane)
        return Val(f"uju_{'v' if t.lane else ''}np_maximum({self.cast(a, t).code}, {self.cast(b, t).code})", t)

    def call_numpy_where(self, node: ir.Call) -> Val:
        return self.chosen(*self.arguments(node, 3), node)

    def chosen(self, test: Val, a: Val, b: Val, node: ir.Node) -> Val:
        """조건이 참이면 `a`, 거짓이면 `b` 입니다. 둘 다 계산합니다."""
        t = self.common_type(a.t, b.t, node)
        t = dataclasses.replace(t, lane=t.lane or test.t.lane)
        a, b = self.cast(a, t), self.cast(b, t)
        if t.lane:
            return Val(select(t.kind, self.lane_mask(test), a.code, b.code), t)
        return Val(f"({self.truth(test).code} ? {a.code} : {b.code})", t)

    def call_uju_stats_random_uniform(self, node: ir.Call) -> Val:
        values = self.arguments(node, 4)
        if any(self.number(value, node).t.kind == "f" for value in values):
            raise self.fail(node, "random_uniform takes integers")
        t = T("i", lane=any(value.t.lane for value in values))
        numbers = ", ".join(self.cast(self.to_kind(value, "i"), t).code for value in values)
        return Val(f"uju_{'v' if t.lane else ''}random_uniform({numbers})", T("f", lane=t.lane))

    def call_uju_exact_int(self, node: ir.Call) -> Val:
        (value,) = self.arguments(node, 1)
        if self.number(value, node).t.kind != "f":
            return self.to_kind(value, "i")
        lane = value.t.lane
        detail = "a fraction or NaN arrived where an integer is required"
        return Val(self.checked("exact_int_f", value.code, node, detail, lane=lane), T("i", lane=lane))

    def call_uju_round_half_away(self, node: ir.Call) -> Val:
        return self.rounded(node, "round_half_away")

    def call_uju_round_away(self, node: ir.Call) -> Val:
        return self.rounded(node, "round_away")

    def call_uju_round_toward_zero(self, node: ir.Call) -> Val:
        return self.rounded(node, "round_toward_zero")

    def rounded(self, node: ir.Call, function: str) -> Val:
        """자릿수를 받는 반올림입니다."""
        value, digits = self.arguments(node, 2)
        value, digits = self.to_kind(self.number(value, node), "f"), self.whole(digits, node)
        lane = value.t.lane or digits.t.lane
        if lane:
            value, digits = self.to_lane(value), self.to_lane(digits)
        detail = f"{function}: the number of digits is out of range"
        code = self.checked(function, f"{value.code}, {digits.code}", node, detail, lane=lane)
        return Val(code, T("f", lane=lane))

    def call_uju_at(self, node: ir.Call) -> Val:
        """`at(배열, *인덱스)` 입니다. 인덱스가 범위 밖이면 0 입니다."""
        array, index, inside = self.at_element(node)
        return self.load(array, index, inside=inside, uniform=self.is_uniform(node))

    def at_element(self, node: ir.Call) -> tuple[Val, Val, str | None]:
        """`at` 의 배열과 원소의 위치, 범위 안인지 확인하는 C 식입니다."""
        array, *indices = self.arguments(node)
        self.require_indices(array, indices, node)
        return (array, *self.guarded_index(array.t.shape, indices, node))

    def require_indices(self, array: Val, indices: list[Val], node: ir.Node) -> None:
        """배열과, 그 차원 수만큼의 인덱스인지 확인합니다."""
        if array.t.kind != "array":
            raise self.fail(node, f"an index on a value that is not an array ({array.t.kind})")
        if len(indices) != len(array.t.shape):
            raise self.fail(node, "the number of indices differs from the array dimensions")

    # ---- 컴파일할 때 정하는 값 -------------------------------------------------------------------

    def constant_names(self) -> contextlib.AbstractContextManager[None]:
        """안에서는 상수를 담은 지역 이름을 상수로 읽습니다."""
        raise NotImplementedError

    def static_shape(self, items: tuple[ir.Node, ...], node: ir.Call) -> tuple[int, ...]:
        """배열을 만드는 함수가 받은 모양입니다. 정수 상수여야 합니다."""
        with self.constant_names():
            shape = [self.expr(item) for item in items]
        if not shape or not all(size.known and size.t.kind == "i" for size in shape):
            raise self.fail(node, f"the shape of {node.function} must be integer constants")
        return tuple(size.const for size in shape)

    def element_kind(self, node: ir.Call) -> str:
        """`np.zeros` 의 원소 종류입니다."""
        dtype = dict(node.keywords).get("dtype")
        if dtype is None:
            return "f"
        if not isinstance(dtype, ir.Const | ir.Global):
            raise self.fail(node, "the dtype of np.zeros must be a constant")
        kind = _ZEROS_KINDS.get(np.dtype(dtype.value))
        if kind is None:
            raise self.fail(node, f"The np.zeros dtype {dtype.value} cannot be compiled")
        return kind
