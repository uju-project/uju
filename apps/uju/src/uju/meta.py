"""모델 클래스를 만드는 메타클래스입니다. 정의에 캐시를 입히고, 모델이 지킬 규칙을 검사합니다.

반환 주석과 캐시는 `uju.definitions`, 상품별 정의는 `uju.cases`, 이름 검사는 `uju.frameworknames` 에 있습니다.
"""

import functools
import inspect
from collections.abc import Iterator, Mapping
from typing import Any

from uju.plural import counted

from .cases import CaseGroup, CaseNamespace, case_dispatcher
from .declarations import PolicyField, declared_property
from .definitions import TimeMethodCache, with_return_type
from .frameworknames import BASE_MARKER, CASES_ATTRIBUTE, validate_framework_names
from .spec import ModelContractError


def _is_time_method(value: object) -> bool:
    """`(self, t)` 함수인지 반환합니다. 시간 메서드로 다루는 것은 이 모양의 함수뿐입니다."""
    return inspect.isfunction(value) and list(inspect.signature(value).parameters) == ["self", "t"]


def _definition_functions(body: Mapping[str, Any]) -> Iterator[tuple[str, Any]]:
    """클래스 본문의 공개 정의를 `(이름, 사용자 함수)` 로 반환합니다. `@case` 묶음은 정의마다 하나입니다."""
    for name, value in body.items():
        if name.startswith("_"):
            continue
        if isinstance(value, CaseGroup):
            functions = [definition.function for definition in value.defs]
        elif isinstance(value, property):
            functions = [value.fget]
        elif _is_time_method(value):
            functions = [value]
        else:
            continue
        yield from ((name, func) for func in functions if func is not None)


def _reject_user_wrappers(class_name: str, body: Mapping[str, Any]) -> None:
    """다른 함수가 감싸거나 대신한 정의가 있으면 모델 클래스를 만들 때 중단합니다.

    C 엔진은 정의 함수의 소스를 읽어 C 코드를 만듭니다. 데코레이터가 감싼 정의는 실행되는 함수와 소스를 읽는 함수가
    달라서, 데코레이터의 효과가 파이썬 경로에만 적용됩니다. `functools.wraps` 를 쓴 래퍼는 `__wrapped__` 로 찾고, 쓰지
    않은 래퍼와 `x = floor0(x_raw)` 같은 대입은 함수 이름이 정의 이름과 다른 것으로 찾습니다.

    ``body`` 는 프레임워크가 정의를 감싸기 전의 클래스 본문입니다. 감싼 뒤에는 프레임워크의 래퍼에도 `__wrapped__` 가
    있어 구별할 수 없습니다.

    Raises:
        ModelContractError: 그런 정의가 하나라도 있으면 냅니다. 이름과 감싼 함수를 모두 적습니다.
    """
    found = []
    for name, func in _definition_functions(body):
        if inspect.unwrap(func) is not func or getattr(func, "__name__", None) != name:
            code = getattr(func, "__code__", None)
            found.append(f"{name} ← {code.co_qualname if code is not None else type(func).__name__}")
    if found:
        be = "is" if len(found) == 1 else "are"
        raise ModelContractError(
            f"{counted(len(found), 'definition', 'definitions')} of model '{class_name}' {be} wrapped or replaced by a "
            f"function the framework does not know: {', '.join(found)}. The C engine translates only the source of a "
            "definition, so the effect of a decorator is lost in the engine. Write the effect in the definition body "
            "(for example return max(0.0, …)). The decorators a definition can carry are @property, @case(…) and "
            "@case.default, and the definition is a def of that name."
        )


def _with_policy_fields(class_name: str, namespace: Mapping[str, Any]) -> dict[str, Any]:
    """계약 필드의 선언(`x = policy_field(…)`)을 프로퍼티로 바꾼 클래스 본문을 반환합니다."""
    module = namespace.get("__module__", "")
    return {
        name: declared_property(name, value, module, class_name) if isinstance(value, PolicyField) else value
        for name, value in namespace.items()
    }


def _with_caches(body: Mapping[str, Any]) -> dict[str, Any]:
    """`@case` 묶음을 디스패처로 바꾸고 공개 정의에 캐시를 입힌 클래스 본문을 반환합니다."""
    converted = dict(body)
    cases = {name: value for name, value in body.items() if isinstance(value, CaseGroup)}
    if cases:
        converted[CASES_ATTRIBUTE] = cases
        converted.update((name, case_dispatcher(group)) for name, group in cases.items())
    for name, value in converted.items():
        if name.startswith("_"):
            continue
        if isinstance(value, property) and value.fget is not None:
            converted[name] = functools.cached_property(with_return_type(value.fget))
        elif _is_time_method(value):
            converted[name] = TimeMethodCache(value)
    return converted


class UjuMeta(type):
    """모델 클래스의 공개 정의에 캐시와 반환 타입을 적용합니다.

    `@property` 는 `functools.cached_property` 가 되고 `(self, t)` 메서드는 :class:`~uju.definitions.TimeMethodCache` 가
    됩니다. 정의가 ``None`` 이나 스칼라를 반환하면 반환 주석의 모양으로 채웁니다. 반환 주석은 클래스를 만들 때 한 번만
    해석하므로 정의를 부를 때마다 드는 비용이 없습니다.
    """

    # 이 클래스의 메서드에서 `cls` 는 만들어지는 모델 클래스이므로, 메타클래스는 관례대로 `mcs` 라고 적습니다.
    @classmethod
    def __prepare__(mcs, name, bases, **kwargs):  # noqa: N804
        """클래스 본문을 `CaseNamespace` 로 받습니다. 같은 이름의 `@case` 정의가 서로를 덮지 않습니다."""
        return CaseNamespace()

    def __new__(mcs, name, bases, namespace, **kwargs):
        is_framework_base = not any(isinstance(base, mcs) for base in bases)
        if is_framework_base:
            return super().__new__(mcs, name, bases, {**namespace, BASE_MARKER: True}, **kwargs)

        body = _with_policy_fields(name, namespace)
        cls = super().__new__(mcs, name, bases, {**_with_caches(body), BASE_MARKER: False}, **kwargs)
        # 이름 검사는 완성된 클래스의 MRO 로 합니다. `Uju` 를 상속하지 않는 믹스인이 이름을 가리는 경우도 찾습니다.
        validate_framework_names(cls)
        _reject_user_wrappers(name, body)
        return cls

    def __call__(cls, *args, **kwargs):
        """프레임워크 클래스 `Uju` 의 인스턴스를 직접 만들지 못하게 합니다."""
        if getattr(cls, BASE_MARKER, False):
            raise TypeError(f"Class '{cls.__name__}' cannot be instantiated directly. Subclass it.")
        return super().__call__(*args, **kwargs)
