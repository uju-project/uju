"""정의 안에서 부를 수 없는 이름을 부르는 위치를 찾습니다.

모델과 uju 어디에도 없는 `self.X(…)` 와, `self.` 없이 부른 프레임워크 메서드가 대상입니다. 두 호출은 빌드를 통과해도
실행 중에 `AttributeError` 나 `NameError` 로 실패합니다.
"""

from __future__ import annotations

import ast
import difflib
from collections.abc import Collection, Mapping
from typing import Any

from ..nameorigin import framework_function_names, framework_method_names, method_call_hint
from .astscope import BUILTIN_NAMES, locally_bound_names

#: 어디에도 없는 이름을 `self.X(…)` 로 부른 위치입니다.
SELF_CALL = "self"
#: 프레임워크 메서드를 `X(…)` 로 부른 위치입니다.
BARE_CALL = "bare"
#: 분석기가 읽기를 따라갈 수 없게 `self` 를 넘긴 위치입니다(`uju.analysis.selfescape`). 이름 대신 그 식의 소스를
#: 적습니다.
SELF_ESCAPE = "self_escape"

#: :data:`SELF_ESCAPE` 위치에 붙이는 안내입니다.
SELF_ESCAPE_HINT = (
    "The analyzer cannot follow `self`, so it cannot see what this definition reads. It cannot decide whether to "
    "compute it again per policy and scenario, so it stops. Read model attributes directly as `self.Y` in the "
    "definition body, or pass values instead of `self` to helpers"
)


def wrong_calls(
    tree: ast.AST,
    start_line: int,
    missing_self_names: Collection[str],
    framework_methods: Collection[str],
    namespace: Mapping[str, Any],
) -> list[tuple[int, str, str]]:
    """정의 하나에서 부를 수 없는 호출의 `(소스 파일의 줄, 종류, 이름)` 을 줄 순서로 반환합니다.

    `missing_self_names` 는 모델 클래스 어디에도 없는 이름입니다. `self.` 없이 부른 이름은 파이썬이 `NameError` 를 내는
    경우만 셉니다. 함수의 지역 변수, 정의가 보는 전역 이름(`namespace`), 내장 이름 가운데 있으면 세지 않습니다.
    """
    resolved = {*locally_bound_names(tree), *BUILTIN_NAMES, *namespace}
    offset = max(start_line, 1) - 1
    found: set[tuple[int, str, str]] = set()
    for node in ast.walk(tree):
        match node:
            case ast.Call(func=ast.Attribute(value=ast.Name(id="self"), attr=name)) if name in missing_self_names:
                found.add((node.lineno + offset, SELF_CALL, name))
            case ast.Call(func=ast.Name(id=name)) if name in framework_methods and name not in resolved:
                found.add((node.lineno + offset, BARE_CALL, name))
    return sorted(found)


def wrong_call_text(kind: str, name: str) -> str:
    """부른 모양을 소스처럼 적습니다."""
    if kind == SELF_ESCAPE:
        return name
    return f"self.{name}(…)" if kind == SELF_CALL else f"{name}(…)"


def wrong_call_hint(kind: str, name: str, model_names: Collection[str] = ()) -> str:
    """잘못 부른 이름 하나를 어떻게 고칠지 적습니다.

    uju 함수를 `self.X(…)` 로 불렀거나 프레임워크 메서드를 `X(…)` 로 불렀으면 바른 호출을 알려 줍니다. 그 밖에는 모델과
    uju 에서 비슷한 이름을 찾아 제안합니다.
    """
    if kind == SELF_ESCAPE:
        return SELF_ESCAPE_HINT
    functions = framework_function_names()
    methods = framework_method_names()
    if kind == SELF_CALL and name in functions:
        return f"`{name}` is a function; call it as `{name}(…)` (`from uju import {name}`)"
    if kind == BARE_CALL and name in methods:
        return method_call_hint(name)
    text = "this name is in neither the model nor uju"
    close = difflib.get_close_matches(name, sorted({*model_names, *methods, *functions}), n=1)
    return f"{text}; did you mean `{close[0]}`?" if close else text
