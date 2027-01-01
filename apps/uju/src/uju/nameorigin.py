"""모델 소스의 이름이 uju 가 제공하는 이름인지 판정합니다.

분석기와 IR 은 `return_value(…)` 같은 호출을 특별하게 다룹니다. 이름만 비교하면 모델이 같은 이름으로 만든 함수도 uju 의
것으로 읽어, 파이썬은 모델의 함수를 실행하고 C 엔진은 uju 의 동작을 합니다. 그래서 그 이름이 가리키는 객체가 uju 의
객체와 같은지 봅니다. 이름은 파이썬이 실행할 때와 같은 곳(닫힌 변수, 모듈 전역)에서 찾습니다.
"""

from __future__ import annotations

import inspect
from collections import ChainMap
from collections.abc import Mapping
from contextlib import suppress
from typing import Any

import uju


# =============================================================================
# uju 가 제공하는 이름
# =============================================================================
def framework_object(name: str) -> Any:
    """`from uju import <name>` 으로 얻는 객체입니다. 없는 이름이면 `None` 입니다."""
    if name == "__version__" or name not in uju.__all__:
        return None
    return getattr(uju, name)


def framework_public_names() -> frozenset[str]:
    """모델이 다른 뜻으로 쓸 수 없는 이름입니다. `uju.__all__` 에서 `__version__` 을 뺐습니다."""
    return frozenset(uju.__all__) - {"__version__"}


def framework_function_names() -> frozenset[str]:
    """`uju.__all__` 의 이름 가운데 함수입니다."""
    return frozenset(
        name
        for name in framework_public_names()
        if callable(framework_object(name)) and not isinstance(framework_object(name), type)
    )


def framework_method_names() -> frozenset[str]:
    """`self.<이름>(…)` 으로 부르는 `Uju` 와 그 부모 클래스의 공개 메서드입니다."""
    from .core import framework_classes  # pandas 를 임포트합니다.

    return frozenset(
        name
        for klass in framework_classes()
        for name, raw in vars(klass).items()
        if not name.startswith("_") and (isinstance(raw, (staticmethod, classmethod)) or inspect.isfunction(raw))
    )


def method_call_hint(name: str) -> str:
    return f"`{name}` is a method; call it as `self.{name}(…)`"


# =============================================================================
# 이름을 찾는 곳
# =============================================================================
def is_framework_name(namespace: Mapping[str, Any] | None, name: str) -> bool:
    """`namespace` 에서 `name` 이 uju 가 제공하는 객체를 가리키는지 봅니다.

    `namespace` 가 `None` 이면 어디서 정의한 코드인지 모르는 AST 이므로 이름만 비교합니다.
    """
    expected = framework_object(name)
    return expected is not None and (namespace is None or namespace.get(name) is expected)


def function_namespace(func: Any) -> Mapping[str, Any]:
    """함수 소스의 이름을 찾는 곳입니다.

    닫힌 변수를 먼저 보고 그다음 모듈 전역을 봅니다. 함수가 아니면 비어 있습니다.
    """
    target = _unwrapped(func)
    module_globals = getattr(target, "__globals__", None)
    if module_globals is None:
        return {}
    closure = _closure(target)
    return ChainMap(closure, module_globals) if closure else module_globals


def _unwrapped(definition: Any) -> Any:
    """프로퍼티, 캐시, 데코레이터 안의 원래 함수입니다."""
    while True:
        for attribute in ("__wrapped__", "fget", "func"):
            if (inner := getattr(definition, attribute, None)) is not None:
                definition = inner
                break
        else:
            return definition


def _closure(function: Any) -> dict[str, Any]:
    """함수가 닫은 변수입니다. 아직 값이 없는 변수는 뺍니다."""
    closure: dict[str, Any] = {}
    for name, cell in zip(function.__code__.co_freevars, function.__closure__ or ()):
        with suppress(ValueError):
            closure[name] = cell.cell_contents
    return closure


def in_package(module: str, package: str) -> bool:
    """모듈 이름이 `package` 자신이거나 그 안의 모듈인지 봅니다."""
    return module == package or module.startswith(package + ".")
