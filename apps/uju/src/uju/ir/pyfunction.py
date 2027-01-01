"""정의의 본문을 파이썬 함수로 컴파일합니다.

해석기(:mod:`uju.ir.interpret`)는 이 함수로 정의를 계산합니다. 모델의 메서드와 모양이 같고 `self` 만 다릅니다. 여기서
`self` 는 모델 인스턴스가 아니라 :class:`~uju.ir.interpret.Evaluator` 이며, 다음과 같이 읽습니다.

| 모델의 코드 | 컴파일한 코드 |
| :--- | :--- |
| `self.X` | `self.read("X")` |
| `self.X(t - 1)` | `self.read_at("X", t - 1)` |
| `self.table_lookup(…)`, `self.scenario_id` | `self.instance.table_lookup(…)`, `self.instance.scenario_id` |

나머지 연산과 호출은 모델이 쓴 그대로이고 순서도 같습니다. 그래서 다음 셋을 빼면 값과 예외가 모델의 메서드를 실행한 것과
같습니다. 셋 다 C 커널과 값을 맞추려는 것입니다.

- `sum` 은 값을 차례로 더하기만 합니다(:func:`_added`).
- 타입 추론(:mod:`uju.ir.infer`)이 실수 배열로 정한 값은 언제나 실수 배열입니다. `np.arange(4) * x` 의 `x` 가
  `1.5 if … else 0` 이면 파이썬에서는 `x` 가 정수 `0` 인 시나리오에서만 정수 배열이 됩니다. 정수 배열은 원소에 쓰는
  실수의 소수점 아래를 버리고, 0 으로 나눈 값이 실수 배열과 다릅니다. C 커널은 배열의 자료형을 실행하기 전에 정하므로
  시나리오마다 바꿀 수 없습니다.
- 수로 계산하는 bool 은 정수 0, 1 입니다(:meth:`_Builder.whole`). 계약 필드, 표, 배열 원소는 numpy 의 수이고 그 비교는
  `np.bool_` 입니다. `np.bool_` 끼리는 `+` 가 「또는」이고 `-` 와 부호는 `TypeError` 라서, 그대로 두면
  `(self.x > 0) + (self.y > 0)` 이 2 가 아니라 1 입니다. 조건 배열에서 꺼낸 원소와 `np.where(a, b, c)` 가 고른 bool 도
  같습니다.
- 조건 배열도 더하고 빼는 자리와 수를 계산하는 함수에서는 정수 0, 1 의 배열입니다(:func:`_counted`). numpy 는 조건
  배열끼리의 `+` 를 「또는」으로, `np.sqrt(held)` 를 `float16` 으로, `np.square(held)` 와 `held ** other` 를 `int8` 로
  계산합니다. 커널은 조건 배열끼리의 `+` 를 받지 않고 나머지는 정수와 실수로 계산합니다. 커널이 정수로 정한 값이 여기서는
  bool 일 수 있어서, 더하는 자리에서 언제나 수로 바꿔야 두 경로의 값이 같습니다. 조건 배열끼리의 `*` 는 numpy 와 커널
  모두 「그리고」라서 그대로 둡니다.

함수의 이름, 파일, 줄 번호도 모델 소스의 것이라 본문에서 난 예외의 트레이스백은 모델 파일의 그 줄을 가리킵니다. 모델이
`def` 로 쓴 함수도 같은 방법으로 컴파일합니다.
"""

from __future__ import annotations

import ast
import functools
import operator
import weakref
from collections.abc import Callable, Iterable, Mapping
from typing import Any

import numpy as np

from ..definitions import new_return_value
from ..lanes import LaneWidth, current_lanes
from . import nodes as ir
from .infer import TypeInference
from .valuetypes import BIT_OPERATIONS, BOOL, FLOAT, INT, SCALARS, UNKNOWN, ValueType, arithmetic, item_of
from .vocabulary import FUNCTIONS, FunctionSpec

_OPERATORS: dict[str, type[ast.AST]] = {
    "+": ast.Add,
    "-": ast.Sub,
    "*": ast.Mult,
    "/": ast.Div,
    "//": ast.FloorDiv,
    "%": ast.Mod,
    "**": ast.Pow,
    "@": ast.MatMult,
    "&": ast.BitAnd,
    "|": ast.BitOr,
    "^": ast.BitXor,
}
_UNARY_OPERATORS: dict[str, type[ast.AST]] = {"-": ast.USub, "+": ast.UAdd, "~": ast.Invert, "not": ast.Not}
_COMPARISONS: dict[str, type[ast.AST]] = {
    "==": ast.Eq,
    "!=": ast.NotEq,
    "<": ast.Lt,
    "<=": ast.LtE,
    ">": ast.Gt,
    ">=": ast.GtE,
}
_LOGIC_OPERATORS: dict[str, type[ast.AST]] = {"and": ast.And, "or": ast.Or}

#: 정의마다 컴파일한 본문입니다. 정의가 사라지면 함께 사라집니다. ujuboard 는 모델을 고칠 때마다 IR 을 새로 만듭니다.
_BODIES: weakref.WeakKeyDictionary[ir.Definition, Callable[..., Any]] = weakref.WeakKeyDictionary()
#: 함수마다, 인자의 타입에서 컴파일한 본문으로의 사전입니다.
_FUNCTIONS: weakref.WeakKeyDictionary[ir.Function, dict[tuple[ValueType, ...], Callable[..., Any]]] = (
    weakref.WeakKeyDictionary()
)


def body_function(definition: ir.Definition, returns: Mapping[str, ValueType]) -> Callable[..., Any]:
    """본문을 컴파일한 함수입니다. 프로퍼티는 `(self)`, 시간 메서드는 `(self, t)` 를 받습니다.

    `returns` 는 모델 정의마다의 반환 타입(`ModelIR.returns`)입니다. 정의마다 한 번 컴파일합니다. 받지 않는 코드가 있는
    정의는 `ValueError` 입니다.
    """
    function = _BODIES.get(definition)
    if function is not None:
        return function
    if definition.rejections:
        first = definition.rejections[0]
        raise ValueError(f"Cannot interpret because of a form outside the spec: {first.describe()}")
    parameters = ("self", "t") if definition.is_time_method else ("self",)
    function = _BODIES[definition] = _Builder(definition, TypeInference(definition, returns)).body_function(parameters)
    return function


def _called_function(function: ir.Function, arguments: tuple[ValueType, ...]) -> Callable[..., Any]:
    """모델이 `def` 로 쓴 함수를 `arguments` 타입의 인자로 부르는 함수입니다."""
    compiled = _FUNCTIONS.setdefault(function, {})
    if arguments not in compiled:
        builder = _Builder(function, TypeInference(function, arguments=arguments), arguments)
        compiled[arguments] = _with_read_only_arrays(builder.body_function(function.parameters))
    return compiled[arguments]


def expression_function(
    definition: ir.Definition, node: ir.Node, returns: Mapping[str, ValueType], *parameters: str
) -> Callable[..., Any]:
    """본문의 식 하나를 컴파일한 함수입니다. `(self, *parameters)` 를 받습니다.

    식이 읽는 지역 이름은 ``parameters`` 로 받습니다. `returns` 는 :func:`body_function` 의 것과 같습니다.
    """
    return _Builder(definition, TypeInference(definition, returns)).expression_function(node, ("self", *parameters))


class _Builder:
    """IR 을 파이썬 AST 로 바꿉니다. 문장은 `stmt_<종류>`, 식은 `expr_<종류>` 메서드가 바꿉니다."""

    def __init__(self, code: ir.Code, types: TypeInference, arguments: tuple[ValueType, ...] = ()) -> None:
        """`arguments` 는 함수일 때 인자의 타입입니다."""
        self.code = code
        self.types = types
        self.arguments = arguments
        #: 앞서 정한 식의 타입입니다. 키는 노드의 `id` 입니다.
        self._found: dict[int, ValueType] = {}
        #: 함수의 전역입니다. 이름은 IR 에 적힌 이름(`uju.at`, `sizes.MONTHS`)입니다. 본문이 대입하는 이름은 전역이 될
        #: 수 없으므로 지역 이름과 겹치지 않습니다.
        self.globals: dict[str, Any] = {}

    # ---- 타입 ------------------------------------------------------------------------------------

    def type_of(self, node: ir.Node) -> ValueType:
        """식의 타입입니다. 항이 수백 개인 합도 항마다 한 번만 정합니다."""
        found = self._found.get(id(node))
        if found is None:
            if isinstance(node, ir.Binary):
                found = arithmetic(node.op, self.type_of(node.left), self.type_of(node.right))
            else:
                found = self.types.type_of(node)
            self._found[id(node)] = found
        return found

    def real(self, node: ir.Node) -> ast.expr:
        """배열과 함께 계산하는 식입니다. 실수로 정한 수가 파이썬에서 정수이면 실수로 바꿉니다."""
        if isinstance(node, ir.Pack):
            return ast.Tuple([self.real(item) for item in node.items], ast.Load())
        value = self.expr(node)
        if isinstance(node, ir.Const) or self.type_of(node) != FLOAT:
            return value
        return ast.Call(self.name("uju.real", _real), [value], [])

    def whole(self, node: ir.Node, *, counting: bool = False) -> ast.expr:
        """수로 계산하는 자리의 식입니다. 실행할 때 `np.bool_` 이면 정수 0, 1 로 바꿉니다.

        타입을 모르는 값과 비교한 결과도 bool 로 정하므로 실행할 때 배열일 수 있습니다. 그 배열은 그대로 두고(:func:`_whole`),
        더하고 빼는 자리(`counting`)에서만 정수 배열로 바꿉니다(:func:`_counted`).
        """
        value = self.expr(node)
        if isinstance(node, ir.Const):
            # 첨자의 자리에서 Python 의 bool 은 마스크라서 상수도 정수로 적습니다.
            return ast.Constant(int(node.value)) if isinstance(node.value, bool) else value
        if self.is_number(node):
            return value
        convert = self.name("uju.counted", _counted) if counting else self.name("uju.whole", _whole)
        return ast.Call(convert, [value], [])

    def is_number(self, node: ir.Node) -> bool:
        """실행할 때 bool 이 아니라고 확신하는 식인지입니다. 그런 식은 수의 자리에서 바꾸지 않아도 됩니다.

        타입 추론이 정수로 정한 식도 원소나 함수의 결과이면 확신하지 않습니다. 추론이 커널과 다르게 정한 값이 섞여도 수의
        자리에서는 언제나 수가 되게 합니다.
        """
        own = self.type_of(node)
        if own == FLOAT:
            return True
        if own != INT:
            return False
        match node:
            case ir.Local(name=name):
                return name in self.numeric_locals
            case ir.Call(function=function) if function.startswith("numpy."):
                # 정수를 세는 함수와, 인자를 수로 바꿔 부르는 함수입니다.
                spec = FUNCTIONS.get(function)
                return function in _TOTALS or function in _WIDEST or (spec is not None and spec.kind == "int")
            case ir.Call(function=function):
                return function not in _PLACED
            case ir.Binary(op=op, left=left, right=right) if op in BIT_OPERATIONS:
                return self.is_number(left) or self.is_number(right)
            case ir.Index() | ir.FunctionCall() | ir.Field():
                return False
        # 산술, 수로 고른 값(:meth:`chosen`), 모은 값, 모델과 입력을 읽은 값은 수입니다.
        return True

    @functools.cached_property
    def numeric_locals(self) -> frozenset[str]:
        """수를 담는 지역 이름입니다. 커널처럼, 수를 한 번이라도 대입하는 이름은 bool 도 수로 담습니다.

        타입 추론이 정수나 실수로 정한 이름입니다. `x = held[1]` 뿐인 이름은 bool 이라 bool 을 그대로 담고,
        `np.array([x, x])` 가 커널에서도 조건 배열입니다.
        """
        found = {name for name, own in self.types.locals.items() if own.kind in _COUNTED}
        if isinstance(self.code, ir.Definition) and self.code.is_time_method:
            found.add("t")
        return frozenset(found)

    def stored_number(self, node: ir.Node, numeric: bool) -> ast.expr:
        """이름에 담거나 돌려주는 식입니다. 수를 담는 곳이면 bool 을 정수로 바꿉니다."""
        return self.whole(node) if numeric else self.expr(node)

    def counted(self, node: ir.Node, side: Callable[[ir.Node], ast.expr]) -> ast.expr:
        """`side` 로 만든 식입니다. 실행할 때 조건 배열이나 `np.bool_` 이면 정수로 바꿉니다(:func:`_counted`)."""
        value, own = side(node), self.type_of(node)
        if isinstance(node, ir.Const) or "float" in (own.kind, own.item):
            return value
        return ast.Call(self.name("uju.counted", _counted), [value], [])

    def chosen(self, node: ir.Choose | ir.Logic, values: Iterable[ir.Node]) -> list[ast.expr]:
        """여럿 가운데 하나를 고르는 식의 값들입니다. 고른 값이 수이면 bool 도 수로 바꿉니다."""
        numeric = self.type_of(node).kind in _COUNTED
        return [self.stored_number(value, numeric) for value in values]

    def fitted(self, value: ast.expr, own: ValueType, wanted: ValueType) -> ast.expr:
        """원소의 종류가 `own` 인 배열을 `wanted` 의 종류로 바꾼 식입니다. 종류가 같거나 배열이 아니면 그대로입니다."""
        dtype = _ITEM_DTYPES.get(wanted.item)
        if not (own.kind == wanted.kind == "array") or own.item in (None, wanted.item) or dtype is None:
            return value
        convert = ast.Attribute(value, "astype", ast.Load())
        return ast.Call(convert, [self.name(f"numpy.{dtype.__name__}", dtype)], [])

    # ---- 함수 ------------------------------------------------------------------------------------

    def body_function(self, parameters: tuple[str, ...]) -> Callable[..., Any]:
        # 값 없는 주석(`x: None`)은 이름을 지역 변수로만 만듭니다. 대입하기 전에 읽으면 모델의 메서드처럼
        # `UnboundLocalError` 입니다.
        declarations = [
            ast.AnnAssign(ast.Name(name, ast.Store()), ast.Constant(None), None, simple=1)
            for name in sorted(self.code.locals.difference(parameters))
        ]
        return self.function(parameters, [*declarations, *self.received(), *self.block(self.code.body)])

    def received(self) -> list[ast.stmt]:
        """함수가 받은 배열을, 본문이 그 이름에 다시 대입하는 배열과 같은 종류로 바꾸는 문장입니다."""
        found: list[ast.stmt] = []
        parameters = self.code.parameters if isinstance(self.code, ir.Function) else ()
        for name, own in zip(parameters, self.arguments, strict=True):
            read = ast.Name(name, ast.Load())
            value = self.stored(name, read, own)
            if own in (BOOL, INT, UNKNOWN) and name in self.numeric_locals:
                # 본문이 수도 대입하는 이름입니다. 받은 bool 도 수로 둡니다.
                value = ast.Call(self.name("uju.whole", _whole), [read], [])
            if value is not read:
                found.append(ast.Assign([ast.Name(name, ast.Store())], value))
        return found

    def stored(self, name: str, value: ast.expr, own: ValueType, source: ir.Node | None = None) -> ast.expr:
        """지역 이름에 대입하는, 타입이 `own` 인 값입니다. `source` 는 그 값의 식입니다.

        커널은 원소의 종류를 바꿀 수 없는 이름이 정수 배열과 실수 배열을 모두 담으면 옮기지 않습니다.
        """
        fitted = self.fitted(value, own, self.types.locals[name])
        return value if fitted is value or ir.keeps_kind(self.code.body, name, source) else fitted

    def expression_function(self, node: ir.Node, parameters: Iterable[str]) -> Callable[..., Any]:
        return self.function(parameters, [ast.Return(self.expr(node))])

    def function(self, parameters: Iterable[str], body: list[ast.stmt]) -> Callable[..., Any]:
        name = self.code.name
        arguments = [ast.arg(parameter) for parameter in parameters]
        function = ast.FunctionDef(
            name=name,
            args=ast.arguments(posonlyargs=[], args=arguments, kwonlyargs=[], kw_defaults=[], defaults=[]),
            body=body,
            decorator_list=[],
            type_params=[],
        )
        module = ast.Module([_at_line(function, self.code.start_line)], type_ignores=[])
        code = compile(ast.fix_missing_locations(module), self.code.path or f"<uju {name}>", "exec")
        namespace: dict[str, Any] = {}
        exec(code, self.globals, namespace)  # noqa: S102 (IR 로 만든 코드입니다)
        return namespace[name]

    def name(self, name: str, value: Any) -> ast.expr:
        """함수의 전역에 둔 값을 읽는 식입니다. 이름이 같은 다른 값이 있으면 이름을 다르게 합니다."""
        while self.globals.setdefault(name, value) is not value:
            name += "'"
        return ast.Name(name, ast.Load())

    # ---- 문장 ------------------------------------------------------------------------------------

    def block(self, statements: Iterable[ir.Node]) -> list[ast.stmt]:
        return [python for node in statements for python in self.statement(node)] or [ast.Pass()]

    def statement(self, node: ir.Node) -> list[ast.stmt]:
        return [_at_line(getattr(self, f"stmt_{ir.kind_name(node)}")(node), node.line)]

    def stmt_assign(self, node: ir.Assign) -> ast.stmt:
        if not isinstance(node.target, ir.Local):
            return ast.Assign([self.target(node.target)], self.expr(node.value))
        name = node.target.name
        value = self.stored_number(node.value, name in self.numeric_locals)
        return ast.Assign([self.target(node.target)], self.stored(name, value, self.type_of(node.value), node.value))

    def stmt_aug_assign(self, node: ir.AugAssign) -> ast.stmt:
        if isinstance(node.target, ir.Local):
            counts = node.op not in BIT_OPERATIONS and node.target.name in self.numeric_locals
        else:
            # 조건 배열의 원소에서 bool 을 빼면 `np.bool_` 끼리라 `TypeError` 입니다. 커널은 수로 빼고 참인지를 담습니다.
            counts = node.op == "-"
        value = self.stored_number(node.value, counts)
        return ast.AugAssign(self.target(node.target), _OPERATORS[node.op](), value)

    def target(self, node: ir.Node) -> ast.expr:
        target = self.expr(node)
        target.ctx = ast.Store()
        return target

    def stmt_if(self, node: ir.If) -> ast.stmt:
        return ast.If(self.expr(node.test), self.block(node.body), self.block(node.orelse) if node.orelse else [])

    def stmt_for_range(self, node: ir.ForRange) -> ast.stmt:
        bounds = [self.whole(bound) for bound in (node.start, node.stop, node.step)]
        numbers = ast.Call(self.name("builtins.range", range), bounds, [])
        return ast.For(ast.Name(node.var, ast.Store()), numbers, self.block(node.body), [])

    def stmt_while(self, node: ir.While) -> ast.stmt:
        return ast.While(self.expr(node.test), self.block(node.body), [])

    def stmt_break(self, node: ir.Break) -> ast.stmt:
        return ast.Break()

    def stmt_return(self, node: ir.Return) -> ast.stmt:
        if node.value is None:
            return ast.Return(None)
        declared = self.types.returns
        if isinstance(self.code, ir.Function):
            # 커널처럼, 수를 돌려주는 `return` 이 하나라도 있으면 bool 도 수로 돌려줍니다.
            value = self.stored_number(node.value, declared.kind in _COUNTED)
            return ast.Return(self.fitted(value, self.type_of(node.value), declared))
        # 값을 부른 쪽의 `shape_value` 가 선언한 종류와 모양으로 바꿉니다. 커널이 선언한 자리에 담는 것과 같습니다.
        return ast.Return(self.expr(node.value))

    def stmt_effect(self, node: ir.Effect) -> ast.stmt:
        return ast.Expr(self.expr(node.call))

    def stmt_try(self, node: ir.Try) -> ast.stmt:
        errors = ast.Tuple([self.error(error) for error in node.catches], ast.Load())
        handler = ast.ExceptHandler(errors, None, self.block(node.handler))
        return ast.Try(self.block(node.body), [handler], [], [])

    def stmt_fail(self, node: ir.Fail) -> ast.stmt:
        message = [] if node.message is None else [self.expr(node.message)]
        return ast.Raise(ast.Call(self.error(node.error), message, []), None)

    def error(self, error: type[BaseException]) -> ast.expr:
        return self.name(f"builtins.{error.__name__}", error)

    def stmt_guarded(self, node: ir.Guarded) -> ast.stmt:
        return ast.With([ast.withitem(self.expr(node.context), None)], self.block(node.body))

    # ---- 식 --------------------------------------------------------------------------------------

    def expr(self, node: ir.Node) -> ast.expr:
        return _at_line(getattr(self, f"expr_{ir.kind_name(node)}")(node), node.line)

    def expr_const(self, node: ir.Const) -> ast.expr:
        return ast.Constant(node.value)

    def expr_local(self, node: ir.Local) -> ast.expr:
        return ast.Name(node.name, ast.Load())

    def expr_global(self, node: ir.Global) -> ast.expr:
        if isinstance(node.value, LaneWidth):
            # 시나리오 수는 IR 을 만들 때가 아니라 실행할 때의 값입니다(`uju.lanes`).
            return ast.Call(self.name("uju.lanes.current_lanes", current_lanes), [], [])
        return self.name(node.name, node.value)

    def expr_unary(self, node: ir.Unary) -> ast.expr:
        if node.op == "~":
            return ast.Call(self.name("uju.inverted", _inverted), [self.expr(node.operand)], [])
        # 부호는 조건 배열도 수로 계산합니다. 커널은 조건 배열의 부호를 받지 않으므로, 여기서 조건 배열인 값은 커널에서
        # 정수 배열입니다.
        operand = self.whole(node.operand, counting=True) if node.op in "+-" else self.expr(node.operand)
        return ast.UnaryOp(_UNARY_OPERATORS[node.op](), operand)

    def expr_binary(self, node: ir.Binary) -> ast.expr:
        left, right = self.type_of(node.left), self.type_of(node.right)
        arrays = [side for side in (left, right) if side.kind == "array"]
        op = _OPERATORS[node.op]()
        if arrays:
            side = self.real if all(array.item in _WHOLE for array in arrays) else self.expr
            if node.op in _COUNTING:
                return ast.BinOp(self.counted(node.left, side), op, self.counted(node.right, side))
        elif node.op in BIT_OPERATIONS:
            side = self.expr
        elif left.is_number and right.is_number:
            side = functools.partial(self.whole, counting=node.op in _COUNTING)
        elif UNKNOWN in (left, right) and all(own.is_number or own == UNKNOWN for own in (left, right)):
            # 타입을 모르는 쪽은 배열일 수 있습니다. 조건 배열끼리의 `*` 는 그대로 두므로 실행할 때 정합니다.
            compute = self.name(f"uju.numbers {node.op}", _NUMBERS[node.op])
            return ast.Call(compute, [self.expr(node.left), self.expr(node.right)], [])
        else:
            side = self.expr
        return ast.BinOp(side(node.left), op, side(node.right))

    def expr_compare(self, node: ir.Compare) -> ast.expr:
        return ast.Compare(self.expr(node.left), [_COMPARISONS[node.op]()], [self.expr(node.right)])

    def expr_logic(self, node: ir.Logic) -> ast.expr:
        return ast.BoolOp(_LOGIC_OPERATORS[node.op](), self.chosen(node, node.values))

    def expr_choose(self, node: ir.Choose) -> ast.expr:
        body, orelse = self.chosen(node, (node.body, node.orelse))
        return ast.IfExp(self.expr(node.test), body, orelse)

    def expr_index(self, node: ir.Index) -> ast.expr:
        items = [self.whole(item) for item in node.items]
        return ast.Subscript(
            self.expr(node.value), ast.Tuple(items, ast.Load()) if node.tuple_form else items[0], ast.Load()
        )

    def expr_slice(self, node: ir.Slice) -> ast.expr:
        return ast.Slice(*(None if part is None else self.whole(part) for part in (node.lower, node.upper, node.step)))

    def expr_whole(self, node: ir.Whole) -> ast.expr:
        return ast.Constant(Ellipsis)

    def expr_field(self, node: ir.Field) -> ast.expr:
        return ast.Attribute(self.expr(node.value), node.name, ast.Load())

    def expr_pack(self, node: ir.Pack) -> ast.expr:
        return ast.Tuple([self.expr(item) for item in node.items], ast.Load())

    def expr_text(self, node: ir.Text) -> ast.expr:
        parts: list[ast.expr] = []
        for part in node.parts:
            if isinstance(part, str):
                parts.append(ast.Constant(part))
            else:
                value, conversion, spec = part
                format_spec = None if spec is None else ast.JoinedStr([ast.Constant(spec)])
                parts.append(ast.FormattedValue(self.expr(value), conversion, format_spec))
        return ast.JoinedStr(parts)

    # ---- 호출과 모델 읽기 ------------------------------------------------------------------------

    def call(self, function: ast.expr, node: ir.Call | ir.InputRead) -> ast.expr:
        """``node`` 의 인자로 함수를 부르는 식입니다."""
        keywords = [ast.keyword(name, self.expr(value)) for name, value in node.keywords]
        return ast.Call(function, [self.expr(arg) for arg in node.args], keywords)

    def expr_call(self, node: ir.Call) -> ast.expr:
        called = self.computed_call(node)
        return self.texts(called, node) if node.function in _TEXT_MAKERS else called

    def computed_call(self, node: ir.Call) -> ast.expr:
        function = self.name(node.function, node.target)
        made = self.type_of(node)
        numpy = node.function.startswith("numpy.")
        # `np.errstate` 는 어휘에 없습니다.
        spec = FUNCTIONS.get(node.function) if numpy else None
        if node.function in _KEPT and made.kind != "array":
            # 커널은 값 하나의 bool 을 이 함수들에서 그대로 둡니다. 인자를 수로 바꾸면 값이 정수가 됩니다.
            return self.call(self.name("uju.round", _round) if node.function == "numpy.round" else function, node)
        if node.function in _WIDEST and made.kind != "array":
            # 커널은 bool 끼리의 이 함수들도 정수로 계산합니다. numpy 와 Python 은 bool 을 돌려줍니다.
            keywords = [ast.keyword(name, self.whole(value)) for name, value in node.keywords]
            return ast.Call(function, [self.whole(arg) for arg in node.args], keywords)
        if spec is not None and _computes_numbers(node.function, spec):
            # 조건 배열과 bool 을 정수로 넘깁니다. numpy 는 조건 배열을 `float16` 이나 `int8` 로 계산합니다.
            side = self.real if made.kind == "array" else self.expr
            keywords = [ast.keyword(name, side(value)) for name, value in node.keywords]
            return ast.Call(function, [self.counted(arg, side) for arg in node.args], keywords)
        if node.function == "numpy.array" and made.kind == "array" and made.item == "str":
            return ast.Call(function, [self.expr(arg) for arg in node.args], [self._text_dtype()])
        if numpy and made.kind == "array":
            keywords = [ast.keyword(name, self.real(value)) for name, value in node.keywords]
            return ast.Call(function, [self.real(arg) for arg in node.args], keywords)
        if made.kind in _COUNTED or node.function in _PLACED:
            # 수를 돌려주는 함수가 받은 bool 은 수입니다. `abs(flag)` 와 `max(flag, 0)` 은 그대로 두면 `np.bool_` 입니다.
            keywords = [ast.keyword(name, self.expr(value)) for name, value in node.keywords]
            # 조건 배열의 `np.max` 는 `np.bool_` 을 돌려줍니다. 그 값은 쓰는 자리에서 수로 바꿉니다(:meth:`is_number`).
            return ast.Call(function, [self.whole(arg) for arg in node.args], keywords)
        return self.call(function, node)

    def _text_dtype(self) -> ast.keyword:
        """문자의 배열을 `text_array` 처럼 객체 배열로 만드는 `dtype` 인자입니다.

        numpy 는 문자의 배열을 가장 긴 원소의 폭으로 만들어, 뒤에 써 넣는 더 긴 문자를 오류 없이 자릅니다. 커널은 문자를
        코드로 담아 자르지 않습니다. 원소를 문자로 정한 `np.array` 에 줍니다. 모은 원소가 없어도 문자의 배열입니다.
        """
        return ast.keyword("dtype", self.name("builtins.object", object))

    def texts(self, made: ast.expr, node: ir.Call | ir.Gather) -> ast.expr:
        """`np.array` 와 `np.where` 가 만든 배열이 폭이 정해진 문자의 배열이면 객체 배열로 바꾸는 식입니다.

        문자 배열의 원소처럼 타입을 모르는 값으로 만든 배열과 문자 둘 가운데 고르는 `np.where` 는 `dtype` 인자로 정할 수
        없어, 만든 뒤에 봅니다(:func:`_texts`). 수로 정한 것은 그대로 둡니다.
        """
        if SCALARS.get(item_of(self.type_of(node)), UNKNOWN).is_number:
            return made
        return ast.Call(self.name("uju.texts", _texts), [made], [])

    def expr_gather(self, node: ir.Gather) -> ast.expr:
        bounds = [self.whole(bound) for bound in (node.start, node.stop, node.step)]
        numbers = ast.Call(self.name("builtins.range", range), bounds, [])
        tests = [] if node.test is None else [self.expr(node.test)]
        loop = ast.comprehension(ast.Name(node.var, ast.Store()), numbers, tests, is_async=0)
        if node.function == "numpy.array":
            keywords = [self._text_dtype()] if self.type_of(node).item == "str" else []
            made = ast.Call(self.name(node.function, np.array), [ast.ListComp(self.real(node.value), [loop])], keywords)
            return self.texts(made, node)
        function = _GATHERING[node.function]
        # `sum` 은 0 에 더해 나가므로 bool 을 그대로 더해도 수입니다. `min` 과 `max` 는 커널처럼, 고르는 값 가운데 수가
        # 있을 때만 bool 도 수로 바꿉니다. 조건 배열의 원소만 고르면 bool 입니다.
        numeric = node.function != "builtins.sum" and self.type_of(node).kind in _COUNTED
        default, value = (
            None if item is None else self.stored_number(item, numeric) for item in (node.default, node.value)
        )
        keywords = [] if default is None else [ast.keyword("default", default)]
        return ast.Call(self.name(node.function, function), [ast.GeneratorExp(value, [loop])], keywords)

    def expr_function_call(self, node: ir.FunctionCall) -> ast.expr:
        function = _called_function(node.function, tuple(map(self.type_of, node.args)))
        return ast.Call(self.name(f"{node.function.name}()", function), [self.expr(arg) for arg in node.args], [])

    def expr_input_read(self, node: ir.InputRead) -> ast.expr:
        return self.call(_attribute("instance", node.method), node)

    def expr_run_scalar(self, node: ir.RunScalar) -> ast.expr:
        return _attribute("instance", node.name)

    def expr_model_read(self, node: ir.ModelRead) -> ast.expr:
        name = ast.Constant(node.name)
        if node.index is not None:
            return ast.Call(_attribute("read_at"), [name, self.whole(node.index)], [])
        read = ast.Call(_attribute("read"), [name], [])
        return ast.Call(read, [], []) if node.called else read

    def expr_return_slot(self, node: ir.ReturnSlot) -> ast.expr:
        record = node.record
        if record is None:
            argument: ast.expr = ast.Constant(None)
        else:
            argument = self.name(f"{record.__module__}.{record.__qualname__}", record)
        assert isinstance(self.code, ir.Definition)  # 파서가 함수 안의 `return_value` 를 거절합니다.
        new_value = functools.partial(new_return_value, self.code.returns)
        return ast.Call(self.name("uju.return_value", new_value), [argument], [])


def _added(values: Iterable[Any]) -> Any:
    """값을 차례로 더합니다. `sum` 은 파이썬 실수의 반올림 오차를 고치고 numpy 의 실수는 그대로 더해서, 값의 종류에 따라 마지막
    자리가 달라집니다.
    """
    return functools.reduce(operator.add, values, 0)


#: 배열 원소의 종류 가운데 정수로 계산하는 것입니다.
_WHOLE = ("bool", "int")
#: bool 을 정수로 담는 자리의 종류입니다.
_COUNTED = ("int", "float")
#: 조건 배열을 정수 배열로 바꿔 계산하는 연산자입니다. numpy 는 조건 배열끼리의 `+` 를 「또는」으로, `-` 를 `TypeError` 로,
#: `**`·`//`·`%` 를 `int8` 로, `@` 를 bool 로 계산합니다. `*` 는 「그리고」이고 `/` 는 실수라서 값이 같습니다.
_COUNTING = ("+", "-", "**", "//", "%", "@")
#: 조건 배열을 정수 배열로 바꿔 넘기는 numpy 함수입니다. 원소마다 실수를 계산하는 함수도 그렇게 합니다. numpy 는 조건
#: 배열을 받으면 작은 자료형(`float16`, `int8`)이나 bool 로 계산하거나 실패합니다.
_COUNTING_FUNCTIONS = frozenset(
    f"numpy.{name}" for name in ("square", "power", "round", "sign", "diff", "dot", "matmul", "polyval")
)
#: 값 하나의 bool 끼리도 정수를 내는 함수입니다.
_WIDEST = frozenset({"builtins.min", "builtins.max", "numpy.minimum", "numpy.maximum", "numpy.clip"})
#: 조건 배열을 받아도 정수를 내는 numpy 함수입니다.
_TOTALS = frozenset({"numpy.sum", "numpy.prod"})
#: 값 하나의 bool 을 받으면 그 bool 을 돌려주는 numpy 함수입니다.
_KEPT = frozenset(f"numpy.{name}" for name in ("abs", "floor", "ceil", "trunc", "round"))
#: 배열의 자리를 받는 함수입니다. bool 인 자리는 numpy 에서 마스크라서 정수로 바꿔 넘깁니다.
_PLACED = frozenset({"uju.at", "uju.put", "uju.text_at", "uju.lane_at", "uju.lane_put"})
#: 배열 원소의 종류마다의 자료형입니다.
_ITEM_DTYPES: dict[str | None, type[np.generic]] = {"int": np.int64, "float": np.float64}
#: 문자의 값만 받아도 폭이 정해진 문자의 배열을 새로 만드는 함수입니다. 다른 함수는 받은 배열의 자료형을 따릅니다.
_TEXT_MAKERS = frozenset({"numpy.array", "numpy.where"})


def _texts(value: Any) -> Any:
    """폭이 정해진 문자의 배열을 객체 배열로 바꿉니다. 다른 값과, 써 넣을 자리가 없는 0차원 배열은 그대로입니다."""
    return value.astype(object) if isinstance(value, np.ndarray) and value.ndim and value.dtype.kind == "U" else value


def _real(value: Any) -> Any:
    return value if isinstance(value, float | np.floating) else float(value)


def _whole(value: Any) -> Any:
    """numpy 의 bool 을 numpy 의 정수로, Python 의 bool 을 Python 의 정수로 바꿉니다. 배열은 그대로 둡니다.

    numpy 의 bool 을 Python 의 정수로 바꾸면 0 으로 나눌 때 값 대신 `ZeroDivisionError` 가 납니다. `np.where(a, b, c)` 가
    수 셋에서 고른 값은 0차원 배열이라 `np.bool_` 과 같이 바꿉니다. Python 의 bool 은 이미 정수처럼 계산하지만, 첨자의
    자리에서는 마스크라서 `w[t > 0]` 이 원소 하나가 아닙니다.
    """
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, np.bool_) or (isinstance(value, np.ndarray) and not value.ndim and value.dtype == np.bool_):
        return np.int64(value)
    return value


def _inverted(value: Any) -> Any:
    """`~` 입니다. 정수 0, 1 로 담긴 조건 배열도 「아님」으로 계산합니다.

    커널은 `~` 를 조건 배열에만 받습니다. 커널이 조건 배열로 정한 값이 여기서는 정수 배열일 수 있습니다. `x` 가 조건이고
    `FLAG` 가 빌드할 때 정해지는 `np.array([x if FLAG else 0, x])` 가 그렇습니다.
    """
    if isinstance(value, np.ndarray) and value.dtype != np.bool_:
        return value == 0
    return ~value


def _counted(value: Any) -> Any:
    """numpy 의 bool 과 조건 배열을 numpy 의 정수와 정수 배열로 바꿉니다."""
    if isinstance(value, np.ndarray) and value.ndim and value.dtype == np.bool_:
        return value.astype(np.int64)
    return _whole(value)


def _round(value: Any, decimals: Any = 0) -> Any:
    """`np.round` 입니다. 값 하나의 bool 은 그대로 돌려줍니다. numpy 는 `float16` 을 돌려줍니다."""
    if isinstance(value, bool | np.bool_) or (
        isinstance(value, np.ndarray) and not value.ndim and value.dtype == np.bool_
    ):
        return value
    return np.round(_counted(value), decimals)


def _computes_numbers(function: str, spec: FunctionSpec) -> bool:
    """조건 배열을 정수 배열로 바꿔 넘기는 numpy 함수인지입니다."""
    return (spec.each and spec.kind == "float") or function in _COUNTING_FUNCTIONS


def _numbers(operation: Callable[[Any, Any], Any], counting: bool) -> Callable[[Any, Any], Any]:
    """타입을 모르는 값의 연산입니다. `counting` 이 아닌 연산은 한쪽이 배열이면 그대로 계산합니다."""

    def compute(left: Any, right: Any) -> Any:
        if counting or not (_spans(left) or _spans(right)):
            return operation(_counted(left), _counted(right))
        return operation(left, right)

    return compute


def _spans(value: Any) -> bool:
    return isinstance(value, np.ndarray) and value.ndim > 0


#: 연산자마다의, 타입을 모르는 값의 연산입니다.
_NUMBERS: dict[str, Callable[[Any, Any], Any]] = {
    op: _numbers(operation, op in _COUNTING)
    for op, operation in {
        "+": operator.add,
        "-": operator.sub,
        "*": operator.mul,
        "/": operator.truediv,
        "//": operator.floordiv,
        "%": operator.mod,
        "**": operator.pow,
        "@": operator.matmul,
    }.items()
}


#: 범위를 돌며 모으는 함수입니다.
_GATHERING: dict[str, Callable[..., Any]] = {
    "builtins.sum": _added,
    "builtins.min": min,
    "builtins.max": max,
    "builtins.any": any,
    "builtins.all": all,
}


def _with_read_only_arrays(function: Callable[..., Any]) -> Callable[..., Any]:
    """배열 인자를 읽을 수만 있게 넘기는 함수입니다. 함수가 배열을 고치면 다른 정의의 값이 바뀔 수 있습니다."""

    @functools.wraps(function)
    def call(*args: Any) -> Any:
        result = function(*map(_read_only, args))
        if isinstance(result, np.ndarray) and not result.flags.writeable:
            # 받은 배열을 돌려주었습니다. 부른 쪽이 고칠 수 있던 배열이면 돌려받은 배열도 고칠 수 있습니다.
            received = [value for value in args if isinstance(value, np.ndarray) and np.may_share_memory(value, result)]
            result.flags.writeable = all(value.flags.writeable for value in received)
        return result

    return call


def _read_only(value: Any) -> Any:
    if not isinstance(value, np.ndarray):
        return value
    view = value.view()
    view.flags.writeable = False
    return view


def _attribute(*names: str) -> ast.expr:
    """`self.<이름>…` 입니다."""
    return functools.reduce(
        lambda value, name: ast.Attribute(value, name, ast.Load()), names, ast.Name("self", ast.Load())
    )


def _at_line[Node: ast.AST](node: Node, line: int) -> Node:
    """AST 노드에 모델 소스의 줄 번호를 적습니다. 열은 IR 에 없습니다."""
    node.lineno = node.end_lineno = line
    node.col_offset = node.end_col_offset = -1
    return node
