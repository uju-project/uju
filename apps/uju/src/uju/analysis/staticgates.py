"""분석기를 만들기 전에 모델 소스만 읽고 하는 점검입니다.

`uju check` 와 빌드가 같은 표 :data:`STATIC_GATES` 를 돕니다. 점검의 이름은 `uju check --json` 의 `name` 이고, 빌드
오류에서는 줄 앞에 나옵니다.
"""

from __future__ import annotations

import ast
import dataclasses
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from enum import Enum
from typing import Any

from ..callforms import time_call_argument
from ..definitions import DefinitionKind, return_annotation
from ..nameorigin import function_namespace
from .astscope import locally_bound_names, parameter_names
from .findings import Finding, in_source_order
from .foreignwrites import foreign_writes
from .info import ReturnKind, classify_return_kind
from .modelclasses import package_name
from .modeldefs import ModelDefinition, model_definitions


@dataclasses.dataclass(frozen=True)
class StaticGate:
    """점검 하나입니다."""

    name: str
    #: 모델 클래스에서 문제를 찾는 함수입니다.
    find: Callable[[type], Iterable[Finding]]
    #: 문제가 없을 때 `uju check` 가 `[ok]` 로 출력하는 문장입니다.
    ok_message: str
    #: 문제를 출력한 뒤 붙이는 안내입니다.
    hint: str
    #: 이 문제가 있으면 분석기를 만들 수 없는 점검에만 적습니다. `uju check` 는 이 문장을 출력하고 바로 중단합니다.
    stops_with: str | None = None

    def findings(self, model_cls: type) -> list[Finding]:
        return in_source_order(self.find(model_cls))


# =============================================================================
# 반환 타입 주석
# =============================================================================


def _return_annotation(definition: ModelDefinition) -> Any:
    """정의의 반환 타입입니다. 주석을 해석하지 못하면 `None` 입니다."""
    try:
        return return_annotation(definition.func)
    except Exception:
        return None


def _return_type_problem(
    definition: ModelDefinition, node: ast.FunctionDef | ast.AsyncFunctionDef | None
) -> str | None:
    if node is not None and node.returns is not None:
        written = ast.unparse(node.returns)
    else:
        annotation = getattr(definition.func, "__annotations__", {}).get("return")
        if annotation is None:
            return "no return type annotation"
        written = annotation if isinstance(annotation, str) else getattr(annotation, "__name__", repr(annotation))
    resolved = _return_annotation(definition)
    # 열거형을 반환하는 정의는 분석기가 종류를 모르지만 그대로 빌드됩니다.
    if isinstance(resolved, type) and issubclass(resolved, Enum):
        return None
    if classify_return_kind(resolved) is ReturnKind.UNKNOWN:
        return f"unsupported return type `{written}`"
    return None


def _return_types(model_cls: type) -> Iterator[Finding]:
    for definition in model_definitions(model_cls):
        node = definition.node()
        problem = _return_type_problem(definition, node)
        if problem is not None:
            line = definition.file_line(node.lineno) if node is not None else definition.start_line
            yield Finding.at(definition.name, line, problem, form=problem)


RETURN_TYPES = StaticGate(
    "return_types",
    _return_types,
    ok_message="every definition has a supported return type annotation",
    hint="Supported return types are int, float, bool, str, Annotated[Array[T], Shape(…)] and Record subclasses. "
    "Without an annotation the analyzer stops; with an unsupported one the run stops with NameError.",
    stops_with="Fix the return type annotations and run again.",
)


# =============================================================================
# 프로퍼티가 읽는 `t`
# =============================================================================


def free_t_reads(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[int]:
    """함수가 정의하지 않은 이름 `t` 를 읽는 줄입니다.

    함수 안 어디에서든 `t` 를 정의하면 비어 있습니다. 컴프리헨션의 변수처럼 범위가 좁은 `t` 까지 구별하지는 않습니다.
    """
    if "t" in locally_bound_names(function):
        return []
    return sorted(
        {
            node.lineno
            for node in ast.walk(function)
            if isinstance(node, ast.Name) and node.id == "t" and isinstance(node.ctx, ast.Load)
        }
    )


def _defined_outside(func: Any, name: str) -> bool:
    """함수가 전역 변수나 바깥 함수의 지역 변수에서 이름을 찾을 수 있는지 봅니다."""
    code = getattr(func, "__code__", None)
    return (code is not None and name in code.co_freevars) or name in getattr(func, "__globals__", {})


def _property_t(model_cls: type) -> Iterator[Finding]:
    for definition in model_definitions(model_cls):
        node = definition.node()
        if (
            definition.kind is DefinitionKind.PROPERTY
            and node is not None
            and not _defined_outside(definition.func, "t")
        ):
            for line in free_t_reads(node):
                yield Finding.at(definition.name, definition.file_line(line), "free name t in a property body")


PROPERTY_T = StaticGate(
    "property_t",
    _property_t,
    ok_message="no free name t in property bodies",
    hint="A property has no time, so `t` is a NameError. If the value depends on time, make it a time method "
    "`def X(self, t: int)`; otherwise do not read `t`.",
)


# =============================================================================
# 시간 메서드 안에서 바꾸는 `t`
# =============================================================================

_AUGMENTED_OPERATORS: Mapping[type[ast.operator], str] = {
    ast.Add: "+",
    ast.Sub: "-",
    ast.Mult: "*",
    ast.Div: "/",
    ast.FloorDiv: "//",
    ast.Mod: "%",
    ast.Pow: "**",
    ast.LShift: "<<",
    ast.RShift: ">>",
    ast.BitOr: "|",
    ast.BitXor: "^",
    ast.BitAnd: "&",
    ast.MatMult: "@",
}


def _stores(target: ast.AST | None, name: str) -> bool:
    return target is not None and any(
        isinstance(node, ast.Name) and node.id == name and isinstance(node.ctx, ast.Store) for node in ast.walk(target)
    )


def _rebinding(node: ast.AST, name: str) -> tuple[int, str] | None:
    """노드가 이름에 새 값을 정하면 `(줄, 어떻게 정하는지)` 를 반환합니다."""
    match node:
        case ast.Assign(targets=targets) if any(_stores(target, name) for target in targets):
            return node.lineno, f"{name} = …"
        case ast.AugAssign(target=target, op=operator) if _stores(target, name):
            return node.lineno, f"{name} {_AUGMENTED_OPERATORS[type(operator)]}= …"
        case ast.AnnAssign(target=target) if _stores(target, name):
            return node.lineno, f"{name}: … = …"
        case ast.For(target=target) | ast.AsyncFor(target=target) if _stores(target, name):
            return node.lineno, f"for {name} in …"
        case ast.comprehension(target=target) if _stores(target, name):
            return target.lineno, f"… for {name} in …"
        case ast.NamedExpr(target=target) if _stores(target, name):
            return node.lineno, f"{name} := …"
        case ast.withitem(optional_vars=target) if _stores(target, name):
            return target.lineno, f"with … as {name}"
        case ast.ExceptHandler(name=bound) if bound == name:
            return node.lineno, f"except … as {name}"
        case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
            if any((alias.asname or alias.name.partition(".")[0]) == name for alias in aliases):
                return node.lineno, f"import … as {name}"
        case ast.Global(names=names) | ast.Nonlocal(names=names) if name in names:
            return node.lineno, f"{type(node).__name__.lower()} {name}"
        case ast.FunctionDef(args=arguments) | ast.AsyncFunctionDef(args=arguments) if name in parameter_names(
            arguments
        ):
            return node.lineno, f"def {node.name}(… {name} …)"
        case ast.Lambda(args=arguments) if name in parameter_names(arguments):
            return node.lineno, f"lambda … {name} …: …"
    return None


def time_param_rebinds(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[tuple[int, str]]:
    """함수의 둘째 매개변수(시점)에 새 값을 정하는 위치의 `(줄, 어떻게 정하는지)` 입니다."""
    if len(function.args.args) < 2:
        return []
    name = function.args.args[1].arg
    inner = (node for node in ast.walk(function) if node is not function)
    return list(dict.fromkeys(found for node in inner if (found := _rebinding(node, name)) is not None))


def _time_param_rebound(model_cls: type) -> Iterator[Finding]:
    for definition in model_definitions(model_cls):
        node = definition.node()
        if definition.kind is DefinitionKind.TIME_METHOD and node is not None:
            for line, form in time_param_rebinds(node):
                message = f"rebinds the time parameter: {form}"
                yield Finding.at(definition.name, definition.file_line(line), message, form=form)


TIME_PARAM_REBOUND = StaticGate(
    "time_param_rebound",
    _time_param_rebound,
    ok_message="no assignment rebinds the time parameter t in time method bodies",
    hint="The C engine does not build a time method that rebinds `t`. Use another name (`k = t - 1`, `for i in …`).",
)


# =============================================================================
# 다른 속성의 값을 고치는 쓰기
# =============================================================================


def _foreign_writes(model_cls: type) -> Iterator[Finding]:
    definitions = model_definitions(model_cls)
    arrays = {
        definition.name
        for definition in definitions
        if classify_return_kind(_return_annotation(definition)) is ReturnKind.NDARRAY
    }
    package = package_name(model_cls)
    for definition in definitions:
        node = definition.node()
        if node is None:
            continue
        namespace = function_namespace(definition.func)
        for line, target, form in foreign_writes(node, definition.name, namespace, package=package, arrays=arrays):
            message = f"writes to the slot of another attribute {target}: {form}"
            yield Finding.at(definition.name, definition.file_line(line), message, target=target, form=form)


FOREIGN_WRITES = StaticGate(
    "foreign_writes",
    _foreign_writes,
    ok_message="no definition writes to the return value of another attribute",
    hint="A definition writes only to the `return_value()` slot of its own name. If it changes a cell of another "
    "attribute, whether a reader sees the value before or after the change depends on the computation order, "
    "and the C engine and the interpreter do not share one order. The same applies when the change goes through "
    "a local name (`a = self.X`) or a helper function's parameter. Create the changed value inside that "
    "attribute's definition, or change a `.copy()` of it.",
)


# =============================================================================
# 정의의 종류와 맞지 않는 호출
# =============================================================================

#: 프로퍼티를 `self.P(…)` 로 호출했습니다.
PROPERTY_CALLED = "property_called"
#: 시간 메서드를 호출하지 않고 `self.M` 으로 읽었습니다.
TIME_METHOD_AS_VALUE = "time_method_as_value"
#: 시점 인자가 실수입니다.
FLOAT_TIME_ARGUMENT = "float_time_argument"


def _is_surely_float(node: ast.AST) -> bool:
    """식의 값이 언제나 실수인지 봅니다. 알 수 없으면 거짓입니다."""
    match node:
        case ast.Constant(value=value):
            return isinstance(value, float)
        case ast.Call(func=ast.Name(id=name)):
            return name == "float"
        case ast.BinOp(left=left, op=operator, right=right):
            return isinstance(operator, ast.Div) or _is_surely_float(left) or _is_surely_float(right)
        case ast.UnaryOp(operand=operand):
            return _is_surely_float(operand)
    return False


def call_kind_mismatches(
    function: ast.FunctionDef | ast.AsyncFunctionDef, properties: Collection[str], time_methods: Collection[str]
) -> list[tuple[int, str, str]]:
    """프로퍼티를 호출하거나, 시간 메서드를 호출하지 않고 읽거나, 시점으로 실수를 넘기는 위치입니다.

    `(줄, 종류, 설명)` 을 반환합니다. 상품에 따라 프로퍼티이기도 하고 시간 메서드이기도 한 이름은 세지 않습니다.
    """
    called: set[int] = set()
    found: dict[tuple[int, str, str], None] = {}
    # `ast.walk` 는 호출을 그 안의 속성보다 먼저 방문합니다.
    for node in ast.walk(function):
        match node:
            case ast.Call(func=ast.Attribute(value=ast.Name(id="self"), attr=name)):
                called.add(id(node.func))
                if name in properties and name not in time_methods:
                    found.setdefault((node.lineno, PROPERTY_CALLED, f"self.{name}(…): {name} is a property"))
                elif name in time_methods and name not in properties:
                    time = time_call_argument(node)
                    if time is not None and _is_surely_float(time):
                        form = f"self.{name}({ast.unparse(time)}): the time is a float"
                        found.setdefault((node.lineno, FLOAT_TIME_ARGUMENT, form))
            case ast.Attribute(value=ast.Name(id="self"), attr=name, ctx=ast.Load()) if id(node) not in called:
                if name in time_methods and name not in properties:
                    form = f"self.{name}: a time method used as a value without a call"
                    found.setdefault((node.lineno, TIME_METHOD_AS_VALUE, form))
    return list(found)


def _call_kinds(model_cls: type) -> Iterator[Finding]:
    definitions = model_definitions(model_cls)
    properties = {definition.name for definition in definitions if definition.kind is DefinitionKind.PROPERTY}
    time_methods = {definition.name for definition in definitions if definition.kind is DefinitionKind.TIME_METHOD}
    for definition in definitions:
        node = definition.node()
        if node is not None:
            for line, kind, form in call_kind_mismatches(node, properties, time_methods):
                yield Finding.at(definition.name, definition.file_line(line), form, kind=kind, form=form)


CALL_KINDS = StaticGate(
    "call_kinds",
    _call_kinds,
    ok_message="no self.X call or reference that does not match the kind of the definition",
    hint="A property is a value (`self.P`), a time method is a call with a time (`self.M(t)`), and the time is an "
    "integer. Otherwise the interpreter stops with `TypeError` or takes a float time as a cache key, and the "
    "C engine fails to build.",
)


#: 점검과 그 순서입니다.
STATIC_GATES = (RETURN_TYPES, PROPERTY_T, TIME_PARAM_REBOUND, FOREIGN_WRITES, CALL_KINDS)

#: 빌드 오류에 적는 문제의 최대 수입니다.
_SHOWN = 12


def require_static_gates(model_cls: type) -> None:
    """점검에 걸린 문제가 있으면 `ValueError` 를 냅니다. 빌드가 분석기를 만들기 전에 호출합니다."""
    lines = [f"  {gate.name}: {found.text}" for gate in STATIC_GATES for found in gate.findings(model_cls)]
    if lines:
        shown = [*lines[:_SHOWN], "  …"] if len(lines) > _SHOWN else lines
        raise ValueError(
            f"The model definitions break the contract, so nothing is built ({len(lines)} findings):\n"
            + "\n".join(shown)
            + "\n  `uju check` explains the reason and the fix for each item."
        )
