"""파이썬 경로(`Model.compute`, `uju inspect policy`, 보드)의 시간 규칙이 커널과 같은지 확인합니다.

축 밖의 시점(`t < 0`, `t >= 시간 배열의 길이`)을 읽으면 `IndexError` 입니다. 계산 끝(`uju_spec.calc_end`) 뒤의 시점은
커널이 계산하지 않으므로 0 입니다. 두 경로 모두 `uju.timeaxis` 의 식을 씁니다.
"""

from __future__ import annotations

from typing import Annotated

import numpy as np
import pytest

from uju import ModelSpec
from uju.core import Uju
from uju.definitions import return_value
from uju.schema import Array, Record, Shape


class _Rec(Record):
    x: float


class _EndModel(Uju):
    """역방향 정의의 계산을 `calc_end`(3)에서 끝내는 모델입니다. 배열의 끝은 11 입니다."""

    uju_spec = ModelSpec(calc_end="end_m")

    @property
    def end_m(self) -> int:
        return 3

    def in_force(self, t: int) -> float:
        if t == 0:
            return 1.0
        return self.in_force(t - 1) * 0.9

    def reserve(self, t: int) -> float:
        if t >= 11:
            return 0.0
        return (self.reserve(t + 1) + self.in_force(t)) / 1.05


class _GuardedPastModel(Uju):
    """`t <= 0` 이면 0 을 반환하고 `t - 2` 를 읽습니다. t = 1 에서 `loaded(-1)` 을 읽습니다."""

    def loaded(self, t: int) -> float:
        if t <= 0:
            return 1.0
        return self.loaded(t - 2) + 1.0


class _CappedModel(Uju):
    """배열의 길이(8)가 투영 지평선(12)보다 짧은 모델입니다."""

    uju_spec = ModelSpec(calc_end_max=8)

    def out(self, t: int) -> float:
        return float(t) + 1.0


class _KindModel(Uju):
    """계산 끝(2) 뒤의 값이 스칼라, 배열, Record 마다 0 인지 보는 모델입니다."""

    uju_spec = ModelSpec(calc_end="2")

    def s(self, t: int) -> float:
        return 1.0

    def a(self, t: int) -> Annotated[Array[float], Shape(3)]:
        return np.full(3, 1.0)

    def r(self, t: int) -> _Rec:
        record = return_value(_Rec)
        record["x"] = 1.0
        return record


def _model(model_cls: type, months: int = 12):
    return model_cls(valuation_year=2026, valuation_month=1, projection_months=months)


def test_a_negative_time_is_an_index_error_not_a_computed_value() -> None:
    """음수 시점은 계산하지 않고 `IndexError` 입니다."""
    model = _model(_GuardedPastModel)
    with pytest.raises(IndexError) as caught:
        model.loaded(1)
    message = str(caught.value)
    assert "loaded(-1)" in message
    assert "length 12" in message


def test_a_time_past_the_axis_is_an_index_error() -> None:
    """배열의 길이는 `uju_spec.calc_end_max` 입니다."""
    model = _model(_CappedModel)
    assert model.out(7) == 8.0
    with pytest.raises(IndexError) as caught:
        model.out(8)
    assert "out(8)" in str(caught.value)
    assert "length 8" in str(caught.value)


def test_reads_past_calc_end_stop_the_backward_recursion_like_the_kernel() -> None:
    """커널은 계산 끝까지만 계산하고 그 뒤의 값은 0 입니다."""
    model = _model(_EndModel)
    assert model.reserve(3) == 0.0
    # 3 부터 거꾸로 계산한 값입니다.
    expected = 0.0
    for t in (2, 1, 0):
        expected = (expected + 0.9**t) / 1.05
    assert model.reserve(0) == pytest.approx(expected)
    # 11 부터 계산했다면 값이 훨씬 큽니다
    assert model.reserve(0) < 3.0


def test_the_value_past_calc_end_is_that_kind_of_zero() -> None:
    model = _model(_KindModel)
    assert model.s(2) == 0.0
    array = model.a(2)
    assert array.shape == (3,) and not array.any()
    assert float(model.r(2)["x"]) == 0.0
    # 계산 끝까지의 값은 그대로입니다.
    assert model.s(1) == 1.0 and model.a(1).all() and float(model.r(1)["x"]) == 1.0


def test_compute_sizes_the_axis_by_the_cap_and_loops_to_calc_end() -> None:
    """`compute` 가 만드는 배열의 길이는 커널의 `TIME_AXIS` 와 같고, 계산은 계산 끝까지입니다."""
    out = _model(_EndModel).compute(["reserve"])
    assert out["reserve"].shape == (12,)  # calc_end_max 가 없으면 projection_months
    assert np.allclose(out["reserve"][3:], 0.0)
    capped = _model(_CappedModel).compute(["out"])
    assert capped["out"].shape == (8,)  # calc_end_max 가 8 이고 projection_months 는 12 입니다
