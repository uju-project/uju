"""numpy 함수의 값과 배열의 속성의 타입을 정합니다. 타입 추론(:mod:`uju.ir.infer`)이 씁니다."""

from __future__ import annotations

from collections.abc import Sequence

from . import nodes as ir
from .valuetypes import (
    BOOL,
    INT,
    NONE,
    SCALARS,
    UNKNOWN,
    ValueType,
    arithmetic,
    array_of,
    dtype_item,
    item_of,
    joined,
    product,
    stretched_ndim,
    widest,
)
from .vocabulary import FUNCTIONS


def array_attribute(array: ValueType, name: str) -> ValueType:
    """배열의 속성의 타입입니다."""
    match name:
        case "shape" if array.ndim is not None:
            return ValueType("tuple", items=(INT,) * array.ndim)
        case "size" | "ndim":
            return INT
        case "T":
            return array
    return UNKNOWN


def numpy_type(node: ir.Call, args: Sequence[ValueType]) -> ValueType:
    """numpy 함수를 부른 값의 타입입니다. `args` 는 위치 인자의 타입이고 하나 이상이어야 합니다."""
    spec = FUNCTIONS[node.function]
    given = [_listed(arg) for arg in args if arg != NONE]
    first = given[0]
    name = node.function.removeprefix("numpy.")
    kept = spec.kind == "argument" and name in _KEPT
    if spec.each:
        made = _each("widest", given[:1], stretched=given) if kept else _each(spec.kind, given)
        # 커널은 bool 끼리의 `np.maximum` 을 정수로 계산합니다.
        return INT if made == BOOL and spec.kind == "widest" else made
    if spec.reduces:
        item = item_of(first) if kept else _item(spec.kind, given[:1])
        if _axis(node) is None:
            return SCALARS.get(item, UNKNOWN)
        return _of_ndim(item, first.ndim and first.ndim - 1)
    match name:
        case "zeros" | "ones":
            return array_of(_dtype(node, "float"), _shape_ndim(args[0]))
        case "full" if len(args) > 1:
            return array_of(_dtype(node, args[1].kind), _shape_ndim(args[0]))
        case "array" | "zeros_like" | "ones_like" | "full_like":
            return array_of(_dtype(node, first.item), first.ndim)
        case "copy" | "transpose":
            return first
        case "reshape" if len(args) > 1:
            return array_of(first.item, _shape_ndim(args[1]))
        case "arange":
            return array_of(widest(*map(item_of, given)), 1)
        case "linspace":
            return array_of("float", 1)
        case "concatenate" if args[0].kind == "tuple" and args[0].items:
            return joined(map(_listed, args[0].items))
        case "outer":
            return array_of(widest(*map(item_of, given)), 2)
        case "cumsum" | "cumprod":
            return array_of(_item("argument", given), 1 if _axis(node) is None else first.ndim)
        case "diff":
            return first
        case "dot" | "matmul" if len(given) == 2:
            return product(*given)
        case "power":
            return arithmetic("**", *given) if len(given) == 2 else UNKNOWN
        case "where" if len(given) == 3:
            return _each("widest", given[1:], stretched=given)
        case "interp":
            return _each("float", given[:1])
        case "searchsorted" if len(given) > 1:
            return _each("int", given[1:2])
        case "polyval" if len(given) > 1:
            return _each(widest(*map(item_of, given)), given[1:2])
    return UNKNOWN


#: bool 을 받으면 bool 을 내는 함수입니다. 다른 `argument` 함수(`np.sum`, `np.sign`)는 bool 을 정수로 셉니다.
_KEPT = frozenset({"abs", "floor", "ceil", "trunc", "round", "min", "max"})


def _listed(value: ValueType) -> ValueType:
    """튜플은 그 값을 담은 배열의 타입입니다. numpy 함수는 튜플을 배열로 바꿉니다."""
    if value.kind != "tuple" or not value.items:
        return value
    rows = [_listed(item) for item in value.items]
    ndim = rows[0].ndim if rows[0].kind == "array" else 0 if rows[0].is_number else None
    return array_of(widest(*map(item_of, rows)), None if ndim is None else ndim + 1)


def _item(kind: str | None, values: Sequence[ValueType]) -> str | None:
    """원소의 종류입니다. `kind` 는 :attr:`uju.ir.vocabulary.FunctionSpec.kind` 입니다."""
    if kind == "argument":
        return "int" if item_of(values[0]) == "bool" else item_of(values[0])
    return widest(*map(item_of, values)) if kind == "widest" else kind


def _each(kind: str | None, values: Sequence[ValueType], stretched: Sequence[ValueType] | None = None) -> ValueType:
    """원소마다 계산한 값입니다. 모양은 `stretched` 를 늘려 맞춘 것이고, 적지 않으면 `values` 를 씁니다."""
    stretched = stretched or values
    if any(value.kind == "array" for value in stretched):
        return array_of(_item(kind, values), stretched_ndim(stretched))
    return SCALARS.get(_item(kind, values), UNKNOWN) if all(value.is_number for value in stretched) else UNKNOWN


def _of_ndim(item: str | None, ndim: int | None) -> ValueType:
    """차원 수가 0 이면 수입니다. 차원 수를 모르면 수인지 배열인지도 모릅니다."""
    if ndim is None:
        return UNKNOWN
    return array_of(item, ndim) if ndim else SCALARS.get(item, UNKNOWN)


def _axis(node: ir.Call) -> ir.Node | None:
    """`axis` 인자입니다. 적지 않았거나 `None` 이면 `None` 입니다."""
    axis = node.args[1] if len(node.args) > 1 else dict(node.keywords).get("axis")
    return None if isinstance(axis, ir.Const) and axis.value is None else axis


def _dtype(node: ir.Call, default: str | None) -> str | None:
    """`dtype` 이 정한 원소의 종류입니다. 적지 않았으면 `default` 입니다."""
    match dict(node.keywords).get("dtype"):
        case None:
            return default
        case ir.Global(value=dtype) | ir.Const(value=dtype):
            return dtype_item(dtype)
    return None


def _shape_ndim(shape: ValueType) -> int | None:
    """모양을 적은 인자가 정하는 차원 수입니다."""
    return len(shape.items) if shape.kind == "tuple" else 1 if shape.is_number else None
