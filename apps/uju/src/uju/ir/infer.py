"""반환 주석과 대입에서 식의 타입을 정합니다.

타입은 정의 하나 안에서 실행 순서를 보지 않고 정합니다. 지역 이름의 타입은 그 이름에 대입한 모든 값의 타입을 합친
것입니다. 정수와 실수를 모두 대입하면 실수입니다. 합칠 수 없거나 정할 근거가 없으면 :data:`UNKNOWN` 이고, 그것만으로
정의를 거절하지는 않습니다.

| 근거 | 타입을 정하는 식 |
| :--- | :--- |
| 반환 주석 | 모델 읽기와 `return_value()` |
| Record 필드의 주석 | `rec.X` |
| 상수와 모듈 상수의 값 (`IntEnum` 은 정수, `StrEnum` 은 문자) | 그 상수 |
| :mod:`uju.ir.vocabulary` 에 적은 종류 | 입력 읽기, 실행 스칼라, 함수 호출 |
"""

from __future__ import annotations

import types
import weakref
from collections.abc import Collection, Iterable, Mapping

from . import nodes as ir
from .model import ProductView
from .numpytypes import array_attribute, numpy_type
from .valuetypes import (
    BOOL,
    FLOAT,
    INT,
    SCALARS,
    SERIES,
    STR,
    UNKNOWN,
    ValueType,
    arithmetic,
    array_of,
    join,
    joined,
    parsed_type,
    record_fields,
    stretched_ndim,
    value_type,
)
from .vocabulary import FUNCTIONS, INPUT_METHODS, RUN_SCALARS

#: 지역 이름의 타입이 더 바뀌지 않을 때까지 본문을 다시 훑는 최대 횟수입니다.
_ROUNDS = 8
_NOTHING: Mapping[str, ValueType] = types.MappingProxyType({})


class TypeInference:
    """정의나 함수 하나에서 지역 이름과 식의 타입을 정합니다."""

    def __init__(
        self,
        code: ir.Code,
        model_returns: Mapping[str, ValueType] = _NOTHING,
        time_methods: Collection[str] = (),
        *,
        arguments: Iterable[ValueType] = (),
    ) -> None:
        """`model_returns` 는 모델 정의마다의 반환 타입이고 `time_methods` 는 시간 메서드의 이름입니다.

        `arguments` 는 함수일 때 인자의 타입입니다.
        """
        self.model_returns = model_returns
        self.time_methods = time_methods
        #: 타입을 정하지 않은 지역 이름을 읽었는지입니다.
        self._reads_unsettled = False
        #: 지역 이름마다의 타입입니다.
        self.locals: dict[str, ValueType] = {"t": INT} if code.is_time_method else {}
        if isinstance(code, ir.Function):
            self.locals.update(zip(code.parameters, arguments, strict=True))
        #: 이 정의나 함수의 반환 타입입니다. 함수의 것은 본문에서 정합니다.
        self.returns = parsed_type(code.returns) if isinstance(code, ir.Definition) else UNKNOWN
        self._settle([node for node in ir.walk(code.body) if isinstance(node, _ASSIGNMENTS)])
        if isinstance(code, ir.Function) and (returned := code.returned):
            self.returns = joined(map(self.type_of, returned))

    def _settle(self, assignments: list[ir.Node]) -> None:
        """대입을 되풀이해 훑어 지역 이름의 타입을 정합니다.

        타입을 아직 정하지 않은 이름을 읽는 대입은 다음에 봅니다. 루프의 앞바퀴에서 대입한 이름을 읽는 식이 그렇습니다.
        끝까지 정하지 못한 이름은 모르는 타입입니다.
        """
        for waits in (True, False):
            for _ in range(_ROUNDS):
                before = dict(self.locals)
                for node in assignments:
                    self._assign(node, waits=waits)
                if self.locals == before:
                    break

    def _assign(self, node: ir.Node, *, waits: bool) -> None:
        """대입 하나를 지역 이름의 타입에 더합니다. `waits` 이면 타입을 정하지 않은 이름을 읽는 대입은 건너뜁니다."""
        self._reads_unsettled = False
        match node:
            case ir.Assign(target=ir.Local(name=name), value=value):
                assigned = self.type_of(value)
            case ir.AugAssign(target=ir.Local(name=name) as target, op=op, value=value):
                # 배열을 그 자리에서 고치는 연산은 원소의 종류를 바꾸지 않습니다. `held += other` 는 조건 배열입니다.
                current = self.type_of(target)
                assigned = current if current.kind == "array" else arithmetic(op, current, self.type_of(value))
            case ir.ForRange(var=name) | ir.Gather(var=name):
                assigned = INT
            case _:
                return
        if waits and self._reads_unsettled:
            return
        current = self.locals.get(name)
        self.locals[name] = assigned if current is None else join(current, assigned)

    # ---- 식 --------------------------------------------------------------------------------------

    def type_of(self, node: ir.Node) -> ValueType:
        """식의 타입입니다. 식의 종류마다 `type_<종류>` 메서드가 정합니다."""
        return getattr(self, f"type_{ir.kind_name(node)}")(node)

    def type_const(self, node: ir.Const) -> ValueType:
        return value_type(node.value)

    def type_global(self, node: ir.Global) -> ValueType:
        return value_type(node.value)

    def type_local(self, node: ir.Local) -> ValueType:
        found = self.locals.get(node.name)
        self._reads_unsettled |= found is None
        return UNKNOWN if found is None else found

    def type_unary(self, node: ir.Unary) -> ValueType:
        if node.op == "not":
            return BOOL
        operand = self.type_of(node.operand)
        return INT if operand == BOOL else operand

    def type_binary(self, node: ir.Binary) -> ValueType:
        return arithmetic(node.op, self.type_of(node.left), self.type_of(node.right))

    def type_compare(self, node: ir.Compare) -> ValueType:
        sides = self.type_of(node.left), self.type_of(node.right)
        return array_of("bool", stretched_ndim(sides)) if any(side.kind == "array" for side in sides) else BOOL

    def type_logic(self, node: ir.Logic) -> ValueType:
        # 커널처럼, 빌드할 때 정해지는 앞의 값은 건너뛰거나 거기서 끝냅니다.
        values = list(node.values)
        while len(values) > 1 and isinstance(values[0], ir.Const | ir.Global):
            if bool(values[0].value) != (node.op == "and"):
                return self.type_of(values[0])
            del values[0]
        return joined(map(self.type_of, values))

    def type_choose(self, node: ir.Choose) -> ValueType:
        if isinstance(node.test, ir.Const | ir.Global):
            # 커널은 빌드할 때 정해지는 조건이면 고른 쪽만 계산합니다.
            return self.type_of(node.body if node.test.value else node.orelse)
        return join(self.type_of(node.body), self.type_of(node.orelse))

    def type_index(self, node: ir.Index) -> ValueType:
        base = self.type_of(node.value)
        match base.kind:
            case "str":
                return STR
            case "tuple":
                return _tuple_item(base, node)
            case "array" if all(isinstance(item, ir.Whole) for item in node.items) and len(node.items) == 1:
                return base
            case "array" if any(isinstance(item, ir.Whole) for item in node.items):
                return array_of(base.item, None)
            case "array":
                return _element(base, sum(not isinstance(item, ir.Slice) for item in node.items))
        return UNKNOWN

    def type_slice(self, node: ir.Slice) -> ValueType:
        return UNKNOWN

    def type_whole(self, node: ir.Whole) -> ValueType:
        return UNKNOWN

    def type_field(self, node: ir.Field) -> ValueType:
        base = self.type_of(node.value)
        if base.kind == "array":
            return array_attribute(base, node.name)
        return record_fields(base.record).get(node.name, UNKNOWN) if base.kind == "record" else UNKNOWN

    def type_pack(self, node: ir.Pack) -> ValueType:
        return ValueType("tuple", items=tuple(map(self.type_of, node.items)))

    def type_text(self, node: ir.Text) -> ValueType:
        return STR

    def type_model_read(self, node: ir.ModelRead) -> ValueType:
        if node.name in self.time_methods and not node.called:
            return SERIES
        return self.model_returns.get(node.name, UNKNOWN)

    def type_run_scalar(self, node: ir.RunScalar) -> ValueType:
        return SCALARS[RUN_SCALARS[node.name].kind]

    def type_return_slot(self, node: ir.ReturnSlot) -> ValueType:
        return self.returns if node.record is None else ValueType("record", record=node.record)

    def type_input_read(self, node: ir.InputRead) -> ValueType:
        kind = INPUT_METHODS[node.method].kind
        if kind == "lanes":
            return array_of("float", 1)
        if kind != "default":
            return SCALARS[kind]
        if node.method == "run_param":
            return self.type_of(node.args[1]) if len(node.args) > 1 else UNKNOWN
        default = dict(node.keywords).get("default")
        if default is None:
            return UNKNOWN
        found = self.type_of(default)
        # 계약 필드와 전역 값의 수는 실수로 읽습니다(`Uju.policy_field`).
        return FLOAT if found.is_number else found

    def type_gather(self, node: ir.Gather) -> ValueType:
        value = self.type_of(node.value)
        match node.function:
            case "builtins.any" | "builtins.all":
                return BOOL
            case "builtins.sum":
                return arithmetic("+", INT, value)
            case "numpy.array" if value.kind == "array":
                return array_of(value.item, None if value.ndim is None else value.ndim + 1)
            case "numpy.array":
                return array_of(value.kind, 1)
        return value if node.default is None else join(value, self.type_of(node.default))

    def type_function_call(self, node: ir.FunctionCall) -> ValueType:
        return _function_types(node.function, tuple(map(self.type_of, node.args)))

    def type_call(self, node: ir.Call) -> ValueType:
        args = [self.type_of(arg) for arg in node.args]
        if node.function.startswith("numpy."):
            return numpy_type(node, args) if args else UNKNOWN
        kind = FUNCTIONS[node.function].kind if node.function in FUNCTIONS else "computed"
        if kind in SCALARS:
            return SCALARS[kind]
        if not args:
            return UNKNOWN
        if kind == "argument":
            return INT if args[0] == BOOL else args[0]
        if kind == "widest":
            # 커널은 bool 끼리의 `min` 과 `max` 도 정수로 계산합니다.
            made = joined(args)
            return INT if made == BOOL else made
        match node.function:
            case "calendar.monthrange":
                return ValueType("tuple", items=(INT, INT))
            case "uju.text_array":
                return array_of("str", len(args))
            case "uju.at" if args[0].kind == "array" and args[0].ndim == len(args) - 1:
                return SCALARS.get(args[0].item, UNKNOWN)
            case "uju.lane_at" if args[0].kind == "array":
                ndim = args[0].ndim
                return array_of(args[0].item, None if ndim is None else ndim - (len(args) - 1))
        return UNKNOWN


#: 이름의 타입을 정하는 문장과 식입니다.
_ASSIGNMENTS = (ir.Assign, ir.AugAssign, ir.ForRange, ir.Gather)


#: 함수마다, 인자의 타입에서 반환 타입으로의 사전입니다. 함수의 IR 이 사라지면 함께 사라집니다.
_FUNCTION_TYPES: weakref.WeakKeyDictionary[ir.Function, dict[tuple[ValueType, ...], ValueType]] = (
    weakref.WeakKeyDictionary()
)


def _function_types(function: ir.Function, args: tuple[ValueType, ...]) -> ValueType:
    """`args` 타입의 인자로 부른 함수의 반환 타입입니다."""
    known = _FUNCTION_TYPES.setdefault(function, {})
    if args not in known:
        known[args] = TypeInference(function, arguments=args).returns
    return known[args]


def _element(base: ValueType, indices: int) -> ValueType:
    """배열의 앞 축 `indices` 개에 첨자를 준 값입니다."""
    if base.ndim is None:
        return UNKNOWN if indices else base
    left = base.ndim - indices
    if left == 0:
        return SCALARS.get(base.item, UNKNOWN)
    return array_of(base.item, left) if left > 0 else UNKNOWN


def _tuple_item(base: ValueType, node: ir.Index) -> ValueType:
    match node.items:
        case (ir.Const(value=int(position)),) if -len(base.items) <= position < len(base.items):
            return base.items[position]
    return UNKNOWN


def model_types(view: ProductView) -> dict[str, TypeInference]:
    """상품의 정의마다 타입을 정합니다. 모델 문법에 없는 코드가 있는 정의는 뺍니다."""
    time_methods = {name for name, definition in view.definitions.items() if definition.is_time_method}
    return {
        name: TypeInference(definition, view.returns, time_methods)
        for name, definition in view.definitions.items()
        if not definition.rejections
    }
