"""프레임워크가 쓰는 던더(`__init__` 등)를 모델이 정의하면 클래스를 만들 때 거절하는지 확인합니다.

목록은 `uju.frameworknames.FRAMEWORK_DUNDERS` 입니다. 그 밖의 던더(`__repr__` 등)는 모델이 정의할 수 있습니다.
"""

from __future__ import annotations

import pytest

from uju import Uju, frameworknames
from uju.meta import UjuMeta
from uju.spec import ModelContractError


def _define(**members) -> type:
    """멤버를 받아 모델 클래스를 만듭니다."""
    return UjuMeta("Model", (Uju,), {**members, "__module__": __name__})


def _noop(self, *args, **kwargs):
    return None


@pytest.mark.parametrize("name", sorted(frameworknames.FRAMEWORK_DUNDERS))
def test_a_framework_dunder_is_refused_at_class_creation(name: str) -> None:
    with pytest.raises(
        ModelContractError, match=rf"(?s)Special methods owned by the framework.*  - Model\.{name}\n"
    ) as caught:
        _define(**{name: _noop})
    assert "The list is `uju.frameworknames.FRAMEWORK_DUNDERS`." in str(caught.value)


def test_the_probe_shape_is_the_expected_one() -> None:
    """`__init__` 을 정의하고 `super().__init__()` 을 부르지 않는 모델입니다."""
    with pytest.raises(
        ModelContractError, match=r"Overriding `__init__` leaves the framework state \(`_table_dirs` …\) unset"
    ):

        class Model(Uju):
            def __init__(self, *args, **kwargs):
                self.extra = 1

            def in_force(self, t: int) -> float:
                return float(t)


def test_calling_super_does_not_make_it_allowed() -> None:
    """`super().__init__()` 을 불러도 거절합니다. 실행이 넘기는 인자와 맞지 않을 수 있습니다."""
    with pytest.raises(ModelContractError, match=r"Model\.__init__"):

        class Model(Uju):
            def __init__(self, product, **kwargs):
                super().__init__(**kwargs)
                self._product = product


def test_a_dunder_on_a_helper_mixin_ahead_of_uju_is_refused_too() -> None:
    """`Uju` 를 상속하지 않는 믹스인이 MRO 의 앞에서 `__init__` 을 정의해도 거절합니다."""

    class Helper:
        def __init__(self):
            self.extra = 1

    with pytest.raises(ModelContractError, match=r"Helper\.__init__"):

        class Model(Helper, Uju):
            pass


def test_model_dunders_outside_the_list_pass() -> None:
    """목록에 없는 `__repr__`, `__str__`, `__len__` 은 모델이 정의할 수 있습니다."""

    class Model(Uju):
        def __repr__(self) -> str:
            return "Model"

        def __str__(self) -> str:
            return "Model"

        def __len__(self) -> int:
            return 0

    assert repr(Model()) == "Model"


def test_the_list_is_one_place_and_object_s_own_dunders_are_not_definitions() -> None:
    """`object` 에서 물려받은 `__init__` 과 `__setattr__` 은 모델의 정의가 아닙니다. 빈 모델을 만들 수 있습니다."""
    assert {
        "__init__",
        "__new__",
        "__getattr__",
        "__getattribute__",
        "__setattr__",
        "__delattr__",
        "__init_subclass__",
    } == set(frameworknames.FRAMEWORK_DUNDERS)
    assert _define() is not None
    assert _define()() is not None


def test_a_parent_model_s_dunder_is_reported_when_the_parent_is_made_not_again() -> None:
    """던더를 정의한 클래스를 만들 때 거절합니다. 하위 클래스를 만들 때 다시 거절하지 않습니다."""
    with pytest.raises(ModelContractError):
        _define(__init__=_noop)
    parent = _define()
    assert UjuMeta("Child", (parent,), {"__module__": __name__}) is not None
