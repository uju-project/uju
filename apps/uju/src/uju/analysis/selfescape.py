"""정의가 `self` 를 다른 함수에 넘길 때, 그 함수가 읽는 모델 속성까지 따라갑니다.

분석기는 `self.X` 만 보고 의존성을 셉니다. `helper(self)`, `getattr(self, "X")`, `m = self`, 평범한 메서드
`self.scaled(2.0)` 뒤에 숨은 읽기를 놓치면, 계약마다 달라지는 값을 한 번만 계산하게 됩니다. 이 모듈은 세 가지를 합니다.

1. `getattr(self, "X")` 와 지역 별칭 `m = self` 를 `self.X` 로 바꿔 씁니다.
2. `self` 를 받는 함수의 소스를 읽어, 받은 매개변수를 `self` 로 바꾸고 같은 일을 반복합니다.
3. 그래도 따라갈 수 없는 위치를 모읍니다. 이런 정의가 있는 모델은 빌드하지 않습니다.

프레임워크의 메서드는 따라가지 않습니다. 무엇을 읽는지는 `modelclasses.helper_state_reads` 가 압니다.
"""

from __future__ import annotations

import ast
import copy
import dataclasses
import functools
import inspect
from collections import Counter
from collections.abc import Callable, Mapping
from typing import Any, NamedTuple

from ..callforms import bare_self_names
from ..nameorigin import in_package
from ..sourcetree import source_tree
from .astscope import definition_node, locally_bound_names

#: `self` 를 받아도 모델 속성을 읽지 않는 내장 함수입니다.
HARMLESS_BUILTINS = frozenset({"isinstance", "type", "id"})

#: 함수를 몇 단계까지 따라갈지입니다.
MAX_DEPTH = 8

#: 따라간 함수가 다른 뜻으로 쓰던 `self` 를 이 이름으로 바꿉니다.
_SHADOWED_SELF = "_uju_shadowed_self"


class EscapeMember(NamedTuple):
    """`self.X` 로 부르거나 읽는, 소스를 따라갈 수 있는 멤버입니다."""

    function: Any
    #: 호출의 첫 인자가 몇 번째 매개변수로 들어가는지입니다. 정적 메서드는 0, 나머지는 1 입니다.
    skip: int
    #: 첫 매개변수로 모델을 받는지입니다. 정적 메서드와 클래스 메서드는 거짓입니다.
    takes_self: bool


class EscapeSite(NamedTuple):
    """따라갈 수 없는 위치입니다."""

    #: 정의 소스 안의 줄입니다.
    line: int
    form: str


@dataclasses.dataclass
class SelfEscapes:
    """정의 하나를 따라간 결과입니다."""

    #: 별칭과 `getattr` 를 `self.X` 로 바꿔 쓴 정의입니다.
    tree: ast.Module
    #: 따라간 함수들입니다. 모델을 받는 매개변수가 `self` 로 바뀌어 있습니다.
    helpers: list[ast.AST]
    opaque: list[EscapeSite]


def escape_members(model_cls: type, user_attribute_names: set[str]) -> dict[str, EscapeMember]:
    """소스를 따라갈 멤버입니다. 모델의 평범한 메서드와, `Uju` 를 상속하지 않는 믹스인의 멤버가 여기에 듭니다."""
    found: dict[str, EscapeMember] = {}
    seen: set[str] = set()
    for cls in model_cls.__mro__[:-1]:
        for name, raw in vars(cls).items():
            if name in seen:
                continue
            seen.add(name)
            is_dunder = name.startswith("__") and name.endswith("__")
            if in_package(cls.__module__, "uju") or name in user_attribute_names or is_dunder:
                continue
            member = _member(raw)
            if member is not None:
                found[name] = member
    return found


def _member(raw: Any) -> EscapeMember | None:
    match raw:
        case property(fget=function) if function is not None:
            return EscapeMember(function, skip=1, takes_self=True)
        case functools.cached_property(func=function):
            return EscapeMember(function, skip=1, takes_self=True)
        case staticmethod(__func__=function):
            return EscapeMember(function, skip=0, takes_self=False)
        case classmethod(__func__=function):
            return EscapeMember(function, skip=1, takes_self=False)
    return EscapeMember(raw, skip=1, takes_self=True) if inspect.isfunction(raw) else None


def _needs_following(tree: ast.AST, members: Mapping[str, EscapeMember]) -> bool:
    return bool(bare_self_names(tree)) or any(
        isinstance(node, ast.Attribute) and _is_self(node.value) and (node.attr in members or node.attr == "__dict__")
        for node in ast.walk(tree)
    )


def resolve_self_escapes(
    tree: ast.Module,
    namespace: Mapping[str, Any],
    members: Mapping[str, EscapeMember],
    namespace_of: Callable[[Any], Mapping[str, Any]],
) -> SelfEscapes:
    """정의 하나를 따라갑니다. 따라갈 것이 없으면 `tree` 를 그대로 담고, 있으면 고친 사본을 담습니다.

    `namespace` 는 정의가 보는 전역 이름이고, `namespace_of` 는 따라간 함수의 전역 이름을 구하는 함수입니다.
    """
    if not _needs_following(tree, members):
        return SelfEscapes(tree, [], [])
    resolver = _Resolver(members, namespace_of)
    rewritten = resolver.resolve(copy.deepcopy(tree), namespace, depth=0)
    assert isinstance(rewritten, ast.Module)
    return SelfEscapes(rewritten, resolver.helpers, resolver.opaque)


class _Resolver:
    """함수를 따라가며 결과를 모읍니다. 같은 함수는 한 번만 따라가므로 서로 부르는 함수에서도 끝납니다."""

    def __init__(self, members: Mapping[str, EscapeMember], namespace_of: Callable[[Any], Mapping[str, Any]]):
        self.members = members
        self.namespace_of = namespace_of
        self.visited: set[tuple[int, tuple[str, ...]]] = set()
        self.helpers: list[ast.AST] = []
        self.opaque: list[EscapeSite] = []

    def resolve(self, tree: ast.AST, namespace: Mapping[str, Any], depth: int) -> ast.AST:
        """소스를 바꿔 쓰고, `self` 를 넘기는 호출을 모두 따라갑니다. 바꿔 쓴 소스를 반환합니다."""
        tree = _rewrite(tree)
        local_names = locally_bound_names(tree) - {"self"}
        followed: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and _is_self(node.value):
                self._follow_member(node, depth)
            elif isinstance(node, ast.Call):
                followed |= self._follow_call(node, namespace, local_names, depth)
        for name in bare_self_names(tree):
            if id(name) not in followed:
                self.opaque.append(EscapeSite(name.lineno, _enclosing_form(tree, name)))
        return tree

    def _follow_member(self, node: ast.Attribute, depth: int) -> None:
        """`self.X` 의 X 가 따라갈 멤버이면 모델을 받는 첫 매개변수를 따라갑니다."""
        if node.attr == "__dict__":
            self.opaque.append(EscapeSite(node.lineno, "self.__dict__"))
            return
        member = self.members.get(node.attr)
        if member is None:
            return
        parameters = _positional_parameters(member.function)[:1] if member.takes_self else []
        if member.takes_self and not parameters:
            self.opaque.append(EscapeSite(node.lineno, f"self.{node.attr}"))
            return
        self._follow(member.function, parameters, node, depth)

    def _follow_call(self, node: ast.Call, namespace: Mapping[str, Any], local_names: set[str], depth: int) -> set[int]:
        """`self` 를 인자로 넘기는 호출을 따라갑니다. 따라간 `self` 노드의 `id` 를 반환합니다."""
        positional = [index for index, argument in enumerate(node.args) if _is_self(argument)]
        keywords = [keyword for keyword in node.keywords if _is_self(keyword.value)]
        if not positional and not keywords:
            return set()
        passed = {id(node.args[index]) for index in positional} | {id(keyword.value) for keyword in keywords}
        name = node.func.id if isinstance(node.func, ast.Name) else None
        if name in HARMLESS_BUILTINS and name not in namespace and name not in local_names:
            return passed
        callee = self._callee(node.func, namespace, local_names)
        if callee is None:
            return set()
        function, skip = callee
        parameters = _receiving_parameters(function, skip, node, positional, keywords)
        if parameters is None:
            return set()
        self._follow(function, parameters, node, depth)
        return passed

    def _callee(self, func: ast.expr, namespace: Mapping[str, Any], local_names: set[str]) -> tuple[Any, int] | None:
        """호출하는 함수와, 첫 인자가 들어가는 매개변수의 번호입니다. 따라갈 수 없으면 `None` 입니다."""
        match func:
            case ast.Attribute(value=ast.Name(id="self"), attr=name):
                member = self.members.get(name)
                return (member.function, member.skip) if member is not None else None
            case ast.Name(id=name) if name not in local_names:
                function = namespace.get(name)
            case ast.Attribute(value=ast.Name(id=owner), attr=name) if owner not in local_names:
                module = namespace.get(owner)
                function = getattr(module, name, None) if inspect.ismodule(module) else None
            case _:
                return None
        if not inspect.isfunction(function) or in_package(function.__module__ or "", "uju"):
            return None
        return function, 0

    def _follow(self, function: Any, parameters: list[str], site: ast.expr, depth: int) -> None:
        """함수의 소스에서 `parameters` 를 `self` 로 바꾸고 그 안을 따라갑니다."""
        key = (id(function), tuple(sorted(parameters)))
        if key in self.visited:
            return
        self.visited.add(key)
        where = _short(site)
        if depth >= MAX_DEPTH:
            self.opaque.append(EscapeSite(site.lineno, f"{where}: followed deeper than {MAX_DEPTH}"))
            return
        definition = _function_node(function)
        if definition is None:
            self.opaque.append(EscapeSite(site.lineno, f"{where}: cannot read the source"))
            return
        renames = {} if "self" in parameters else {"self": _SHADOWED_SELF}
        _Renamer(renames | dict.fromkeys(parameters, "self")).visit(definition)
        # 따라간 함수의 줄 번호는 정의의 줄이 아니므로, 그 안에서 찾은 위치는 호출한 줄로 바꿔 적습니다.
        before = len(self.opaque)
        position = len(self.helpers)
        self.helpers.insert(position, self.resolve(definition, self.namespace_of(function), depth + 1))
        self.opaque[before:] = [EscapeSite(site.lineno, f"{where} → {inner.form}") for inner in self.opaque[before:]]


def _is_self(node: ast.expr) -> bool:
    return isinstance(node, ast.Name) and node.id == "self"


def _positional_parameters(function: Any) -> list[str]:
    try:
        parameters = inspect.signature(function).parameters.values()
    except (TypeError, ValueError):
        return []
    positional = (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    return [parameter.name for parameter in parameters if parameter.kind in positional]


def _receiving_parameters(
    function: Any, skip: int, call: ast.Call, positional: list[int], keywords: list[ast.keyword]
) -> list[str] | None:
    """호출에서 `self` 를 받는 매개변수의 이름입니다. `*args` 나 `**kwargs` 로 들어가 알 수 없으면 `None` 입니다."""
    ordered = _positional_parameters(function)[skip:]
    if positional:
        last = positional[-1]
        if last >= len(ordered) or any(isinstance(argument, ast.Starred) for argument in call.args[:last]):
            return None
    try:
        accepted = {
            parameter.name
            for parameter in inspect.signature(function).parameters.values()
            if parameter.kind is not inspect.Parameter.VAR_KEYWORD
        }
    except (TypeError, ValueError):
        return None
    named = [keyword.arg for keyword in keywords]
    if any(name is None or name not in accepted for name in named):
        return None
    return [*(ordered[index] for index in positional), *named]


def _function_node(function: Any) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    tree = source_tree(function)
    return definition_node(tree) if tree is not None else None


def _rewrite(tree: ast.AST) -> ast.AST:
    """지역 별칭 `m = self` 를 `self` 로, `getattr(self, "X")` 를 `self.X` 로 바꿉니다."""
    while aliases := _self_aliases(tree):
        _AliasRewriter(aliases).visit(tree)
    return ast.fix_missing_locations(_GetattrRewriter().visit(tree))


def _self_aliases(tree: ast.AST) -> set[str]:
    """`m = self` 로 한 번만 정한 지역 변수입니다."""
    stores: Counter[str] = Counter()
    aliases: set[str] = set()
    for node in ast.walk(tree):
        match node:
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()) | ast.arg(arg=name):
                stores[name] += 1
            case ast.Assign(targets=[ast.Name(id=name)], value=ast.Name(id="self")) if name != "self":
                aliases.add(name)
    return {name for name in aliases if stores[name] == 1}


class _AliasRewriter(ast.NodeTransformer):
    """별칭을 읽는 곳을 `self` 로 바꾸고, 별칭을 정하는 대입을 지웁니다."""

    def __init__(self, aliases: set[str]) -> None:
        self.aliases = aliases

    def visit_Assign(self, node: ast.Assign) -> ast.AST:
        match node.targets:
            case [ast.Name(id=name)] if name in self.aliases:
                return ast.copy_location(ast.Pass(), node)
        return self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> ast.AST:
        if node.id in self.aliases and isinstance(node.ctx, ast.Load):
            return ast.copy_location(ast.Name(id="self", ctx=ast.Load()), node)
        return node


class _GetattrRewriter(ast.NodeTransformer):
    """`getattr(self, "X", …)` 와 `hasattr(self, "X")` 를 `self.X` 로 바꿉니다."""

    def visit_Call(self, node: ast.Call) -> ast.AST:
        self.generic_visit(node)
        match node:
            case ast.Call(
                func=ast.Name(id="getattr" | "hasattr"),
                args=[ast.Name(id="self") as owner, ast.Constant(value=str(name)), *_],
                keywords=[],
            ) if name.isidentifier():
                return ast.copy_location(ast.Attribute(value=owner, attr=name, ctx=ast.Load()), node)
        return node


class _Renamer(ast.NodeTransformer):
    """이름과 매개변수를 바꿉니다."""

    def __init__(self, renames: Mapping[str, str]) -> None:
        self.renames = renames

    def visit_Name(self, node: ast.Name) -> ast.AST:
        node.id = self.renames.get(node.id, node.id)
        return node

    def visit_arg(self, node: ast.arg) -> ast.AST:
        node.arg = self.renames.get(node.arg, node.arg)
        return node


def _short(node: ast.AST) -> str:
    """식의 소스를 60자 안에서 한 줄로 적습니다."""
    text = " ".join(ast.unparse(node).split())
    return text if len(text) <= 60 else text[:57] + "…"


def _enclosing_form(tree: ast.AST, name: ast.Name) -> str:
    """`self` 를 담은 호출이나 리스트처럼, 위치를 알아볼 수 있는 가장 가까운 식의 소스입니다."""
    parents = {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    node: ast.AST = name
    while isinstance(parent := parents.get(id(node)), ast.expr):
        node = parent
        if isinstance(node, (ast.Call, ast.List, ast.Tuple, ast.Set, ast.Dict)):
            break
    return _short(node)
