"""배열을 받는 numpy 함수를 커널의 C 코드로 옮깁니다. `call_numpy_<함수>` 가 함수 하나를 옮깁니다.

값은 numpy 와 같습니다. 합은 numpy 처럼 나누어 더하는 순서까지 같습니다. 다음 함수는 마지막 자리(ulp)가 다를 수 있습니다.

- `np.exp`, `np.log` 같은 초월함수: numpy 는 배열을 CPU 의 벡터 명령으로 계산하고, 커널은 `math` 의 함수와 같은 구현을
  씁니다.
- `np.dot`, `@`: numpy 는 BLAS 로 더하고, 커널은 앞에서부터 차례로 더합니다.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable, Sequence

import numpy as np

from ...ir import nodes as ir
from ..emit.storage import flatten
from ..emit.values import T, Val, leaf_type
from ..failures import Failure
from .arrays import Arrays, Elements, Index, is_array, item_kind

#: 원소마다 실수를 계산하는 함수입니다. `np.rint` 는 numpy 에서도 정수를 실수로 바꿉니다.
_REAL = (
    *("sqrt", "exp", "expm1", "log", "log1p", "log2", "log10", "sin", "cos", "tan", "arcsin", "arccos", "arctan"),
    *("sinh", "cosh", "tanh", "rint"),
)
#: 원소의 소수점 아래를 없애는 함수입니다. 정수 배열은 그대로입니다.
_WHOLE = ("floor", "ceil", "trunc")
#: 조건 배열만 받으면 거절하는 함수와 그 안내입니다(:meth:`ArrayFunctions._refuse_conditions`).
_AS_NUMBERS = "a bool array; turn it into numbers with np.where(…, 1, 0)"
_BOTH_AS_NUMBERS = "bool arrays; turn them into numbers with np.where(…, 1, 0)"
_COMBINED = "bool arrays; combine them with {}"
_CLASSIFIED = ("isnan", "isinf", "isfinite")
#: 두 배열의 bool 을 계산하는 함수입니다.
_LOGICAL = {"logical_and": "&", "logical_or": "|", "logical_xor": "^"}
#: 수의 종류마다의 파이썬 타입입니다. 상수를 배열의 원소로 바꾸는 데 씁니다.
_PYTHON_TYPES = {"f": float, "i": int, "b": bool}


class ArrayFunctions(Arrays):
    """배열을 받는 함수입니다."""

    def expr_call(self, node: ir.Call) -> Val:
        module, _, name = node.function.partition(".")
        if module == "numpy":
            if name in _REAL:
                return self._each(node, lambda x: self.same_kind(f"np_{name}", "f", x))
            if name in _WHOLE:
                return self._each(node, lambda x: self._without_fraction(name, x))
            if name in _CLASSIFIED:
                return self._each(node, lambda x: self.same_kind(name, "f", x, result="b"))
            if name in _LOGICAL:
                return self._each(node, functools.partial(self._logical, _LOGICAL[name], node), count=2)
        return super().expr_call(node)

    # ---- 인자 ------------------------------------------------------------------------------------

    def _named(self, node: ir.Call, *names: str) -> dict[str, ir.Node]:
        """이름마다의 인자입니다. `names` 밖의 인자는 받지 않습니다."""
        try:
            found = inspect.signature(node.target).bind(*node.args, **dict(node.keywords)).arguments
        except (TypeError, ValueError) as error:
            raise self.fail(node, f"{node.function}: {error}") from None
        for name in found:
            if name not in names:
                raise self.fail(node, f"{node.function} does not accept the argument {name}")
        return found

    def _constant(self, node: ir.Node | None, default: object, name: str) -> object:
        """컴파일할 때 정해져 있어야 하는 인자의 값입니다."""
        if node is None:
            return default
        value = self.expr(node)
        if not value.known:
            raise self.fail(node, f"{name} must be a constant")
        return value.const

    def _operand(self, node: ir.Node) -> Val:
        """배열이나 스칼라입니다. 튜플과 리스트는 배열로 바꿉니다."""
        value = self._listed(node) if isinstance(node, ir.Pack) else self.expr(node)
        if value.t.kind == "tuple":
            return self.elements(value, node)
        if not is_array(value) and not value.t.scalar:
            raise self.fail(node, f"a number or an array is required here, not a value of kind {value.t.kind}")
        return value

    def _array(self, node: ir.Node) -> Elements:
        return self.elements(self._operand(node), node)

    def _each(self, node: ir.Call, compute: Callable[..., Val], count: int = 1, refused: str = "") -> Val:
        """원소마다 계산하는 함수입니다. `refused` 를 적으면 조건 배열만 받았을 때 그 안내와 함께 거절합니다."""
        if node.keywords or len(node.args) != count:
            raise self.fail(node, f"{node.function} takes {count} positional argument{'s' if count > 1 else ''}")
        operands = [self._operand(arg) for arg in node.args]
        if refused:
            self._refuse_conditions(node, operands, refused)
        return self.elementwise(compute, operands, node)

    def _refuse_conditions(self, node: ir.Call, operands: Sequence[Val], refused: str) -> None:
        """조건 배열과 bool 만 받은 호출을 거절합니다.

        numpy 는 이런 호출에 조건 배열을 돌려주거나(`np.maximum`), `float16` 을 돌려주거나(`np.round`), 실패합니다
        (`np.sign`). 커널은 정수로 계산하므로 그 값을 다시 더하면 numpy 와 달라집니다. bool 값끼리는 정수 0, 1 로 계산합니다.
        """
        if any(map(is_array, operands)) and all(item_kind(value) == "b" for value in operands):
            raise self.fail(node, f"{node.function.replace('numpy.', 'np.')} of {refused}")

    def _axis(self, node: ir.Node | None, array: Elements, default: int | None = None) -> int | None:
        """`axis` 인자입니다. 배열의 앞에서부터 센 축의 번호이고, 배열 전체이면 `None` 입니다."""
        axis, ndim = self._constant(node, default, "axis"), len(array.t.shape)
        if axis is None:
            return None
        if not isinstance(axis, int) or not -ndim <= axis < ndim:
            raise self.fail(node, f"axis {axis} is not an axis of an array of dimension {ndim}")
        return axis % ndim

    def _item_of(self, node: ir.Call, default: str) -> str:
        """`dtype` 인자가 정한 원소의 종류입니다."""
        return self.element_kind(node) if "dtype" in dict(node.keywords) else default

    # ---- 배열 만들기 -----------------------------------------------------------------------------

    def _listed(self, node: ir.Pack, item: str = "") -> Elements:
        """`(a, b, c)` 나 `((a, b), (c, d))` 의 값을 담은 배열입니다. 행은 배열이어도 됩니다."""
        rows = [self._operand(row) for row in node.items]
        if not rows:
            raise self.fail(node, "an empty array; use np.zeros(0)")
        item = item or self.wider_item(rows, node)
        # 수의 상수만 상수 표로 만듭니다. 문자의 배열은 아래에서 원소마다 문자 코드를 써 넣습니다.
        if item in _PYTHON_TYPES and all(row.known for row in rows):
            return self.table([_PYTHON_TYPES[item](row.const) for row in rows], node, item)
        inner = {row.t.shape for row in rows}
        arrays = [self.elements(row, node) if is_array(row) else row for row in rows]
        if len(inner) > 1 or not all(row.fixed for row in arrays if isinstance(row, Elements)):
            raise self.fail(node, "the rows of an array must have the same fixed length")
        (shape,) = inner
        t = T("array", lane=any(row.t.lane for row in rows), item=item, shape=(len(rows), *shape))
        out = self.new_array(t)
        for number, row in enumerate(arrays):
            with self.over(map(str, shape)) as index, self.every_lane():
                value = row.at(index) if isinstance(row, Elements) else row
                self.store(out, flatten([str(number), *index], t.shape), value, node)
        return self.in_memory(out.code, t)

    def call_numpy_array(self, node: ir.Call) -> Val:
        given = self._named(node, "object", "dtype")["object"]
        item = self._item_of(node, "")
        if isinstance(given, ir.Pack):
            return self._listed(given, item)
        source = self._array(given)
        return self.copied(source, node, item)

    def call_numpy_copy(self, node: ir.Call) -> Val:
        return self.copied(self._array(self._named(node, "a")["a"]), node)

    def _filled(self, node: ir.Call, value: Val, item: str) -> Elements:
        """`np.ones(모양)` 처럼 한 값으로 채운 배열입니다."""
        shape = self._named(node, "shape", "fill_value", "dtype")["shape"]
        sizes = self.static_shape(shape.items if isinstance(shape, ir.Pack) else (shape,), node)
        return self.filled(T("array", item=self._item_of(node, item), shape=sizes), value)

    def call_numpy_zeros(self, node: ir.Call) -> Val:
        return self._filled(node, self.constant(0), "f")

    def call_numpy_ones(self, node: ir.Call) -> Val:
        return self._filled(node, self.constant(1), "f")

    def call_numpy_full(self, node: ir.Call) -> Val:
        value = self.expr(self._named(node, "shape", "fill_value", "dtype")["fill_value"])
        return self._filled(node, self.number(value, node), value.t.kind)

    def _filled_like(self, node: ir.Call, value: Val | None = None) -> Elements:
        """`np.zeros_like(배열)` 처럼 다른 배열과 모양이 같은 배열입니다."""
        found = self._named(node, "a", "fill_value", "dtype")
        like = self._array(found["a"])
        value = value or self.number(self.expr(found["fill_value"]), node)
        t = T("array", item=self._item_of(node, like.t.item), shape=like.t.shape)
        if value.t.kind == "f" != t.item:
            value = self.whole(value, node)
        return self.filled(t, value, like.counts)

    def call_numpy_zeros_like(self, node: ir.Call) -> Val:
        return self._filled_like(node, self.constant(0))

    def call_numpy_ones_like(self, node: ir.Call) -> Val:
        return self._filled_like(node, self.constant(1))

    def call_numpy_full_like(self, node: ir.Call) -> Val:
        return self._filled_like(node)

    def call_numpy_arange(self, node: ir.Call) -> Val:
        found = self._named(node, "start_or_stop", "stop", "step")
        values = {name: self._constant(value, None, f"the {name} of np.arange") for name, value in found.items()}
        return self.table(np.arange(*values.values()), node, "" if len(values) else "i")

    def call_numpy_linspace(self, node: ir.Call) -> Val:
        found = self._named(node, "start", "stop", "num")
        count = self._constant(found.get("num"), 50, "the number of points of np.linspace")
        if not isinstance(count, int) or count < 2:
            raise self.fail(node, "np.linspace takes two or more points")
        start, stop = (
            self.temp(self.to_kind(self.number(self.expr(found[name]), node), "f")) for name in ("start", "stop")
        )
        step = self.binary("/", self.binary("-", stop, start, node), self.constant(float(count - 1)), node)
        step = self.temp(step)

        def at(index: Index) -> Val:
            (k,) = index
            place = Val(f"((double){k})", T("f"))
            value = self.binary("+", self.binary("*", place, step, node), start, node)
            return self.chosen(Val(f"({k} == {count - 1})", T("b")), stop, value, node)

        return self.computed((count,), at)

    def call_numpy_concatenate(self, node: ir.Call) -> Val:
        found = self._named(node, "arrays", "axis")
        given = found["arrays"]
        if not isinstance(given, ir.Pack):
            raise self.fail(node, "np.concatenate takes a tuple of arrays")
        parts = [self._array(part) for part in given.items]
        axis = self._axis(found.get("axis"), parts[0], 0)
        if axis is None or len({len(part.t.shape) for part in parts}) > 1:
            raise self.fail(node, "np.concatenate takes arrays of the same dimension and an axis")
        before, after = parts[0].counts[:axis], parts[0].counts[axis + 1 :]
        if any((part.counts[:axis], part.counts[axis + 1 :]) != (before, after) for part in parts):
            raise self.fail(node, "the arrays of np.concatenate must have the same length on the other axes")
        length = sum(part.t.shape[axis] for part in parts)
        shape = (*parts[0].t.shape[:axis], length, *parts[0].t.shape[axis + 1 :])
        total = Val(" + ".join(part.counts[axis] for part in parts), T("i"))
        fixed = all(part.counts[axis].isdigit() for part in parts)
        counts = (*before, str(length) if fixed else self.temp(total, "n").code, *after)
        lane = any(part.t.lane for part in parts)
        out = self.new_array(T("array", lane=lane, item=self.wider_item(parts, node), shape=shape))
        start: list[str] = []
        for part in parts:
            with self.over(part.counts) as index, self.every_lane():
                place = [*index]
                place[axis] = f"({' + '.join([*start, index[axis]])})"
                self.store(out, flatten(place, counts), part.at(index), node)
            start.append(part.counts[axis])
        return self.in_memory(out.code, out.t, counts)

    def call_numpy_transpose(self, node: ir.Call) -> Val:
        return self.transposed(self._array(self._named(node, "a")["a"]))

    def call_numpy_reshape(self, node: ir.Call) -> Val:
        found = self._named(node, "a", "shape")
        source = self.stored(self._array(found["a"]), node)
        shape = found["shape"]
        sizes = list(self.static_shape(shape.items if isinstance(shape, ir.Pack) else (shape,), node))
        size = int(np.prod(source.t.shape))
        if not source.fixed:
            raise self.fail(node, "np.reshape takes an array of a fixed length")
        if sizes.count(-1) == 1:
            known = int(np.prod([length for length in sizes if length != -1]))
            sizes[sizes.index(-1)] = size // known if known else 0
        if int(np.prod(sizes)) != size or min(sizes, default=0) < 0:
            raise self.fail(node, f"cannot reshape an array of size {size} into shape {tuple(sizes)}")
        t = T("array", lane=source.t.lane, item=source.t.item, shape=tuple(sizes))
        return self.in_memory(source.memory, t, moved=True)

    # ---- 원소마다의 함수 -------------------------------------------------------------------------

    def _without_fraction(self, name: str, value: Val) -> Val:
        return self.same_kind(name, "f", value) if value.t.kind == "f" else value

    def _logical(self, op: str, node: ir.Node, left: Val, right: Val) -> Val:
        return self.binary(op, self.truth(left), self.truth(right), node)

    def call_numpy_logical_not(self, node: ir.Call) -> Val:
        return self._each(node, self._inverted)

    def _inverted(self, value: Val) -> Val:
        truth = self.truth(value)
        return Val(f"(~{truth.code})" if truth.t.lane else f"(!{truth.code})", truth.t)

    def unary(self, op: str, operand: Val, node: ir.Node) -> Val:
        if op != "~":
            return super().unary(op, operand, node)
        if not is_array(operand) or operand.t.item != "b":
            raise self.fail(node, "~ takes a bool array; write not for a single value")
        return self.elementwise(self._inverted, [operand], node)

    def call_numpy_abs(self, node: ir.Call) -> Val:
        def absolute(value: Val) -> Val:
            return value if value.t.kind == "b" else self.same_kind(f"abs_{value.t.kind}", value.t.kind, value)

        return self._each(node, absolute)

    def call_builtins_abs(self, node: ir.Call) -> Val:
        if len(node.args) == 1 and is_array(self.probe(node.args[0])):
            return self.call_numpy_abs(node)
        return super().call_builtins_abs(node)

    def call_numpy_sign(self, node: ir.Call) -> Val:
        def sign(value: Val) -> Val:
            kind = "f" if value.t.kind == "f" else "i"
            return self.same_kind(f"np_sign_{kind}", kind, value)

        return self._each(node, sign, refused=_AS_NUMBERS)

    def call_numpy_square(self, node: ir.Call) -> Val:
        def square(value: Val) -> Val:
            value = self.temp(value)
            return self.binary("*", value, value, node)

        return self._each(node, square)

    def call_numpy_power(self, node: ir.Call) -> Val:
        base, exponent = (self._operand(arg) for arg in self._named(node, "x1", "x2").values())
        return self.binary("**", base, exponent, node)

    def call_numpy_arctan2(self, node: ir.Call) -> Val:
        return self._each(node, functools.partial(self.same_kind, "np_arctan2", "f"), count=2)

    def call_numpy_minimum(self, node: ir.Call) -> Val:
        return self._each(node, functools.partial(self.numpy_extreme, "min"), count=2, refused=_COMBINED.format("&"))

    def call_numpy_maximum(self, node: ir.Call) -> Val:
        return self._each(node, functools.partial(self.numpy_extreme, "max"), count=2, refused=_COMBINED.format("|"))

    def numpy_extreme(self, name: str, left: Val, right: Val) -> Val:
        """`np.minimum`, `np.maximum` 의 원소 하나입니다. 한쪽이라도 NaN 이면 NaN 입니다."""
        if "f" in (left.t.kind, right.t.kind):
            return self.same_kind(f"np_{name}imum", "f", left, right)
        return self.same_kind(f"{name}_i", "i", left, right)

    def call_numpy_clip(self, node: ir.Call) -> Val:
        found = self._named(node, "a", "a_min", "a_max")
        value = self._operand(found["a"])
        bounds = [None if bound is None else self.expr(bound) for bound in (found.get("a_min"), found.get("a_max"))]
        limits = [limit for limit in bounds if limit is not None and limit.t.kind != "none"]
        self._refuse_conditions(node, [value, *limits], _COMBINED.format("| and &"))
        for name, limit in zip(("max", "min"), bounds, strict=True):
            if limit is not None and limit.t.kind != "none":
                value = self.elementwise(functools.partial(self.numpy_extreme, name), [value, limit], node)
        return value

    def call_numpy_round(self, node: ir.Call) -> Val:
        found = self._named(node, "a", "decimals")
        digits = self._constant(found.get("decimals"), 0, "the decimals of np.round")
        scale = self.constant(10.0 ** abs(digits))

        def rounded(value: Val) -> Val:
            if value.t.kind != "f":
                if digits < 0:
                    raise self.fail(node, "np.round of integers takes decimals of 0 or more")
                return value
            if digits == 0:
                return self.same_kind("np_rint", "f", value)
            up, down = ("*", "/") if digits > 0 else ("/", "*")
            return self.binary(down, self.same_kind("np_rint", "f", self.binary(up, value, scale, node)), scale, node)

        value = self._operand(found["a"])
        self._refuse_conditions(node, [value], _AS_NUMBERS)
        return self.elementwise(rounded, [value], node)

    def call_numpy_where(self, node: ir.Call) -> Val:
        return self._each(node, functools.partial(self.chosen, node=node), count=3)

    # ---- 축 줄이기 -------------------------------------------------------------------------------

    def _reduced(self, node: ir.Call, fold: Callable[[Elements], Val]) -> Val:
        """`np.sum(배열, axis=…)` 처럼 축 하나나 배열 전체를 값 하나로 줄입니다. `fold` 가 배열 하나를 줄입니다."""
        found = self._named(node, "a", "axis", "ddof")
        source = self._array(found["a"])
        axis = self._axis(found.get("axis"), source)
        if axis is None or len(source.t.shape) == 1:
            return self.temp(fold(source))
        shape, counts = ((*sizes[:axis], *sizes[axis + 1 :]) for sizes in (source.t.shape, source.counts))

        def line(index: Index) -> Elements:
            return self._line(source, axis, index)

        with self.discarded():
            t = fold(line(["0"] * len(shape))).t
        out = self.new_array(T("array", lane=t.lane, item=t.kind, shape=shape))
        with self.over(counts) as index, self.every_lane():
            self.store(out, flatten(index, counts), fold(line(index)), node)
        return self.in_memory(out.code, out.t, counts)

    def _line(self, source: Elements, axis: int, index: Index) -> Elements:
        """다른 축의 인덱스를 `index` 로 정한 1차원 배열입니다."""
        return self.computed(
            (source.t.shape[axis],),
            lambda own: source.at([*index[:axis], *own, *index[axis:]]),
            counts=(source.counts[axis],),
            moved=True,
        )

    def _folded(self, source: Elements, start: Val, step: Callable[[Val, Val], Val], node: ir.Node) -> Val:
        """원소를 앞에서부터 하나씩 `step` 으로 모읍니다."""
        t = T(start.t.kind, lane=source.t.lane)
        out = Val(self.fresh("acc"), t)
        self.line(f"{leaf_type(t.kind, t.lane)} {out.code} = {self.cast(start, t).code};")
        with self.over(source.counts) as index:
            self.line(f"{out.code} = {self.cast(step(out, source.at(index)), t).code};")
        return out

    def _required(self, source: Elements, node: ir.Node) -> None:
        """원소가 하나라도 있어야 하는 함수입니다."""
        detail = f"{node.function} of an empty array"
        if 0 in source.t.shape:
            raise self.fail(node, detail)
        if not source.fixed:
            self.raise_if(f"{source.total} == 0", node, Failure.VALUE, detail)

    def total(self, source: Elements, node: ir.Node, *, in_order: bool = False) -> Val:
        """원소의 합입니다. 실수는 numpy 처럼 나누어 더하고, `in_order` 이면 앞에서부터 더합니다."""
        if source.t.item != "f":
            return self._folded(source, self.constant(0), functools.partial(self.binary, "+", node=node), node)
        if in_order or (source.fixed and int(source.total) < 8):
            return self._folded(source, self.constant(0.0), functools.partial(self.binary, "+", node=node), node)
        array = self.stored(source, node)
        lane = "v" if array.t.lane else ""
        return Val(f"uju_{lane}np_sum({array.memory}, {array.total})", T("f", lane=array.t.lane))

    def call_numpy_sum(self, node: ir.Call) -> Val:
        return self._reduced(node, self._summed(node))

    def _summed(self, node: ir.Call) -> Callable[[Elements], Val]:
        """합을 구하는 함수입니다. numpy 는 메모리에서 이웃한 원소를 더할 때만 나누어 더합니다."""
        found = self._named(node, "a", "axis", "ddof")
        with self.discarded():
            source = self._array(found["a"])
            axis = self._axis(found.get("axis"), source)
        in_order = axis is not None and any(count != "1" for count in source.counts[axis + 1 :])
        return functools.partial(self.total, node=node, in_order=in_order)

    def call_numpy_mean(self, node: ir.Call) -> Val:
        total = self._summed(node)
        return self._reduced(node, lambda source: self._mean(source, total, node))

    def _as_floats(self, source: Elements, node: ir.Node) -> Elements:
        """원소를 실수로 바꾼 배열입니다."""
        return self.elements(self.elementwise(lambda value: self.to_kind(value, "f"), [source], node), node)

    def _mean(self, source: Elements, total: Callable[[Elements], Val], node: ir.Node) -> Val:
        count = Val(f"((double)({source.total}))", T("f"))
        return self.binary("/", total(self._as_floats(source, node)), count, node)

    def call_numpy_var(self, node: ir.Call) -> Val:
        return self._reduced(node, functools.partial(self._variance, node, self._summed(node)))

    def call_numpy_std(self, node: ir.Call) -> Val:
        total = self._summed(node)
        return self._reduced(node, lambda source: self.same_kind("np_sqrt", "f", self._variance(node, total, source)))

    def _variance(self, node: ir.Call, total: Callable[[Elements], Val], source: Elements) -> Val:
        ddof = self._constant(self._named(node, "a", "axis", "ddof").get("ddof"), 0, "ddof")
        array = self.stored(self._as_floats(source, node), node)
        mean = self.temp(self._mean(array, total, node))

        def squared(value: Val) -> Val:
            apart = self.temp(self.binary("-", value, mean, node))
            return self.binary("*", apart, apart, node)

        squares = self.elements(self.elementwise(squared, [array], node), node)
        count = Val(f"((double)uju_max_i({array.total} - {ddof}, 0))", T("f"))
        return self.binary("/", total(squares), count, node)

    def call_numpy_prod(self, node: ir.Call) -> Val:
        def product(source: Elements) -> Val:
            one = self.constant(1.0 if source.t.item == "f" else 1)
            return self._folded(source, one, functools.partial(self.binary, "*", node=node), node)

        return self._reduced(node, product)

    def call_numpy_min(self, node: ir.Call) -> Val:
        return self._reduced(node, functools.partial(self._extreme_of, "min", node))

    def call_numpy_max(self, node: ir.Call) -> Val:
        return self._reduced(node, functools.partial(self._extreme_of, "max", node))

    def _extreme_of(self, name: str, node: ir.Call, source: Elements) -> Val:
        self._required(source, node)
        first = source.at(["0"] * len(source.counts))
        return self._folded(source, first, functools.partial(self.numpy_extreme, name), node)

    def call_numpy_any(self, node: ir.Call) -> Val:
        return self._reduced(node, functools.partial(self._truths, "|", False, node))

    def call_numpy_all(self, node: ir.Call) -> Val:
        return self._reduced(node, functools.partial(self._truths, "&", True, node))

    def _truths(self, op: str, start: bool, node: ir.Call, source: Elements) -> Val:
        return self._folded(
            source, self.constant(start), lambda found, value: self.binary(op, found, self.truth(value), node), node
        )

    def call_numpy_count_nonzero(self, node: ir.Call) -> Val:
        def counted(found: Val, value: Val) -> Val:
            return self.binary("+", found, self.truth(value), node)

        return self._reduced(node, lambda source: self._folded(source, self.constant(0), counted, node))

    def call_numpy_argmin(self, node: ir.Call) -> Val:
        return self._reduced(node, functools.partial(self._place_of, "<", node))

    def call_numpy_argmax(self, node: ir.Call) -> Val:
        return self._reduced(node, functools.partial(self._place_of, ">", node))

    def _place_of(self, op: str, node: ir.Call, source: Elements) -> Val:
        """가장 작거나 큰 원소의 위치입니다. 같은 값이 여럿이면 첫 위치이고, NaN 이 있으면 첫 NaN 의 위치입니다."""
        self._required(source, node)
        source = self.stored(source, node)
        best = Val(self.fresh("best"), source.at(["0"] * len(source.counts)).t)
        place = Val(self.fresh("at"), T("i", lane=best.t.lane))
        self.line(f"{leaf_type(best.t.kind, best.t.lane)} {best.code} = {source.at(['0'] * len(source.counts)).code};")
        self.line(
            f"{leaf_type('i', best.t.lane)} {place.code} = {{0}};" if best.t.lane else f"int64_t {place.code} = 0;"
        )
        with self.over(source.counts) as index:
            value = self.temp(source.at(index))
            better = self.compare(op, value, best, node)
            if value.t.kind == "f":
                missing, found = (self.same_kind("isnan", "f", side, result="b") for side in (value, best))
                better = self.binary("|", better, self.binary("&", missing, self._inverted(found), node), node)
            better = self.temp(better, "c")
            position = Val(flatten(index, source.counts).code, T("i"))
            self.line(f"{place.code} = {self.chosen(better, position, place, node).code};")
            self.line(f"{best.code} = {self.chosen(better, value, best, node).code};")
        return place

    # ---- 누적 ------------------------------------------------------------------------------------

    def call_numpy_cumsum(self, node: ir.Call) -> Val:
        return self._accumulated("+", -0.0, 0, node)

    def call_numpy_cumprod(self, node: ir.Call) -> Val:
        return self._accumulated("*", 1.0, 1, node)

    def _accumulated(self, op: str, real: float, whole: int, node: ir.Call) -> Val:
        """앞에서부터 차례로 모은 값의 배열입니다. 축이 없으면 배열을 한 줄로 펴서 모읍니다."""
        found = self._named(node, "a", "axis")
        source = self._array(found["a"])
        axis = self._axis(found.get("axis"), source)
        if axis is None and len(source.t.shape) > 1:
            source = self._flattened(source, node)
        axis = axis or 0
        item = "f" if source.t.item == "f" else "i"
        out = self.new_array(T("array", lane=source.t.lane, item=item, shape=source.t.shape))
        others = (*source.counts[:axis], *source.counts[axis + 1 :])
        with self.over(others) as index, self.every_lane():
            found_so_far = Val(self.fresh("acc"), T(item, lane=source.t.lane))
            start = self.cast(self.constant(real if item == "f" else whole), found_so_far.t).code
            self.line(f"{leaf_type(item, source.t.lane)} {found_so_far.code} = {start};")
            with self.over(source.counts[axis : axis + 1]) as own:
                place = [*index[:axis], *own, *index[axis:]]
                value = self.binary(op, found_so_far, source.at(place), node)
                self.line(f"{found_so_far.code} = {self.cast(value, found_so_far.t).code};")
                self.store(out, flatten(place, source.counts), found_so_far, node)
        return self.in_memory(out.code, out.t, source.counts)

    def _flattened(self, source: Elements, node: ir.Node) -> Elements:
        """한 줄로 편 배열입니다."""
        source = self.stored(source, node)
        t = T("array", lane=source.t.lane, item=source.t.item, shape=(int(np.prod(source.t.shape)),))
        return self.in_memory(source.memory, t, (source.total if source.fixed else f"({source.total})",), moved=True)

    def call_numpy_diff(self, node: ir.Call) -> Val:
        found = self._named(node, "a", "axis")
        source = self.stored(self._array(found["a"]), node)
        if source.t.item == "b":
            raise self.fail(node, "np.diff of a bool array")
        axis = self._axis(found.get("axis"), source, -1)
        size, count = source.t.shape[axis], source.counts[axis]
        length = str(max(size - 1, 0)) if count.isdigit() else f"uju_max_i({count} - 1, 0)"
        if not length.isdigit():
            length = self.temp(Val(length, T("i")), "n").code

        def at(index: Index) -> Val:
            after = [*index[:axis], _next(index[axis]), *index[axis + 1 :]]
            return self.binary("-", source.at(after), source.at(index), node)

        shape = (*source.t.shape[:axis], max(size - 1, 0), *source.t.shape[axis + 1 :])
        counts = (*source.counts[:axis], length, *source.counts[axis + 1 :])
        return self.computed(shape, at, counts=counts, moved=True)

    # ---- 곱 --------------------------------------------------------------------------------------

    def binary(self, op: str, left: Val, right: Val, node: ir.Node) -> Val:
        if op == "@" and is_array(left) and is_array(right):
            return self._product(self.elements(left, node), self.elements(right, node), node)
        return super().binary(op, left, right, node)

    def call_numpy_dot(self, node: ir.Call) -> Val:
        left, right = (self._operand(arg) for arg in self._named(node, "a", "b").values())
        self._refuse_conditions(node, (left, right), _BOTH_AS_NUMBERS)
        return self.binary("@" if is_array(left) and is_array(right) else "*", left, right, node)

    def call_numpy_matmul(self, node: ir.Call) -> Val:
        left, right = (self._array(arg) for arg in self._named(node, "x1", "x2").values())
        return self._product(left, right, node)

    def _product(self, left: Elements, right: Elements, node: ir.Node) -> Val:
        """1차원과 2차원 배열의 행렬곱입니다."""
        if max(len(left.counts), len(right.counts)) > 2:
            raise self.fail(node, "a matrix product takes arrays of one or two dimensions")
        rows, columns = left.counts[:-1], right.counts[1:]
        inner, other = left.counts[-1], right.counts[0]
        if inner != other:
            detail = "the inner lengths of a matrix product differ"
            if inner.isdigit() and other.isdigit():
                raise self.fail(node, f"{detail} ({inner}, {other})")
            self.raise_if(f"{inner} != {other}", node, Failure.VALUE, detail)
        if rows or columns:
            left, right = self.stored(left, node), self.stored(right, node)
        item = self.wider_item((left, right), node)
        if item == "b":
            raise self.fail(node, "a matrix product of bool arrays")
        zero = self.constant(0.0 if item == "f" else 0)

        def cell(index: Index) -> Val:
            row, column = index[: len(rows)], index[len(rows) :]
            products = self.computed(
                (left.t.shape[-1],),
                lambda k: self.binary("*", left.at([*row, *k]), right.at([*k, *column]), node),
                counts=(inner,),
            )
            return self._folded(products, zero, functools.partial(self.binary, "+", node=node), node)

        if not (rows or columns):
            return cell(())
        shape = (*left.t.shape[:-1], *right.t.shape[1:])
        out = self.new_array(T("array", lane=left.t.lane or right.t.lane, item=item, shape=shape))
        counts = (*rows, *columns)
        with self.over(counts) as index, self.every_lane():
            self.store(out, flatten(index, counts), cell(index), node)
        return self.in_memory(out.code, out.t, counts)

    def call_numpy_outer(self, node: ir.Call) -> Val:
        left, right = (self.stored(self._array(arg), node) for arg in self._named(node, "a", "b").values())
        if len(left.counts) != 1 or len(right.counts) != 1:
            raise self.fail(node, "np.outer takes two one-dimensional arrays")
        self._refuse_conditions(node, [left, right], _BOTH_AS_NUMBERS)
        return self.computed(
            (*left.t.shape, *right.t.shape),
            lambda index: self.binary("*", left.at(index[:1]), right.at(index[1:]), node),
            counts=(*left.counts, *right.counts),
            moved=True,
        )

    # ---- 찾기와 보간 -----------------------------------------------------------------------------

    def _sorted_column(self, node: ir.Node) -> tuple[Elements, str]:
        """메모리에 있는 1차원 실수 배열과, 스칼라 하나로 볼 때 이웃한 원소의 간격입니다."""
        array = self._array(node)
        if len(array.t.shape) != 1:
            raise self.fail(node, "a one-dimensional array is required here")
        array = self.stored(self._as_floats(array, node) if array.t.item != "f" else array, node)
        return array, str(self.width(array.t.lane))

    def _at_each_lane(self, kind: str, lane: bool, call: Callable[[str], str]) -> Val:
        """스칼라 함수를 레인마다 부릅니다. `call` 은 레인의 번호를 받아 호출식을 만듭니다."""
        if not lane:
            return Val(call(""), T(kind))
        out = self.variable(T(kind, lane=True), "g")
        self.line(f"UJU_LANES(l) {out}[l] = {call('l')};")
        return Val(out, T(kind, lane=True))

    def call_numpy_interp(self, node: ir.Call) -> Val:
        found = self._named(node, "x", "xp", "fp", "left", "right")
        (xp, xs), (fp, fs) = self._sorted_column(found["xp"]), self._sorted_column(found["fp"])
        self._required(xp, node)
        if xp.counts != fp.counts:
            if xp.fixed and fp.fixed:
                raise self.fail(node, "xp and fp of np.interp have different lengths")
            self.raise_if(f"{xp.total} != {fp.total}", node, Failure.VALUE, "fp and xp are not of the same length.")
        outside = {side: self.temp(self.expr(found[side])) for side in ("left", "right") if side in found}

        def value_at(x: Val) -> Val:
            x = self.temp(self.to_kind(x, "f"))

            def call(lane: str) -> str:
                places = [_column(array, lane) for array in (xp, fp)]
                point = f"{x.code}[{lane}]" if x.t.lane else x.code
                return f"uju_np_interp({places[0]}, {xs}, {places[1]}, {fs}, {xp.total}, {point})"

            value = self._at_each_lane("f", x.t.lane or xp.t.lane or fp.t.lane, call)
            for side, op, end in (("left", "<", "0"), ("right", ">", f"({xp.total} - 1)")):
                if side in outside:
                    value = self.chosen(self.compare(op, x, xp.at([end]), node), outside[side], value, node)
            return value

        return self.elementwise(value_at, [self._operand(found["x"])], node)

    def call_numpy_searchsorted(self, node: ir.Call) -> Val:
        found = self._named(node, "a", "v", "side")
        side = self._constant(found.get("side"), "left", "the side of np.searchsorted")
        if side not in ("left", "right"):
            raise self.fail(node, "the side of np.searchsorted is 'left' or 'right'")
        array, stride = self._sorted_column(found["a"])

        def place_of(x: Val) -> Val:
            x = self.temp(self.to_kind(x, "f"))

            def call(lane: str) -> str:
                point = f"{x.code}[{lane}]" if x.t.lane else x.code
                after = int(side == "right")
                return f"uju_np_searchsorted({_column(array, lane)}, {array.total}, {stride}, {point}, {after})"

            return self._at_each_lane("i", x.t.lane or array.t.lane, call)

        return self.elementwise(place_of, [self._operand(found["v"])], node)

    def call_numpy_polyval(self, node: ir.Call) -> Val:
        found = self._named(node, "p", "x")
        coefficients = self.stored(self._array(found["p"]), node)
        if len(coefficients.counts) != 1:
            raise self.fail(node, "the coefficients of np.polyval must be one-dimensional")

        def value_at(x: Val) -> Val:
            x = self.temp(x)
            kind = self.wider_item((coefficients, x), node)
            start = self.constant(0.0 if kind == "f" else 0)
            lanes = coefficients if coefficients.t.lane == x.t.lane else self._spread_over(coefficients, x.t.lane)
            return self._folded(
                lanes, start, lambda found, p: self.binary("+", self.binary("*", found, x, node), p, node), node
            )

        return self.elementwise(value_at, [self._operand(found["x"])], node)

    def _spread_over(self, source: Elements, lane: bool) -> Elements:
        """원소를 레인 값으로 바꾼 배열입니다. 이미 레인 값이면 그대로입니다."""
        if not lane or source.t.lane:
            return source
        return self.computed(source.t.shape, lambda index: self.to_lane(source.at(index)), counts=source.counts)


def _column(array: Elements, lane: str) -> str:
    """레인 하나의 원소를 가리키는 `double` 포인터입니다."""
    if not array.t.lane:
        return array.memory
    return f"((const double *){array.memory} + {lane})"


def _next(k: str) -> str:
    return str(int(k) + 1) if k.isdigit() else f"({k} + 1)"
