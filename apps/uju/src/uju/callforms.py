"""모델 소스의 호출이 무엇을 부르는지 AST 로 알아봅니다.

정의를 실행하는 쪽과 분석기가 같은 함수를 쓰므로 한 호출을 서로 다르게 읽지 않습니다. 이름이 uju 의 것인지는
`uju.nameorigin` 이 판단합니다.
"""

from __future__ import annotations

import ast
from collections.abc import Collection, Mapping
from typing import Any

from .nameorigin import is_framework_name

#: 정의가 반환할 값을 만드는 함수의 이름입니다.
RETURN_VALUE = "return_value"
#: 앞 시점의 Record 를 이번 시점의 반환값으로 옮기는 함수의 이름입니다.
CARRY_INTO = "carry_into"

#: 인자가 없는 호출입니다. 배열을 반환하는 정의가 씁니다.
RETURN_VALUE_CALL = "return_value()"
#: 인자가 Record 클래스 하나가 아닌 호출입니다.
RETURN_VALUE_OTHER = "return_value(…)"


def _record_name(expr: ast.expr) -> str | None:
    """`X` 나 `records.X` 에서 마지막 이름을 꺼냅니다. `self.X` 는 모델 속성이므로 `None` 입니다."""
    match expr:
        case ast.Name(id=name):
            return name
        case ast.Attribute(value=ast.Name(id=owner), attr=name) if owner != "self":
            return name
    return None


def return_slot_call(
    call: ast.Call,
    record_types: Collection[str],
    namespace: Mapping[str, Any] | None,
) -> str | None:
    """uju 의 `return_value(…)` 호출이 무엇을 만드는지 봅니다. 다른 호출이면 `None` 입니다.

    인자가 없으면 :data:`RETURN_VALUE_CALL`, 인자가 `record_types` 의 클래스 하나면 그 이름, 그 밖에는
    :data:`RETURN_VALUE_OTHER` 를 반환합니다.
    """
    func = call.func
    if not (isinstance(func, ast.Name) and func.id == RETURN_VALUE and is_framework_name(namespace, RETURN_VALUE)):
        return None
    if not call.args and not call.keywords:
        return RETURN_VALUE_CALL
    if len(call.args) == 1 and not call.keywords:
        made = _record_name(call.args[0])
        if made in record_types:
            return made
    return RETURN_VALUE_OTHER


def record_construction(call: ast.Call, record_types: Collection[str]) -> str | None:
    """`records.X(…)` 처럼 `record_types` 의 클래스를 생성하는 호출이면 그 이름을 반환합니다."""
    made = _record_name(call.func)
    return made if made in record_types else None


def time_call_argument(call: ast.Call) -> ast.expr | None:
    """시간 메서드 호출의 시점 인자를 꺼냅니다. `self.X(t - 1)` 과 `self.X(t=t - 1)` 을 모두 읽습니다."""
    if call.args:
        return call.args[0]
    return next((keyword.value for keyword in call.keywords if keyword.arg == "t"), None)


def bare_self_names(node: ast.AST) -> list[ast.Name]:
    """`helper(self)` 처럼 속성을 읽지 않고 `self` 자체를 쓰는 위치를 모읍니다."""
    bases = {id(sub.value) for sub in ast.walk(node) if isinstance(sub, ast.Attribute)}
    return [sub for sub in ast.walk(node) if isinstance(sub, ast.Name) and sub.id == "self" and id(sub) not in bases]
