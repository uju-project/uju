"""정의의 본문을 IR 로 바꿉니다. 이 모듈이 모델 문법의 명세입니다.

모델 문법은 파이썬의 부분집합이고, 이 파서가 받는 코드가 그 전부입니다. 받지 않는 코드는 위치와 고치는 방법을 적은
:class:`uju.ir.nodes.Rejection` 으로 모읍니다. 본문은 실행하지 않습니다.

정의
----

- `@property def X(self) -> 타입` 과 `def X(self, t: int) -> 타입` 입니다. 데코레이터는 `@property`, `@case(…)`,
  `@case.default` 만 있습니다. 다른 데코레이터는 모델 클래스를 만들 때 `uju.meta` 가 거절합니다.
- 반환 타입은 `int`, `float`, `bool`, `str`, `Annotated[Array[T], Shape(…)]`, Record 의 자식 클래스입니다.
- 상수만 적은 문장은 건너뜁니다. docstring 이 그렇습니다.

문장
----

| 코드 | IR |
| :--- | :--- |
| `x = 식`, `a[i, j] = 식`, `rec.X = 식`, `rec.X[i] = 식` | :class:`~uju.ir.nodes.Assign` |
| `x: float = 식` (타입은 읽지 않습니다) | :class:`~uju.ir.nodes.Assign` |
| `x += 식` 처럼 연산자와 `=` 을 붙인 대입 | :class:`~uju.ir.nodes.AugAssign` |
| `if`, `elif`, `else` | :class:`~uju.ir.nodes.If` |
| `for i in range(…)` (`else` 는 받지 않습니다) | :class:`~uju.ir.nodes.ForRange` |
| `while 식:` (`else` 는 받지 않습니다) | :class:`~uju.ir.nodes.While` |
| `break` | :class:`~uju.ir.nodes.Break` |
| `continue` (안쪽 `if` 에만 있으면 받지 않습니다) | 뒤의 문장을 `else` 로 옮긴 :class:`~uju.ir.nodes.If` |
| `return 식`, `return` | :class:`~uju.ir.nodes.Return` |
| `put(…)`, `lane_put(…)`, `carry_into(…)`, `self.grid_ref(…)` | :class:`~uju.ir.nodes.Effect` |
| `try: … except (ValueError, KeyError, IndexError, FileNotFoundError): …` | :class:`~uju.ir.nodes.Try` |
| `raise RuntimeError(메시지)`, `raise NotImplementedError(메시지)` | :class:`~uju.ir.nodes.Fail` |
| `with np.errstate(…):` | :class:`~uju.ir.nodes.Guarded` |
| `pass` | 없음 |

식
--

| 코드 | IR |
| :--- | :--- |
| 수, 문자, bool, `None` | :class:`~uju.ir.nodes.Const` |
| 지역 이름, 시간 메서드의 `t` | :class:`~uju.ir.nodes.Local` |
| 모듈 전역의 상수와 Record 클래스 (`sizes.X`, `enums.Product.X`, `records.X`) | :class:`~uju.ir.nodes.Global` |
| `+ - * / // % **`, 단항 `-`, `+`, `not`, `and`, `or`, 비교, 조건식 | 연산 노드 |
| `a < b < c` (`a < b and b < c` 와 같음) | :class:`~uju.ir.nodes.Logic` |
| 행렬곱 `@`, 조건 배열과 정수의 `&`, `^`, `\\|`, 조건 배열의 `~` | 연산 노드 |
| `a[i]`, `a[i, j]`, `a[i:]`, `a[...]` | :class:`~uju.ir.nodes.Index` |
| `rec.X`, `a.shape`, `a.size`, `a.ndim`, `a.T` | :class:`~uju.ir.nodes.Field` |
| `self.X`, `self.X(시점)` | :class:`~uju.ir.nodes.ModelRead` |
| `self.table_lookup(…)` 같은 입력 메서드 | :class:`~uju.ir.nodes.InputRead` |
| `self.scenario_id` 처럼 실행이 정하는 값 | :class:`~uju.ir.nodes.RunScalar` |
| uju 의 함수와 정해진 내장, `math`, `calendar`, `numpy` 함수 | :class:`~uju.ir.nodes.Call` |
| `a.sum(axis=0)` 처럼 정해진 배열의 메서드 (`np.sum(a, axis=0)` 과 같음) | :class:`~uju.ir.nodes.Call` |
| 모델 패키지에 `def` 로 쓴 함수 | :class:`~uju.ir.nodes.FunctionCall` |
| `sum(식 for i in range(…) if 조건)`, 같은 꼴의 `min`, `max`, `any`, `all` | :class:`~uju.ir.nodes.Gather` |
| `np.array([식 for i in range(…)])` 처럼 `numpy` 함수의 인자에 적은 것 | :class:`~uju.ir.nodes.Gather` |
| `return_value()`, `return_value(records.X)` | :class:`~uju.ir.nodes.ReturnSlot` |
| f-string (`raise` 의 메시지와 입력 읽기의 인자에만) | :class:`~uju.ir.nodes.Text` |
| 튜플 (`np.zeros((a, b))` 처럼 호출의 인자에만) | :class:`~uju.ir.nodes.Pack` |
| 리스트 (`np.array([a, b])` 처럼 `numpy` 함수의 인자에만) | :class:`~uju.ir.nodes.Pack` |

부를 수 있는 이름은 :mod:`uju.ir.vocabulary` 에 있습니다.
"""

from __future__ import annotations

import ast
import builtins
import functools
import inspect
import types
from collections.abc import Collection, Iterable, Mapping
from pathlib import Path
from typing import Any

import numpy as np

from ..definitions import DefinitionKind, return_type_of
from ..lanes import LaneWidth
from ..nameorigin import framework_object, function_namespace
from ..schema import Record
from ..sourcetree import parse_source
from . import nodes as ir
from .vocabulary import (
    ARRAY_METHODS,
    CATCHABLE_ERRORS,
    CONTEXT_FUNCTIONS,
    FUNCTIONS,
    GATHERING_FUNCTIONS,
    INPUT_METHODS,
    LIBRARY_FOR,
    LIBRARY_MODULES,
    RAISABLE_ERRORS,
    RUN_SCALARS,
)

_BINARY_OPS: dict[type, str] = {
    ast.Add: "+",
    ast.Sub: "-",
    ast.Mult: "*",
    ast.Div: "/",
    ast.FloorDiv: "//",
    ast.Mod: "%",
    ast.Pow: "**",
    ast.MatMult: "@",
    ast.BitAnd: "&",
    ast.BitOr: "|",
    ast.BitXor: "^",
}
_OPERATORS_HINT = f"the operators are {' '.join(_BINARY_OPS.values())}"
_UNARY_OPS: dict[type, str] = {ast.USub: "-", ast.UAdd: "+", ast.Invert: "~", ast.Not: "not"}
_COMPARE_OPS: dict[type, str] = {
    ast.Eq: "==",
    ast.NotEq: "!=",
    ast.Lt: "<",
    ast.LtE: "<=",
    ast.Gt: ">",
    ast.GtE: ">=",
}
_LOGIC_OPS: dict[type, str] = {ast.And: "and", ast.Or: "or"}

#: 거절에 적을 문법의 이름입니다. 여기에 없으면 AST 클래스의 이름을 적습니다.
_FORM_NAMES: dict[type, str] = {
    ast.Lambda: "lambda",
    ast.ListComp: "list comprehension",
    ast.SetComp: "set comprehension",
    ast.DictComp: "dict comprehension",
    ast.GeneratorExp: "generator expression",
    ast.List: "list expression",
    ast.Dict: "dict expression",
    ast.Set: "set expression",
    ast.Tuple: "tuple expression",
    ast.Starred: "starred argument",
    ast.NamedExpr: "assignment expression (:=)",
    ast.JoinedStr: "f-string",
    ast.FunctionDef: "def inside a definition",
    ast.ClassDef: "class inside a definition",
    ast.Import: "import inside a definition",
    ast.ImportFrom: "import inside a definition",
    ast.Global: "global",
    ast.Nonlocal: "nonlocal",
    ast.Delete: "del",
    ast.Assert: "assert",
    ast.Continue: "continue",
    ast.AnnAssign: "annotated assignment",
    ast.Yield: "yield",
    ast.Await: "await",
}

#: 배열을 만드는 함수의 `dtype` 에 적는 자료형입니다.
_DTYPES = frozenset({float, int, bool, np.float64, np.int64, np.bool_})

#: 이름이 가리키는 값이 없다는 표시입니다. 값이 `None` 인 이름과 구분합니다.
_MISSING: Any = object()


def _form_name(node: ast.AST) -> str:
    return _FORM_NAMES.get(type(node), type(node).__name__)


# =============================================================================
# 정의의 소스
# =============================================================================

#: 파싱한 채로 저장하는 파일의 수입니다. ujuboard 는 모델을 고칠 때마다 새 경로의 사본을 파싱하므로, 상한이 없으면
#: 메모리가 계속 늘어납니다.
_MODULE_CACHE_SIZE = 64

#: 함수 정의는 이 노드의 본문에만 있습니다.
_STATEMENT_NODES = (ast.stmt, ast.excepthandler, ast.match_case)


@functools.lru_cache(maxsize=_MODULE_CACHE_SIZE)
def _module_functions(path: str, mtime: float) -> dict[int, ast.FunctionDef]:
    """소스 파일의 함수 정의입니다. 첫 데코레이터의 줄 번호로 찾습니다.

    문장만 따라 내려가고 식은 훑지 않습니다. 모듈의 노드는 대부분 식이라, 모두 훑으면 IR 을 만드는 시간이 크게
    늘어납니다.
    """
    found: dict[int, ast.FunctionDef] = {}

    def collect(statements: Iterable[ast.AST]) -> None:
        for node in statements:
            if isinstance(node, ast.FunctionDef):
                found[min([node.lineno, *(decorator.lineno for decorator in node.decorator_list)])] = node
            collect(child for child in ast.iter_child_nodes(node) if isinstance(child, _STATEMENT_NODES))

    collect(ast.parse(Path(path).read_text(encoding="utf-8")).body)
    return found


def _source_of(func: Any) -> tuple[ast.FunctionDef, str, int]:
    """정의의 AST, 소스 파일의 경로, 데코레이터를 포함해 정의가 시작하는 줄을 반환합니다."""
    path = inspect.getsourcefile(func) or ""
    code = func.__code__
    if path and Path(path).is_file():
        function = _module_functions(path, Path(path).stat().st_mtime).get(code.co_firstlineno)
        if function is not None and function.name == func.__name__:
            return function, path, code.co_firstlineno
    # 대화형으로 만든 모델처럼 파일에서 찾지 못하면 이 함수의 소스만 파싱합니다. 줄 번호는 원래 소스의 것으로 옮깁니다.
    lines, start_line = inspect.getsourcelines(func)
    function = parse_source("".join(lines)).body[0]
    if not isinstance(function, ast.FunctionDef):
        raise TypeError(f"the source of {func!r} is not a def")
    ast.increment_lineno(function, start_line - 1)
    return function, path, start_line


# =============================================================================
# 지역 이름과 시점의 식
# =============================================================================


def _bindings(body: list[ast.stmt]) -> tuple[set[str], dict[str, list[ast.expr]]]:
    """본문에서 대입하는 이름과, 이름마다 그 값을 정하는 식들을 반환합니다.

    식은 대입하는 값, 더하는 값, `for` 의 범위입니다. 시점의 식이 t 에 따라 달라지는지 볼 때 씁니다. `sum(… for s in …)`
    의 `s` 처럼 그 식 안에서만 쓰는 이름은 대입하는 이름에 없습니다.
    """
    names: set[str] = set()
    sources: dict[str, list[ast.expr]] = {}

    def add(target: ast.expr, value: ast.expr) -> None:
        if isinstance(target, ast.Name):
            sources.setdefault(target.id, []).append(value)

    nodes = [node for statement in body for node in ast.walk(statement)]
    inner = {id(node.target) for node in nodes if isinstance(node, ast.comprehension)}
    for node in nodes:
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and id(node) not in inner:
            names.add(node.id)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                add(target, node.value)
        elif isinstance(node, ast.AugAssign | ast.AnnAssign) and node.value is not None:
            add(node.target, node.value)
        elif isinstance(node, ast.For | ast.comprehension):
            add(node.target, node.iter)
    return names, sources


def _depends_on_t(expr: ast.AST, sources: Mapping[str, list[ast.expr]], seen: frozenset[str] = frozenset()) -> bool:
    """식에 `t` 나 t 로 정해지는 지역 이름이 있는지 봅니다."""
    for node in ast.walk(expr):
        if not isinstance(node, ast.Name):
            continue
        if node.id == "t":
            return True
        if node.id in sources and node.id not in seen:
            inner = seen | {node.id}
            if any(_depends_on_t(source, sources, inner) for source in sources[node.id]):
                return True
    return False


def _is_t(node: ast.expr) -> bool:
    return isinstance(node, ast.Name) and node.id == "t"


def _shift_offset(expr: ast.expr) -> int | None:
    """`t`, `t ± 정수`, `int(t ± 정수)` 의 정수입니다. 다른 식이면 `None` 입니다."""
    match expr:
        case ast.Call(func=ast.Name(id="int"), args=[inner], keywords=[]):
            expr = inner
    if _is_t(expr):
        return 0
    match expr:
        case ast.BinOp(left=ast.Name(id="t"), op=ast.Add() | ast.Sub(), right=ast.Constant(value=int() as shift)):
            # `True` 도 `int()` 에 맞습니다.
            if type(shift) is int:
                return shift if isinstance(expr.op, ast.Add) else -shift
    return None


# =============================================================================
# 본문
# =============================================================================


class _RejectError(Exception):
    """받지 않는 코드를 만났습니다. 파서 안에서만 쓰고, 그 문장을 버린 뒤 다음 문장으로 넘어갑니다."""

    def __init__(self, node: ast.AST, form: str, hint: str) -> None:
        super().__init__(form)
        self.node = node
        self.form = form
        self.hint = hint


class _BodyParser(ast.NodeVisitor):
    """정의 하나의 본문을 IR 로 바꿉니다. 받지 않는 코드는 :attr:`rejections` 에 모으고 계속합니다.

    `visit_<AST 이름>` 메서드가 그 문장이나 식을 IR 노드로 바꿉니다. 메서드가 없는 AST 는 받지 않습니다.
    """

    def __init__(
        self,
        *,
        is_time_method: bool,
        namespace: Mapping[str, Any],
        definition_names: Collection[str],
        locals_: set[str],
        sources: dict[str, list[ast.expr]],
        functions: Functions,
        parameters: Collection[str] | None = None,
    ) -> None:
        self.is_time_method = is_time_method
        #: 전역 이름을 찾는 곳입니다.
        self.namespace = namespace
        self.definition_names = definition_names
        #: 본문에서 대입하는 이름과 시간 메서드의 `t` 입니다.
        self.locals = locals_
        self.sources = sources
        self.functions = functions
        #: 지금 읽는 식을 감싼 `sum(… for s in …)` 의 `s` 입니다.
        self.gathered: list[str] = []
        #: 함수의 매개변수입니다. 정의이면 `None` 입니다.
        self.parameters = parameters
        self.rejections: list[_RejectError] = []
        #: 본문이 부르는 함수의 받지 않는 코드입니다.
        self.called_rejections: list[ir.Rejection] = []

    # ---- 문장 ------------------------------------------------------------------------------------

    def block(self, statements: list[ast.stmt]) -> tuple[ir.Node, ...]:
        out: list[ir.Node] = []
        for statement in statements:
            try:
                node = self.visit(statement)
            except _RejectError as error:
                self.rejections.append(error)
                continue
            if node is not None:
                out.append(node)
        return tuple(out)

    def generic_visit(self, node: ast.AST) -> ir.Node:
        kind = "statement" if isinstance(node, ast.stmt) else "expression"
        raise _RejectError(node, _form_name(node), f"this {kind} cannot be in the body of a model definition")

    def visit_Expr(self, node: ast.Expr) -> ir.Node | None:
        if isinstance(node.value, ast.Constant):
            return None
        call = self.visit(node.value)
        if _writes(call):
            return ir.Effect(node.lineno, call)
        raise _RejectError(
            node,
            "expression statement that discards its value",
            "assign the value to a local name or delete the statement",
        )

    def visit_Pass(self, node: ast.Pass) -> None:
        return None

    def visit_Assign(self, node: ast.Assign) -> ir.Node:
        if len(node.targets) != 1:
            raise _RejectError(node, "chained assignment", "write the assignments one by one")
        return ir.Assign(node.lineno, self.target(node.targets[0]), self.visit(node.value))

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ir.Node:
        if node.value is None or not isinstance(node.target, ast.Name):
            raise _RejectError(
                node, "annotation without a value", "write it as name: float = value, or as name = value"
            )
        return ir.Assign(node.lineno, self.target(node.target), self.visit(node.value))

    def visit_AugAssign(self, node: ast.AugAssign) -> ir.Node:
        op = _BINARY_OPS.get(type(node.op))
        if op is None:
            raise _RejectError(node, f"augmented assignment {type(node.op).__name__}", _OPERATORS_HINT)
        return ir.AugAssign(node.lineno, self.target(node.target), op, self.visit(node.value))

    def visit_If(self, node: ast.If) -> ir.Node:
        return ir.If(node.lineno, self.visit(node.test), self.block(node.body), self.block(node.orelse))

    def visit_For(self, node: ast.For) -> ir.Node:
        if node.orelse:
            raise _RejectError(node, "for-else", "write it without an else clause")
        if not isinstance(node.target, ast.Name):
            raise _RejectError(node.target, "several variables in for", "write it as for i in range(…)")
        variable = self.target(node.target).name
        start, stop, step = self.range_bounds(node.iter)
        return ir.ForRange(node.lineno, variable, start, stop, step, self.block(_without_continue(node.body)))

    def range_bounds(self, node: ast.expr) -> tuple[ir.Node, ir.Node, ir.Node]:
        """`range(…)` 의 시작, 끝, 간격입니다."""
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "range"
            and self.static_value(node.func) is range
            and 1 <= len(node.args) <= 3
            and not node.keywords
            and not any(isinstance(arg, ast.Starred) for arg in node.args)
        ):
            raise _RejectError(
                node, "iteration over something other than range", "write it as for i in range(start, stop, step)"
            )
        args = [self.visit(arg) for arg in node.args]
        zero, one = ir.Const(node.lineno, 0), ir.Const(node.lineno, 1)
        match args:
            case [stop]:
                return zero, stop, one
            case [start, stop]:
                return start, stop, one
            case _:
                start, stop, step = args
                return start, stop, step

    def visit_While(self, node: ast.While) -> ir.Node:
        if node.orelse:
            raise _RejectError(node, "while-else", "write it without an else clause")
        return ir.While(node.lineno, self.visit(node.test), self.block(_without_continue(node.body)))

    def visit_Break(self, node: ast.Break) -> ir.Node:
        return ir.Break(node.lineno)

    def visit_Return(self, node: ast.Return) -> ir.Node:
        if node.value is None and self.parameters is not None:
            raise _RejectError(node, "return without a value in a function", "return a number or an array")
        return ir.Return(node.lineno, None if node.value is None else self.visit(node.value))

    def visit_Try(self, node: ast.Try) -> ir.Node:
        if self.parameters is not None:
            raise _RejectError(node, "try in a function", "write the try in the definition that calls the function")
        if node.orelse or node.finalbody or len(node.handlers) != 1:
            raise _RejectError(node, "else, finally or several except clauses in try", "write one try with one except")
        handler = node.handlers[0]
        if handler.name is not None:
            raise _RejectError(handler, "except … as", "the exception object is not used")
        if handler.type is None:
            raise _RejectError(
                handler, "bare except", "write except (ValueError, KeyError, IndexError, FileNotFoundError)"
            )
        elements = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
        catches = tuple(self.caught_error(element) for element in elements)
        return ir.Try(node.lineno, self.block(node.body), catches, self.block(handler.body))

    def caught_error(self, node: ast.expr) -> type:
        error = self.static_value(node)
        if error is _MISSING or error not in CATCHABLE_ERRORS:
            raise _RejectError(
                node,
                f"exception that cannot be caught {ast.unparse(node)}",
                "only the four lookup failures (ValueError, KeyError, IndexError, FileNotFoundError) are caught",
            )
        return error

    def visit_Raise(self, node: ast.Raise) -> ir.Node:
        exc = node.exc
        error = self.static_value(exc.func) if isinstance(exc, ast.Call) else _MISSING
        if (
            node.cause is not None
            or error is _MISSING
            or error not in RAISABLE_ERRORS
            or exc.keywords
            or len(exc.args) > 1
        ):
            raise _RejectError(node, "form of raise", "write raise RuntimeError(message)")
        message = self.argument(exc.args[0], text=True) if exc.args else None
        return ir.Fail(node.lineno, error, message)

    def visit_With(self, node: ast.With) -> ir.Node:
        match node.items:
            case [ast.withitem(context_expr=ast.Call(args=[]) as context, optional_vars=None)]:
                name = self.module_function(context.func)
                if name in CONTEXT_FUNCTIONS:
                    call = ir.Call(context.lineno, name, (), self.keywords(context), self.static_value(context.func))
                    return ir.Guarded(node.lineno, call, self.block(node.body))
        raise _RejectError(node, "form of with", "only with np.errstate(…): is used")

    # ---- 대입의 대상 -----------------------------------------------------------------------------

    def target(self, node: ast.expr) -> ir.Node:
        """대입의 대상입니다. 지역 이름, 지역 배열의 원소, 지역 Record 의 필드를 받습니다."""
        line = node.lineno
        match node:
            case ast.Name(id="self"):
                raise _RejectError(node, "assignment to self", "a model definition does not change self")
            case ast.Name():
                return ir.Local(line, node.id)
            case ast.Subscript():
                base = self.target_base(node.value)
                return ir.Index(line, base, self.index_items(node.slice), isinstance(node.slice, ast.Tuple))
            case ast.Attribute(value=ast.Name(id="self")):
                raise _RejectError(
                    node,
                    "assignment to self.X",
                    "a model definition does not write to another definition; return the value with return",
                )
            case ast.Attribute():
                return ir.Field(line, self.target_base(node.value), node.attr)
        raise _RejectError(
            node, f"assignment target {_form_name(node)}", "assign only to local names, array indices and Record fields"
        )

    def target_base(self, node: ast.expr) -> ir.Node:
        """원소나 필드에 적을 때 그 배열이나 Record 입니다. 지역 이름이거나 지역 Record 의 필드입니다."""
        match node:
            case ast.Name() if node.id in (self.parameters or ()) and node.id not in self.sources:
                raise _RejectError(
                    node,
                    f"write to the argument {node.id} of a function",
                    f"copy the array first: name = np.copy({node.id})",
                )
            case ast.Name() if node.id in self.locals:
                return ir.Local(node.lineno, node.id)
            case ast.Attribute() if not _is_self(node.value):
                return ir.Field(node.lineno, self.target_base(node.value), node.attr)
        raise _RejectError(
            node,
            "write to something that is not a local value",
            "write only to a local value received from return_value() or np.zeros(…)",
        )

    # ---- 식 --------------------------------------------------------------------------------------

    def visit_Constant(self, node: ast.Constant) -> ir.Node:
        if isinstance(node.value, (int, float, str)) or node.value is None:
            return ir.Const(node.lineno, node.value)
        raise _RejectError(
            node, f"constant {type(node.value).__name__}", "only number, string, bool and None constants are used"
        )

    def visit_BinOp(self, node: ast.BinOp) -> ir.Node:
        # 항이 수백 개인 합은 왼쪽으로 그만큼 깊습니다. 재귀 한도를 넘지 않게 왼쪽은 반복문으로 내려갑니다.
        operations: list[ast.BinOp] = []
        left: ast.expr = node
        while isinstance(left, ast.BinOp):
            if type(left.op) not in _BINARY_OPS:
                raise _RejectError(left, f"operation {type(left.op).__name__}", _OPERATORS_HINT)
            operations.append(left)
            left = left.left
        result = self.visit(left)
        for operation in reversed(operations):
            right = self.visit(operation.right)
            result = ir.Binary(operation.lineno, _BINARY_OPS[type(operation.op)], result, right)
        return result

    def visit_UnaryOp(self, node: ast.UnaryOp) -> ir.Node:
        op = _UNARY_OPS.get(type(node.op))
        if op is None:
            raise _RejectError(node, f"unary operation {type(node.op).__name__}", "unary operators are only - + ~ not")
        return ir.Unary(node.lineno, op, self.visit(node.operand))

    def visit_BoolOp(self, node: ast.BoolOp) -> ir.Node:
        return ir.Logic(node.lineno, _LOGIC_OPS[type(node.op)], tuple(self.visit(value) for value in node.values))

    def visit_Compare(self, node: ast.Compare) -> ir.Node:
        """비교입니다. `a < b < c` 는 `a < b and b < c` 입니다."""
        sides = [node.left, *node.comparators]
        compared: list[ir.Node] = []
        for operation, left, right in zip(node.ops, sides, sides[1:], strict=False):
            op = _COMPARE_OPS.get(type(operation))
            if op is None:
                raise _RejectError(
                    node, f"comparison {type(operation).__name__}", "comparisons use only == != < <= > >="
                )
            compared.append(ir.Compare(node.lineno, op, self.visit(left), self.visit(right)))
        return compared[0] if len(compared) == 1 else ir.Logic(node.lineno, "and", tuple(compared))

    def visit_IfExp(self, node: ast.IfExp) -> ir.Node:
        return ir.Choose(node.lineno, self.visit(node.test), self.visit(node.body), self.visit(node.orelse))

    def visit_Subscript(self, node: ast.Subscript) -> ir.Node:
        items = self.index_items(node.slice)
        return ir.Index(node.lineno, self.visit(node.value), items, isinstance(node.slice, ast.Tuple))

    def index_items(self, node: ast.expr) -> tuple[ir.Node, ...]:
        return tuple(self.index_item(item) for item in (node.elts if isinstance(node, ast.Tuple) else [node]))

    def index_item(self, node: ast.expr) -> ir.Node:
        match node:
            case ast.Slice():
                lower, upper, step = (
                    None if part is None else self.visit(part) for part in (node.lower, node.upper, node.step)
                )
                return ir.Slice(node.lineno, lower, upper, step)
            case ast.Constant() if node.value is Ellipsis:
                return ir.Whole(node.lineno)
            case ast.List() | ast.Tuple():
                raise _RejectError(node, "list index", "read an element as a[i] and a range as a[i:j]")
        return self.visit(node)

    def visit_JoinedStr(self, node: ast.JoinedStr) -> ir.Node:
        raise _RejectError(
            node,
            "f-string",
            "an f-string is used only in a raise message and in the arguments of input reads; join strings with "
            "num_to_text and +",
        )

    # ---- 이름 ------------------------------------------------------------------------------------

    def visit_Name(self, node: ast.Name) -> ir.Node:
        if node.id == "self":
            raise _RejectError(node, "passing self", "self is used only as self.X")
        if self.is_local(node.id):
            return ir.Local(node.lineno, node.id)
        value = self.static_value(node)
        if value is _MISSING:
            raise _RejectError(node, f"unknown name {node.id}", "assign a local name before reading it")
        return self.global_value(node, value)

    def visit_Attribute(self, node: ast.Attribute) -> ir.Node:
        if _is_self(node.value):
            return self.self_attribute(node)
        value = self.static_value(node)
        if value is not _MISSING:
            return self.global_value(node, value)
        return ir.Field(node.lineno, self.visit(node.value), node.attr)

    def self_attribute(self, node: ast.Attribute) -> ir.Node:
        name = node.attr
        self.require_definition(node, f"self.{name}")
        if name in self.definition_names:
            return ir.ModelRead(node.lineno, name, None, ir.IndexForm.NONE)
        if name in RUN_SCALARS:
            return ir.RunScalar(node.lineno, name)
        if name in INPUT_METHODS:
            raise _RejectError(node, f"reading self.{name} without calling it", f"call it as self.{name}(…)")
        raise _RejectError(node, f"self.{name}", "this name is not a model definition, a run scalar or an input method")

    def is_local(self, name: str) -> bool:
        return name in self.locals or name in self.gathered

    def static_value(self, node: ast.expr) -> Any:
        """이름이나 `a.b.c` 가 가리키는 모듈 전역의 값입니다.

        지역 이름이나 `self` 로 시작하면 :data:`_MISSING` 입니다.
        """
        if isinstance(node, ast.Name):
            if self.is_local(node.id) or node.id == "self":
                return _MISSING
            if node.id in self.namespace:
                return self.namespace[node.id]
            return getattr(builtins, node.id, _MISSING)
        if isinstance(node, ast.Attribute):
            base = self.static_value(node.value)
            return _MISSING if base is _MISSING else getattr(base, node.attr, _MISSING)
        return _MISSING

    def require_definition(self, node: ast.expr, what: str) -> None:
        """정의의 본문에만 쓰는 코드입니다. 함수는 인자만 읽습니다."""
        if self.parameters is not None:
            raise _RejectError(node, f"{what} in a function", "a function reads its arguments only; pass it as one")

    def global_value(self, node: ast.expr, value: Any) -> ir.Node:
        """모듈 전역의 값입니다. 상수, 상수의 튜플, Record 클래스를 받습니다."""
        name = ast.unparse(node)
        if isinstance(value, LaneWidth):
            self.require_definition(node, f"the number of scenarios {name}")
        if value is None or _is_constant(value) or (isinstance(value, type) and issubclass(value, Record)):
            return ir.Global(node.lineno, name, value)
        if isinstance(value, types.ModuleType):
            raise _RejectError(node, f"module {name}", "a module is used only to read an attribute, as in sizes.X")
        if callable(value):
            raise _RejectError(node, f"function value {name}", "a function name is used only to call it")
        if isinstance(value, (dict, list, set)):
            hint = "move it to a tuple or a table"
        else:
            hint = "put constants in sizes.py as number or string constants"
        raise _RejectError(node, f"module global {type(value).__name__} {name}", hint)

    # ---- 호출 ------------------------------------------------------------------------------------

    def visit_Call(self, node: ast.Call) -> ir.Node:
        if any(isinstance(arg, ast.Starred) for arg in node.args) or any(kw.arg is None for kw in node.keywords):
            raise _RejectError(node, "starred argument", "write the arguments one by one")
        if isinstance(node.func, ast.Name):
            return self.name_call(node, node.func.id)
        if isinstance(node.func, ast.Attribute) and _is_self(node.func.value):
            return self.self_call(node, node.func.attr)
        name = self.module_function(node.func)
        if name is None:
            if isinstance(node.func, ast.Attribute) and self.static_value(node.func.value) is _MISSING:
                return self.array_method(node, node.func)
            raise _RejectError(
                node,
                f"call form {_form_name(node.func)}",
                "only uju helpers, the listed functions and self.X(…) are called",
            )
        if (called := self.written_function(node, self.static_value(node.func))) is not None:
            return called
        # uju 와 내장 함수는 `at(…)` 처럼 이름으로만 부릅니다.
        if name not in FUNCTIONS or name.startswith(("uju.", "builtins.")):
            raise self.not_allowed(node, ast.unparse(node.func))
        return self.function_call(node, name)

    def array_method(self, node: ast.Call, method: ast.Attribute) -> ir.Node:
        """`a.sum(axis=0)` 처럼 배열의 메서드를 부르는 식입니다. `np.sum(a, axis=0)` 과 같은 IR 입니다."""
        name = f"numpy.{method.attr}"
        if method.attr not in ARRAY_METHODS:
            raise _RejectError(
                node, f"method {method.attr}", f"the methods of an array are {', '.join(sorted(ARRAY_METHODS))}"
            )
        self.require_keywords(node, name, FUNCTIONS[name].keywords)
        args = (self.visit(method.value), *(self.argument(arg, listed=True) for arg in node.args))
        return ir.Call(node.lineno, name, args, self.keywords(node), getattr(np, method.attr))

    def module_function(self, node: ast.expr) -> str | None:
        """`np.zeros` 처럼 모듈에서 읽는 함수의 이름입니다(`numpy.zeros`). 모듈에서 읽지 않으면 `None` 입니다."""
        if isinstance(node, ast.Attribute):
            module = self.static_value(node.value)
            if isinstance(module, types.ModuleType):
                return f"{module.__name__}.{node.attr}"
        return None

    def name_call(self, node: ast.Call, name: str) -> ir.Node:
        """`at(…)`, `int(…)` 처럼 이름으로 부르는 함수입니다."""
        if self.is_local(name):
            raise _RejectError(node, f"call of local name {name}", "a local value is not called")
        function = self.static_value(node.func)
        if name in GATHERING_FUNCTIONS and function is getattr(builtins, name):
            if node.args and isinstance(node.args[0], ast.GeneratorExp):
                return self.gathering_call(node, name)
            if f"builtins.{name}" not in FUNCTIONS:
                hint = f"write {name}(value for i in range(…)), or np.{name}(…) for an array"
                raise _RejectError(node, f"form of {name}", hint)
        if function is _MISSING:
            raise _RejectError(
                node,
                f"unknown function {name}",
                "only uju functions, the listed built-in functions and functions of the model are called",
            )
        # 모델이 같은 이름으로 만든 함수일 수 있으므로 uju 와 파이썬의 객체인지 봅니다.
        if function is framework_object(name):
            if name == "return_value":
                return self.return_slot(node)
            if f"uju.{name}" in FUNCTIONS:
                return self.function_call(node, f"uju.{name}")
        if function is getattr(builtins, name, None):
            if f"builtins.{name}" in FUNCTIONS:
                return self.function_call(node, f"builtins.{name}")
            if name == "range":
                raise _RejectError(node, "range outside for", "range is used only in the header of for")
        if (called := self.written_function(node, function)) is not None:
            return called
        raise self.not_allowed(node, name)

    # ---- 범위를 돌며 모은 값 -------------------------------------------------------------------

    def gathering_call(self, node: ast.Call, name: str) -> ir.Node:
        """`sum(… for s in range(…))` 입니다."""
        default = None
        match name, node.args[1:], node.keywords:
            case _, [], []:
                pass
            case "min" | "max", [], [ast.keyword(arg="default", value=value)]:
                default = self.visit(value)
            case _:
                hint = "min and max also take default=" if name in ("min", "max") else "write only the generator"
                raise _RejectError(node, f"arguments of {name}", hint)
        return self.gathered_values(f"builtins.{name}", node.args[0], node.args[0].elt, default)

    def gathered_values(
        self, function: str, node: ast.GeneratorExp | ast.ListComp, value: ast.expr, default: ir.Node | None = None
    ) -> ir.Node:
        """`값 for s in range(…) if 조건` 입니다. 값은 `s` 를 읽을 수 있습니다."""
        if len(node.generators) != 1:
            raise _RejectError(node, "several for clauses", "write one for clause; put the inner one in its own sum(…)")
        (loop,) = node.generators
        if not isinstance(loop.target, ast.Name):
            raise _RejectError(loop.target, "several variables in for", "write it as for i in range(…)")
        name = loop.target.id
        if self.is_local(name) or name == "self":
            raise _RejectError(node, f"variable {name} that is also a local name", "use another name in the for clause")
        start, stop, step = self.range_bounds(loop.iter)
        self.gathered.append(name)
        try:
            tests = tuple(map(self.visit, loop.ifs))
            gathered = self.visit(value)
        finally:
            self.gathered.pop()
        test = tests[0] if len(tests) == 1 else ir.Logic(node.lineno, "and", tests) if tests else None
        return ir.Gather(node.lineno, function, name, start, stop, step, test, gathered, default)

    def not_allowed(self, node: ast.Call, name: str) -> _RejectError:
        module = (self.module_function(node.func) or "").rpartition(".")[0]
        if module in LIBRARY_FOR:
            library = LIBRARY_FOR[module]
            hint = f"use the functions of {library}: from uju import {library.partition('.')[2]}"
        else:
            hint = "call uju functions, the listed math and numpy functions and functions written with def in the model"
        return _RejectError(node, f"function that is not allowed {name}", hint)

    def written_function(self, node: ast.Call, target: Any) -> ir.Node | None:
        """모델 패키지나 uju 의 라이브러리에 `def` 로 쓴 함수를 부르는 식입니다. 그런 함수가 아니면 `None` 입니다.

        다른 패키지의 함수는 모델의 소스 지문에 없어서 받지 않습니다.
        """
        if not isinstance(target, types.FunctionType):
            return None
        name = f"{target.__module__}.{target.__name__}"
        if target.__module__ in LIBRARY_MODULES and name in FUNCTIONS:
            return ir.Call(node.lineno, name, self.bound_arguments(node, target), (), target)
        package = self.namespace.get("__name__", "").partition(".")[0]
        if target.__module__ not in LIBRARY_MODULES and target.__module__.partition(".")[0] != package:
            return None
        try:
            function = self.functions.parsed(target)
        except FunctionError as error:
            raise _RejectError(node, f"function {target.__name__}", str(error)) from None
        self.called_rejections += function.rejections
        return ir.FunctionCall(node.lineno, function, self.bound_arguments(node, target))

    def bound_arguments(self, node: ast.Call, target: types.FunctionType) -> tuple[ir.Node, ...]:
        """매개변수의 순서로 놓은 인자입니다. 적지 않은 인자는 기본값입니다."""
        signature = inspect.signature(target)
        try:
            written = signature.bind(*node.args, **{kw.arg: kw.value for kw in node.keywords}).arguments
        except TypeError as error:
            raise _RejectError(node, f"arguments of {target.__name__}", str(error)) from None
        return tuple(
            self.visit(written[name])
            if name in written
            else ir.Global(node.lineno, f"{target.__name__}.{name}", parameter.default)
            for name, parameter in signature.parameters.items()
        )

    def function_call(self, node: ast.Call, name: str) -> ir.Node:
        """:data:`~uju.ir.vocabulary.FUNCTIONS` 의 함수를 부르는 식입니다."""
        self.require_keywords(node, name, FUNCTIONS[name].keywords)
        listed = name.startswith("numpy.")
        args = tuple(self.argument(arg, listed=listed) for arg in node.args)
        return ir.Call(node.lineno, name, args, self.keywords(node), self.static_value(node.func))

    @staticmethod
    def require_keywords(node: ast.Call, name: str, allowed: Collection[str]) -> None:
        for keyword in node.keywords:
            if keyword.arg not in allowed:
                hint = "write it as a positional argument"
                if allowed:
                    hint = f"the keywords it takes are {', '.join(sorted(allowed))}"
                raise _RejectError(node, f"keyword {keyword.arg} of {name}", hint)

    def keywords(self, node: ast.Call) -> tuple[tuple[str, ir.Node], ...]:
        return tuple((keyword.arg, self.keyword_value(keyword)) for keyword in node.keywords)

    def keyword_value(self, keyword: ast.keyword) -> ir.Node:
        """키워드 인자의 값입니다. `dtype` 은 자료형도 받습니다."""
        if keyword.arg == "dtype":
            dtype = self.static_value(keyword.value)
            if isinstance(dtype, type) and dtype in _DTYPES:
                return ir.Global(keyword.value.lineno, ast.unparse(keyword.value), dtype)
        return self.visit(keyword.value)

    def argument(self, node: ast.expr, *, text: bool = False, listed: bool = False) -> ir.Node:
        """호출의 인자입니다. 식 말고 튜플도 받습니다. `text` 이면 f-string 도, `listed` 이면 리스트도 받습니다."""
        if listed and isinstance(node, ast.ListComp):
            if any(loop.ifs for loop in node.generators):
                raise _RejectError(
                    node, "if in a list", "the length of an array is fixed; use np.where, or sum(… if …)"
                )
            return self.gathered_values("numpy.array", node, node.elt)
        if isinstance(node, ast.Tuple) or (listed and isinstance(node, ast.List)):
            return ir.Pack(node.lineno, tuple(self.argument(element, listed=listed) for element in node.elts))
        if text and isinstance(node, ast.JoinedStr):
            return ir.Text(node.lineno, tuple(self.text_part(part) for part in node.values))
        return self.visit(node)

    def text_part(self, node: ast.expr) -> str | tuple[ir.Node, int, str | None]:
        """f-string 의 문자나 `{…}` 하나입니다(:attr:`uju.ir.nodes.Text.parts`)."""
        if isinstance(node, ast.Constant):
            return node.value
        assert isinstance(node, ast.FormattedValue)
        spec = node.format_spec
        if spec is None:
            return self.visit(node.value), node.conversion, None
        if not all(isinstance(part, ast.Constant) for part in spec.values):
            raise _RejectError(node, "computed format in an f-string", "write the format as a constant")
        return self.visit(node.value), node.conversion, "".join(part.value for part in spec.values)

    def return_slot(self, node: ast.Call) -> ir.Node:
        self.require_definition(node, "return_value()")
        if node.keywords or len(node.args) > 1:
            raise _RejectError(node, "form of return_value", "call return_value() or return_value(records.X)")
        if not node.args:
            return ir.ReturnSlot(node.lineno, None)
        record = self.static_value(node.args[0])
        if not (isinstance(record, type) and issubclass(record, Record)):
            raise _RejectError(node, "form of return_value", "give return_value(records.X) a Record class")
        return ir.ReturnSlot(node.lineno, record)

    def self_call(self, node: ast.Call, name: str) -> ir.Node:
        self.require_definition(node, f"self.{name}(…)")
        if name in self.definition_names:
            return self.model_call(node, name)
        if name in INPUT_METHODS:
            self.require_keywords(node, f"self.{name}", INPUT_METHODS[name].keywords)
            args = tuple(self.argument(arg, text=True) for arg in node.args)
            return ir.InputRead(node.lineno, name, args, self.keywords(node))
        if f"uju.{name}" in FUNCTIONS:
            raise _RejectError(node, f"self.{name}(…)", f"call a uju function as {name}(…) (from uju import {name})")
        raise _RejectError(node, f"self.{name}(…)", "this name is not a model definition or an input method")

    def model_call(self, node: ast.Call, name: str) -> ir.Node:
        """`self.X(시점)` 입니다."""
        if node.keywords:
            raise _RejectError(node, "keyword time", f"pass it as a positional argument, as in self.{name}(t)")
        if len(node.args) > 1:
            raise _RejectError(node, "several time arguments", f"pass one time, as in self.{name}(time)")
        if not node.args:
            return ir.ModelRead(node.lineno, name, None, ir.IndexForm.NONE, called=True)
        (argument,) = node.args
        form, offset = self.index_form(argument)
        return ir.ModelRead(node.lineno, name, self.visit(argument), form, offset, called=True)

    def index_form(self, node: ast.expr) -> tuple[ir.IndexForm, int | None]:
        """시점의 식의 종류와 `t` 에 더한 정수입니다."""
        if not self.is_time_method or not _depends_on_t(node, self.sources):
            return ir.IndexForm.FIXED, None
        if _is_t(node):
            return ir.IndexForm.T, 0
        offset = _shift_offset(node)
        return (ir.IndexForm.T_EXPR if offset is None else ir.IndexForm.SHIFT), offset


def _without_continue(body: list[ast.stmt]) -> list[ast.stmt]:
    """루프의 본문에서 `continue` 를 없앱니다. `if 조건: …; continue` 뒤의 문장은 그 `if` 의 `else` 로 옮깁니다."""
    for position, statement in enumerate(body):
        rest = body[position + 1 :]
        match statement:
            case ast.Continue():
                return body[:position] or [ast.copy_location(ast.Pass(), statement)]
            case ast.If() if _continues(statement):
                arms = [
                    _without_continue(arm if _leaves(arm) else [*arm, *rest])
                    for arm in (statement.body, statement.orelse)
                ]
                if not any(map(_leaves, (statement.body, statement.orelse))) and rest:
                    raise _RejectError(statement, "continue inside a nested if", "end the outer if with continue")
                return [*body[:position], ast.copy_location(ast.If(statement.test, *arms), statement)]
            case ast.With() | ast.Try() if _continues(statement):
                raise _RejectError(statement, "continue inside with or try", "write it as if … else …")
    return body


def _continues(node: ast.stmt) -> bool:
    """문장 안에 지금 루프의 `continue` 가 있는지입니다. 안에 있는 다른 루프의 것은 세지 않습니다."""
    if isinstance(node, ast.For | ast.While):
        return False
    return isinstance(node, ast.Continue) or any(
        _continues(child) for child in ast.iter_child_nodes(node) if isinstance(child, _STATEMENT_NODES)
    )


def _leaves(body: list[ast.stmt]) -> bool:
    """블록이 언제나 뒤의 문장을 실행하지 않고 끝나는지입니다."""
    match body[-1] if body else None:
        case ast.Continue() | ast.Break() | ast.Return() | ast.Raise():
            return True
        case ast.If(body=first, orelse=second):
            return _leaves(first) and _leaves(second)
    return False


def _is_constant(value: Any) -> bool:
    """수나 문자, 또는 그런 값의 튜플인지입니다. 튜플 안에 튜플이 있어도 됩니다."""
    if isinstance(value, tuple):
        return all(map(_is_constant, value))
    return isinstance(value, bool | int | float | str)


def _is_self(node: ast.expr) -> bool:
    return isinstance(node, ast.Name) and node.id == "self"


def _writes(node: ir.Node) -> bool:
    """값을 쓰지 않는 문장으로 부를 수 있는 호출인지 봅니다. 인자에 값을 적는 함수만 그렇습니다."""
    if isinstance(node, ir.InputRead):
        return INPUT_METHODS[node.method].kind == "none"
    return isinstance(node, ir.Call) and FUNCTIONS[node.function].writes


def _always_returns(body: tuple[ir.Node, ...]) -> bool:
    """본문이 언제나 `return` 이나 `raise` 로 끝나는지입니다."""
    match body[-1] if body else None:
        case ir.Return() | ir.Fail():
            return True
        case ir.If(body=first, orelse=second):
            return _always_returns(first) and _always_returns(second)
        case ir.Guarded(body=inner):
            return _always_returns(inner)
    return False


class FunctionError(Exception):
    """정의에서 부를 수 없는 함수입니다."""


class Functions:
    """정의가 부르는 함수의 IR 입니다. 함수마다 한 번 만듭니다."""

    def __init__(self) -> None:
        #: 만드는 중인 함수는 `None` 입니다.
        self._found: dict[types.FunctionType, ir.Function | None] = {}

    def parsed(self, target: types.FunctionType) -> ir.Function:
        if target not in self._found:
            self._found[target] = None
            try:
                self._found[target] = self._parse(target)
            except BaseException:
                del self._found[target]
                raise
        function = self._found[target]
        if function is None:
            raise FunctionError("a function cannot call itself, directly or through another function")
        return function

    def _parse(self, target: types.FunctionType) -> ir.Function:
        parameters = _parameters(target)
        source, path, start_line = _source_of(target)
        if source.decorator_list or hasattr(target, "__wrapped__"):
            raise FunctionError("a function called in a model definition has no decorator")
        locals_, sources = _bindings(source.body)
        locals_.update(parameters)
        parser = _BodyParser(
            is_time_method=False,
            namespace=function_namespace(target),
            definition_names=(),
            locals_=locals_,
            sources=sources,
            functions=self,
            parameters=parameters,
        )
        body = parser.block(source.body)
        rejections = _rejections(parser, target.__name__, path)
        function = ir.Function(
            name=target.__name__,
            body=body,
            locals=frozenset(locals_),
            path=path,
            start_line=start_line,
            rejections=rejections,
            parameters=parameters,
            target=target,
        )
        if not rejections and not (function.returned and _always_returns(body)):
            raise FunctionError("a function must return a value on every path")
        return function


def _parameters(target: types.FunctionType) -> tuple[str, ...]:
    """함수의 매개변수입니다."""
    if target.__name__ == "<lambda>":
        raise FunctionError("write it with def; a lambda is not called in a model definition")
    parameters = inspect.signature(target).parameters
    for name, parameter in parameters.items():
        if parameter.kind not in (parameter.POSITIONAL_ONLY, parameter.POSITIONAL_OR_KEYWORD):
            raise FunctionError(f"write the parameter {name} without *")
        if parameter.default is not parameter.empty and not _is_constant(parameter.default):
            raise FunctionError(f"the default of {name} must be a number or string constant")
    return tuple(parameters)


def _rejections(parser: _BodyParser, name: str, path: str) -> tuple[ir.Rejection, ...]:
    """받지 않는 코드입니다. 부르는 함수의 것은 한 번씩만 뒤에 적습니다."""
    own = [ir.Rejection(name, path, error.node.lineno, error.form, error.hint) for error in parser.rejections]
    return tuple(dict.fromkeys((*own, *parser.called_rejections)))


def parse_function(
    func: Any,
    *,
    name: str,
    kind: DefinitionKind,
    products: tuple | None,
    definition_names: Collection[str],
    functions: Functions,
) -> ir.Definition:
    """정의의 함수 하나를 IR 로 바꿉니다.

    ``definition_names`` 는 모델의 모든 정의 이름입니다. 본문의 `self.X` 가 정의인지 볼 때 씁니다. ``functions`` 는 모델의
    정의가 함께 쓰는, 부르는 함수의 IR 입니다.
    """
    function, path, start_line = _source_of(func)
    is_time_method = kind is DefinitionKind.TIME_METHOD
    locals_, sources = _bindings(function.body)
    if is_time_method:
        locals_.add("t")
    parser = _BodyParser(
        is_time_method=is_time_method,
        namespace=function_namespace(func),
        definition_names=definition_names,
        locals_=locals_,
        sources=sources,
        functions=functions,
    )
    body = parser.block(function.body)
    return ir.Definition(
        name=name,
        kind=kind,
        products=products,
        returns=return_type_of(func),
        body=body,
        locals=frozenset(locals_),
        path=path,
        start_line=start_line,
        rejections=_rejections(parser, name, path),
    )
