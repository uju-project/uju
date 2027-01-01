"""정의를 프레임워크가 모르는 함수로 감싸면 모델 클래스를 만들 때 중단합니다(`uju.meta._reject_user_wrappers`).

커널은 정의의 소스로 만듭니다. 데코레이터로 감싼 정의는 파이썬이 실행하는 함수와 소스를 읽는 함수가 달라 두 경로의 값이
달라집니다. `functools.wraps` 가 없는 래퍼와 `x = floor0(X_RAW)` 도 거절합니다.
"""

from __future__ import annotations

import functools
from enum import StrEnum

import pytest

from uju import ModelSpec, Uju, case
from uju.spec import ModelContractError


def floor0(f):
    @functools.wraps(f)
    def w(self, t):
        return max(0.0, f(self, t))

    return w


def floor0p(f):
    @functools.wraps(f)
    def w(self):
        return max(0.0, f(self))

    return w


def bare_floor0(f):
    """`functools.wraps` 가 없는 래퍼입니다. 주석은 직접 붙였습니다."""

    def w(self, t: int) -> float:
        return max(0.0, f(self, t))

    return w


def logged(f):
    @functools.wraps(f)
    def w(self, *args):
        return f(self, *args)

    return w


class Product(StrEnum):
    A = "A"
    B = "B"


def test_a_wrapped_time_method_stops_the_class() -> None:
    with pytest.raises(TypeError, match="a function the framework does not know") as caught:

        class Model(Uju):
            @floor0
            def x(self, t: int) -> float:
                return 1.0 - t

    assert isinstance(caught.value, ModelContractError)
    message = str(caught.value)
    assert "x ← floor0.<locals>.w" in message
    assert "@property, @case(…) and @case.default" in message


def test_a_wrapped_property_getter_stops_the_class() -> None:
    with pytest.raises(TypeError, match="netp ← floor0p.<locals>.w"):

        class Model(Uju):
            @property
            @floor0p
            def netp(self) -> float:
                return -1.0


def test_a_wrapped_case_definition_stops_the_class() -> None:
    with pytest.raises(TypeError, match="x ← floor0.<locals>.w"):

        class Model(Uju):
            uju_spec = ModelSpec(products=Product)

            @case(Product.A)
            @floor0
            def x(self, t: int) -> float:
                return 1.0 - t

            @case(Product.B)
            def x(self, t: int) -> float:
                return 2.0


def test_a_wrapper_without_wraps_and_an_assigned_wrapper_stop_the_class() -> None:
    """`functools.wraps` 가 없으면 함수 이름이 정의 이름과 달라 알아봅니다."""
    with pytest.raises(TypeError, match="2 definitions") as caught:

        class Model(Uju):
            @bare_floor0
            def x(self, t: int) -> float:
                return 1.0 - t

            def y_raw(self, t: int) -> float:
                return 1.0 - t

            y = floor0(y_raw)

    message = str(caught.value)
    assert "x ← bare_floor0.<locals>.w" in message
    assert "y ← floor0.<locals>.w" in message


def test_framework_decorators_and_helper_methods_are_allowed() -> None:
    """`@property`, `@case(…)`, `@case.default` 와 정의가 아닌 메서드의 데코레이터는 쓸 수 있습니다."""

    class Model(Uju):
        uju_spec = ModelSpec(products=Product)

        @property
        def p(self) -> float:
            return 1.0

        @case(Product.A)
        @property
        def q(self) -> float:
            return 2.0

        @case.default
        @property
        def q(self) -> float:
            return 3.0

        @case(Product.A)
        def x(self, t: int) -> float:
            return self.p * t

        @case.default
        def x(self, t: int) -> float:
            return self.q * t

        def y(self, t: int) -> float:
            return self._helper(t) + self.scaled(t, 2.0)

        @logged
        def _helper(self, t):
            return float(t)

        @logged
        def scaled(self, t, factor):
            return t * factor

    # 정의가 아닌 메서드의 래퍼는 메타클래스가 바꾸지 않습니다.
    assert Model.scaled.__wrapped__.__name__ == "scaled"
