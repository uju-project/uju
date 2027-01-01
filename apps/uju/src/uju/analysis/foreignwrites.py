"""정의가 다른 속성의 값을 고치는 위치를 찾습니다.

다른 속성의 배열이나 Record 를 고치면, 그 값을 읽는 정의가 고치기 전 값을 볼지 고친 뒤 값을 볼지가 계산 순서에 달립니다.
세 가지 쓰기를 찾습니다.

1. `self.X[…] = …`, `self.X.f = …`, `self.X(t).f = …` 처럼 직접 대입합니다.
2. `a = self.X` 로 받은 지역 변수를 고칩니다. `a[…] = …`, `a.fill(…)`, 배열이면 `a += …` 도 해당합니다.
3. `self.X` 나 2의 변수를 모델 패키지의 함수에 넘기고, 그 함수가 받은 인자를 고칩니다.
"""

from __future__ import annotations

import ast
import types
from collections import defaultdict
from collections.abc import Collection, Iterator, Mapping
from typing import Any, NamedTuple

from ..sourcetree import source_tree
from .astscope import definition_node

#: 배열의 값을 바꾸는 메서드입니다.
_MUTATING_METHODS = frozenset({"fill", "sort", "put"})


class _View(NamedTuple):
    """식이 가리키는 속성입니다."""

    attribute: str
    #: 속성의 값 전체를 가리키는지입니다. `self.X[1:]` 이나 `self.X.f` 처럼 일부만 가리키면 거짓입니다.
    whole: bool


def _is_self_attribute(node: ast.AST) -> bool:
    return isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self"


def _assigned_targets(node: ast.AST) -> Iterator[ast.expr]:
    """대입문이 값을 넣는 대상입니다. 튜플과 별표는 풀어서 하나씩 반환합니다."""
    if isinstance(node, ast.Assign):
        pending = list(node.targets)
    elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
        pending = [node.target]
    else:
        return
    while pending:
        target = pending.pop(0)
        if isinstance(target, (ast.Tuple, ast.List)):
            pending = [*target.elts, *pending]
        elif isinstance(target, ast.Starred):
            pending.insert(0, target.value)
        else:
            yield target


def _written_attribute(target: ast.expr) -> str | None:
    """`self.X[…]`, `self.X.f`, `self.X(t).f` 에 대입할 때 바뀌는 속성 `X` 입니다. `self.X = …` 는 `None` 입니다."""
    node: ast.AST = target
    if _is_self_attribute(node):
        return None
    while isinstance(node, (ast.Subscript, ast.Attribute, ast.Call)):
        node = node.func if isinstance(node, ast.Call) else node.value
        if _is_self_attribute(node):
            return node.attr
    return None


def _viewed_attribute(node: ast.expr) -> _View | None:
    """식이 속성의 값이나 그 일부를 그대로 가리키는지 봅니다. `self.X.copy()` 는 새 값이므로 `None` 입니다."""
    whole = True
    while isinstance(node, (ast.Subscript, ast.Attribute)) and not _is_self_attribute(node):
        node = node.value
        whole = False
    if isinstance(node, ast.Call) and _is_self_attribute(node.func):
        node = node.func
    return _View(node.attr, whole) if _is_self_attribute(node) else None


def _written_name(target: ast.expr) -> str | None:
    """`a[0]` 이나 `a.f[1]` 에 대입할 때 바뀌는 지역 변수 `a` 입니다. `a = …` 는 `None` 입니다."""
    node: ast.AST = target
    while isinstance(node, (ast.Subscript, ast.Attribute)):
        node = node.value
    return node.id if isinstance(node, ast.Name) and node is not target else None


def _inplace_writes(function: ast.AST, arrays_by_name: Mapping[str, bool]) -> Iterator[tuple[int, str, str]]:
    """지역 변수가 가리키는 값을 고치는 위치의 `(줄, 변수, 대상의 소스)` 입니다.

    `arrays_by_name` 은 살펴볼 변수와, 그 변수가 배열 전체를 가리키는지입니다. 배열에 `a += 1.0` 을 하면 배열이 바뀌고,
    스칼라에 하면 변수만 새 값을 가리킵니다.
    """
    for node in ast.walk(function):
        match node:
            case ast.Call(func=ast.Attribute(value=ast.Name(id=name), attr=method) as called):
                if method in _MUTATING_METHODS and name in arrays_by_name:
                    yield node.lineno, name, ast.unparse(called)
        for target in _assigned_targets(node):
            name = _written_name(target)
            if name in arrays_by_name:
                yield node.lineno, name, ast.unparse(target)
            elif isinstance(node, ast.AugAssign) and isinstance(target, ast.Name) and arrays_by_name.get(target.id):
                yield node.lineno, target.id, target.id


def _package_function(call: ast.Call, namespace: Mapping[str, Any], package: str | None) -> Any:
    """`f(…)` 나 `module.f(…)` 가 부르는 모델 패키지의 함수입니다. 다른 패키지의 함수는 `None` 입니다."""
    match call.func:
        case ast.Name(id=name):
            function = namespace.get(name)
        case ast.Attribute(value=ast.Name(id=owner), attr=name):
            module = namespace.get(owner)
            function = getattr(module, name, None) if isinstance(module, types.ModuleType) else None
        case _:
            return None
    if not isinstance(function, types.FunctionType):
        return None
    if package is not None and (function.__module__ or "").partition(".")[0] != package:
        return None
    return function


class _ParameterWrites(NamedTuple):
    """함수가 받은 인자를 고치는 위치입니다."""

    parameters: list[str]
    #: 매개변수 이름과, 그 인자를 고치는 대상의 소스들입니다.
    writes: Mapping[str, list[str]]


def _parameter_writes(function: Any) -> _ParameterWrites | None:
    """함수의 소스를 읽어 어느 인자를 고치는지 봅니다. 소스를 읽지 못하면 `None` 입니다."""
    tree = source_tree(function)
    node = definition_node(tree) if tree is not None else None
    if node is None:
        return None
    parameters = [argument.arg for argument in (*node.args.posonlyargs, *node.args.args)]
    writes: defaultdict[str, list[str]] = defaultdict(list)
    for _, name, target in _inplace_writes(node, dict.fromkeys(parameters, True)):
        writes[name].append(target)
    return _ParameterWrites(parameters, writes)


def foreign_writes(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    own_name: str,
    namespace: Mapping[str, Any] | None = None,
    *,
    package: str | None = None,
    arrays: Collection[str] = (),
) -> list[tuple[int, str, str]]:
    """정의 `own_name` 이 다른 속성의 값을 고치는 위치의 `(정의 소스 안의 줄, 속성, 대상의 소스)` 입니다.

    `arrays` 는 배열을 반환하는 속성의 이름입니다. `namespace` 를 주면 `package` 의 함수에 넘긴 값도 따라갑니다. 한
    번이라도 `self.X` 를 받은 지역 변수는 나중에 다른 값을 받아도 `self.X` 로 봅니다.
    """
    found: dict[tuple[int, str, str], None] = {}
    views: dict[str, _View] = {}
    for statement in ast.walk(function):
        for target in _assigned_targets(statement):
            attribute = _written_attribute(target)
            if attribute is not None and attribute != own_name:
                found.setdefault((statement.lineno, attribute, ast.unparse(target)))
        if isinstance(statement, (ast.Assign, ast.AnnAssign)) and statement.value is not None:
            view = _viewed_attribute(statement.value)
            if view is not None and view.attribute != own_name:
                targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
                views.update((target.id, view) for target in targets if isinstance(target, ast.Name))
    arrays_by_name = {name: view.whole and view.attribute in arrays for name, view in views.items()}
    for line, name, target in _inplace_writes(function, arrays_by_name):
        found.setdefault((line, views[name].attribute, target))
    if namespace is not None:
        for call in ast.walk(function):
            if isinstance(call, ast.Call):
                for attribute, target in _writes_through_call(call, own_name, namespace, package, views, arrays):
                    found.setdefault((call.lineno, attribute, target))
    return list(found)


def _writes_through_call(
    call: ast.Call,
    own_name: str,
    namespace: Mapping[str, Any],
    package: str | None,
    views: Mapping[str, _View],
    arrays: Collection[str],
) -> Iterator[tuple[str, str]]:
    """함수에 넘긴 다른 속성의 값을 그 함수가 고치면 `(속성, 대상의 소스)` 를 반환합니다."""
    passed: list[tuple[int | str, _View]] = []
    named = [(keyword.arg, keyword.value) for keyword in call.keywords if keyword.arg is not None]
    for position, argument in [*enumerate(call.args), *named]:
        is_view = isinstance(argument, ast.Name) and argument.id in views
        view = views[argument.id] if is_view else _viewed_attribute(argument)
        if view is not None and view.attribute != own_name:
            passed.append((position, view))
    if not passed:
        return
    function = _package_function(call, namespace, package)
    helper = _parameter_writes(function) if function is not None else None
    if helper is None:
        return
    for position, view in passed:
        if isinstance(position, int):
            parameter = helper.parameters[position] if position < len(helper.parameters) else None
        else:
            parameter = position
        for target in helper.writes.get(parameter, ()):
            # `a += 1` 처럼 매개변수에 바로 더하는 것은 배열 전체를 넘겼을 때만 원래 값을 바꿉니다.
            if target != parameter or (view.whole and view.attribute in arrays):
                yield view.attribute, f"{target} inside {ast.unparse(call.func)}(…)"
