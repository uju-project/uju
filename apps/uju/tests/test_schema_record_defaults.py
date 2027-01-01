"""Record 의 필드에 기본값이 있으면 클래스를 만들 때 거절하는지 확인합니다. 필드와 이름이 같은 속성도 거절합니다.

필드의 값은 언제나 0 에서 시작합니다. 기본값을 허용하면 `rec.A` 가 클래스의 속성을 읽어 `rec["A"]` 나 커널과 값이
다릅니다.
"""

from typing import Annotated

import numpy as np
import pytest

from uju import Array, Record, Shape, carry_into
from uju.spec import ModelContractError


def test_a_number_default_stops_the_class() -> None:
    with pytest.raises(TypeError, match="default") as caught:

        class St(Record):
            A: float = 5.0
            B: float

    # CLI 가 traceback 없이 `[failed]` 한 줄로 출력하는 오류입니다(`uju.cli.output.EXPECTED_ERRORS`).
    assert isinstance(caught.value, ModelContractError)
    message = str(caught.value)
    assert "St" in message and "field A." in message
    assert "rec.A = 5.0" in message


def test_a_zero_default_stops_the_class_too() -> None:
    """기본값이 0 이어도 거절합니다. `carry_into` 가 `rec.A` 에 더한 값을 옮기지 못합니다."""
    with pytest.raises(TypeError, match="field A."):

        class St(Record):
            A: float = 0.0


def test_text_and_array_defaults_stop_the_class() -> None:
    with pytest.raises(TypeError, match="field NAME, V. "):

        class St(Record):
            NAME: str = "X"
            V: Annotated[Array[float], Shape(3)] = np.ones(3)


def test_a_child_cannot_shadow_a_parent_field() -> None:
    class Parent(Record):
        A: float

    with pytest.raises(TypeError, match="Child has a default or an attribute of the same name for field A"):

        class Child(Parent):
            A: float = 1.0


def test_a_method_named_like_a_field_stops_the_class() -> None:
    with pytest.raises(TypeError, match="field A."):

        class St(Record):
            A: float

            def A(self):
                return 1.0


def test_a_record_without_defaults_keeps_one_store_per_field() -> None:
    """기본값이 없으면 `rec.A`, `rec["A"]`, `to_numpy`, `carry_into` 가 같은 값을 읽습니다."""

    class St(Record):
        A: float
        B: float

    rec = St()
    assert rec.A == 0.0
    rec.A = 7.0
    assert rec["A"] == rec.to_numpy()["A"] == 7.0
    assert "A" not in getattr(rec, "__dict__", {})
    target = St()
    carry_into(target, rec)
    assert target.A == target["A"] == 7.0
