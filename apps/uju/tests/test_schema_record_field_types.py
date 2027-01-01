"""Record 의 필드 주석이 지원하는 타입이 아니면 클래스를 만들 때 중단합니다.

`np.int16` 같은 numpy 스칼라 타입도 지원하지 않습니다. 필드의 타입은 파이썬 기본 타입이나 `uju.schema` 의 타입입니다.
"""

from typing import Annotated, ClassVar

import numpy as np
import pytest

from uju import Array, Record, Shape
from uju.spec import ModelContractError


def test_a_numpy_scalar_annotation_stops_the_class() -> None:
    with pytest.raises(ModelContractError, match=r"field CODE\(numpy\.int16\)") as caught:

        class F(Record):
            CODE: np.int16
            R: float

    message = str(caught.value)
    assert "F" in message
    assert "`np.int16` → `int`" in message


def test_an_array_without_shape_and_an_optional_stop_the_class() -> None:
    with pytest.raises(ModelContractError, match=r"field V\(.*\), W\(") as caught:

        class F(Record):
            V: Array[float]
            W: float | None

    assert "Shape" in str(caught.value)


def test_supported_field_types_and_class_vars_build_the_dtype() -> None:
    """지원하는 필드는 모두 dtype 에 들어가고, `ClassVar` 는 필드가 아니므로 건너뜁니다."""

    class Inner(Record):
        X: float

    class F(Record):
        LIMIT: ClassVar[int] = 3
        A: int
        B: float
        C: bool
        D: str
        E: bytes
        V: Annotated[Array[np.int32], Shape(2)]
        R: Inner

    assert F._field_names == ("A", "B", "C", "D", "E", "V", "R")
    rec = F()
    rec.A = 2
    assert rec.A == 2
    # 좁게 적은 원소도 C 엔진이 담는 폭입니다.
    assert rec.V.dtype == np.int64
