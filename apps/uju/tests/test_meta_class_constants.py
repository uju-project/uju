"""모델 클래스에 상수(`MAXR = 0.05`)가 있으면 클래스를 만들 때 거절하는지 확인합니다.

커널은 클래스의 상수를 읽지 못합니다. 오류는 `sizes.py` 의 모듈 상수로 옮기라고 안내합니다. 정의(프로퍼티, 시간 메서드,
메서드), 중첩 클래스, `uju_spec`, 값이 `None` 인 속성, 밑줄로 시작하는 이름은 허용합니다
(`uju.frameworknames.is_definition_member`).
"""

from __future__ import annotations

from enum import IntEnum

import numpy as np
import pytest

from uju import ModelSpec, Uju, case
from uju.meta import UjuMeta
from uju.spec import ModelContractError


def _define(**members) -> type:
    """멤버 몇을 가진 모델 클래스를 만듭니다."""
    return UjuMeta("Model", (Uju,), {**members, "__module__": __name__})


@pytest.mark.parametrize(
    ("name", "value"),
    [("MAXR", 0.05), ("LIMIT", 12), ("LABEL", "TL"), ("FLAG", True), ("RATES", (0.01, 0.02)), ("TABLE", {"A": 1.0})],
)
def test_a_class_constant_is_refused_at_class_creation(name: str, value: object) -> None:
    """수, 문자, 불리언, 튜플, dict 를 모두 거절합니다."""
    with pytest.raises(
        ModelContractError, match=rf"(?s)Public class attributes \(constants\).*Model\.{name} \[class attribute\] = "
    ) as caught:
        _define(**{name: value})
    assert "Put constants in `sizes.py` as module constants and read them as `sizes.name`." in str(caught.value)
    assert "Cannot create model class 'Model'." in str(caught.value)


@pytest.mark.parametrize(
    ("name", "value"),
    [("CALC_ORIGIN", "START"), ("CALC_END", "TERM"), ("CALC_END_MAX", 120), ("OPTIONAL_POLICY_FIELDS", ("AGE",))],
)
def test_a_class_attribute_named_after_a_spec_field_points_at_uju_spec(name: str, value: object) -> None:
    """계약 항목의 이름(`ModelSpec` 필드의 대문자)이면 `sizes.py` 가 아니라 `uju_spec` 으로 옮기라고 안내합니다.

    `sizes.py` 로 옮기면 아무도 읽지 않아 기본값으로 계산합니다. 오류 없이 다른 구간을 계산하게 됩니다.
    """
    with pytest.raises(
        ModelContractError, match=rf"Model\.{name} \[class attribute\] = .* → `ModelSpec\({name.lower()}="
    ) as caught:
        _define(**{name: value})
    message = str(caught.value)
    assert "Model contract entries are written as class attributes" in message
    assert "`uju_spec = ModelSpec(calc_origin=…)`" in message
    assert "sizes.py" not in message


def test_spec_items_and_plain_constants_get_their_own_advice() -> None:
    """`uju_spec` 의 항목과 상수가 함께 있으면 각각 안내합니다. `sizes.py` 는 상수에만 안내합니다."""
    with pytest.raises(ModelContractError) as caught:
        _define(CALC_ORIGIN="START", MAXR=0.05)
    message = str(caught.value)
    spec_part, constant_part = message.split("Public class attributes (constants)")
    assert "Model.CALC_ORIGIN" in spec_part and "Model.MAXR" not in spec_part
    assert "Model.MAXR" in constant_part and "Model.CALC_ORIGIN" not in constant_part


def test_the_probe_shape_is_the_expected_one() -> None:
    """`MAXR = 0.05` 를 시간 메서드가 `self.MAXR` 로 읽는 모델입니다."""
    with pytest.raises(ModelContractError, match=r"Model\.MAXR \[class attribute\] = 0\.05"):

        class Model(Uju):
            MAXR = 0.05

            def loaded(self, t: int) -> float:
                return min(0.1, self.MAXR) * float(t)


def test_a_constant_on_a_helper_mixin_ahead_of_uju_is_refused_too() -> None:
    """`Uju` 를 상속하지 않는 믹스인의 상수도 `self.` 로 읽을 수 있으므로 거절합니다."""

    class Helper:
        CAP = 3

    with pytest.raises(ModelContractError, match=r"Helper\.CAP \[class attribute\] = 3"):

        class Model(Helper, Uju):
            pass


class _Product(IntEnum):
    A = 1
    B = 2


def test_definitions_nested_classes_the_contract_and_empty_slots_pass() -> None:
    """정의 넷, 중첩 클래스, `uju_spec`, `SLOT = None` 은 허용합니다."""

    class Model(Uju):
        uju_spec = ModelSpec(products=_Product)
        Product = _Product  # 클래스 안의 클래스입니다
        SLOT = None  # 클래스를 만든 뒤에 정하는 속성입니다

        @property
        def premium(self) -> float:
            return 1.0

        def in_force(self, t: int) -> float:
            return float(t)

        def helper(self, k: int) -> float:
            return float(k)

        @staticmethod
        def twice(x: float) -> float:
            return 2.0 * x

        @classmethod
        def kind(cls) -> str:
            return cls.__name__

        @case(_Product.A)
        def rate(self, t: int) -> float:
            return 1.0

        @case(_Product.B)
        def rate(self, t: int) -> float:
            return 2.0

    assert Model.SLOT is None
    Model.SLOT = _Product.A  # 만든 뒤의 대입은 검사하지 않습니다
    assert Model.SLOT is _Product.A


def test_underscore_names_are_the_model_s_own_business() -> None:
    """밑줄로 시작하는 이름은 프레임워크의 이름과 겹치지 않으면 검사하지 않습니다."""
    assert _define(_cap=3, _rates=np.zeros(2)) is not None


def test_a_constant_that_also_shadows_a_framework_name_is_reported_once() -> None:
    """상수의 이름이 프레임워크의 이름과 같으면(`policy = 3`) 이름이 겹친다는 오류만 냅니다."""
    with pytest.raises(ModelContractError) as caught:
        _define(policy=3)
    message = str(caught.value)
    assert "Model.policy [class attribute] ← framework Uju.policy" in message
    assert "Public class attributes (constants)" not in message


def test_a_parent_model_s_constant_is_reported_when_the_parent_is_made_not_again() -> None:
    """상수가 있는 클래스를 만들 때 거절합니다. 하위 클래스를 만들 때 다시 거절하지 않습니다."""
    with pytest.raises(ModelContractError):
        _define(MAXR=0.05)
    parent = _define()
    assert UjuMeta("Child", (parent,), {"__module__": __name__}) is not None
