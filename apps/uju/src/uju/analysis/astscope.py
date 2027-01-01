"""정의 소스가 스스로 정의하는 이름을 찾습니다."""

from __future__ import annotations

import ast
import builtins

BUILTIN_NAMES = frozenset(vars(builtins))


def definition_node(tree: ast.Module) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    """정의 하나를 파싱한 트리에서 그 함수를 꺼냅니다. 함수가 없으면 `None` 입니다."""
    return next((node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))), None)


def parameter_names(arguments: ast.arguments) -> set[str]:
    """`*args` 와 `**kwargs` 를 포함한 매개변수의 이름입니다."""
    every = [*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs, arguments.vararg, arguments.kwarg]
    return {argument.arg for argument in every if argument is not None}


def locally_bound_names(tree: ast.AST) -> set[str]:
    """트리 안에서 정의하는 이름 전부입니다.

    매개변수, 대입, `for`, `with`, `except`, import, 안쪽 함수와 클래스, `global`, `match` 패턴을 모읍니다. 범위가 좁은
    이름도 구별하지 않고 모으므로, 이 결과로 검사하면 문제를 놓칠 수는 있어도 맞는 코드를 막지는 않습니다.
    """
    bound: set[str] = set()
    for node in ast.walk(tree):
        match node:
            case ast.Name(id=name, ctx=ast.Store() | ast.Del()):
                bound.add(name)
            case ast.FunctionDef(name=name, args=arguments) | ast.AsyncFunctionDef(name=name, args=arguments):
                bound |= {name, *parameter_names(arguments)}
            case ast.Lambda(args=arguments):
                bound |= parameter_names(arguments)
            case ast.ClassDef(name=name):
                bound.add(name)
            case ast.ExceptHandler(name=str(name)) | ast.MatchAs(name=str(name)) | ast.MatchStar(name=str(name)):
                bound.add(name)
            case ast.MatchMapping(rest=str(name)):
                bound.add(name)
            case ast.Import(names=aliases) | ast.ImportFrom(names=aliases):
                bound.update((alias.asname or alias.name).partition(".")[0] for alias in aliases)
            case ast.Global(names=names) | ast.Nonlocal(names=names):
                bound.update(names)
    return bound
