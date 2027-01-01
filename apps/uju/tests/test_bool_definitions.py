"""bool 정의의 값은 파이썬 `bool` 입니다. 더하면 정수 0 과 1 의 합이고(참 + 참은 2) `~True` 는 -2 입니다.

numpy 의 `bool_` 은 `+` 가 논리합이고 `~` 가 논리 부정이라, 그대로 반환하면 C 엔진과 값이 달라집니다
(`uju.definitions.shape_value`). 엔진과 값이 같은지는 `test_run_matches_python.py` 가 비교합니다.
"""

from __future__ import annotations

import numpy as np

from uju import Uju


class BoolModel(Uju):
    @property
    def on(self) -> bool:
        return True

    @property
    def half_on(self) -> bool:
        return 0.5

    def alive(self, t: int) -> bool:
        return t < 5

    def half(self, t: int) -> bool:
        return 0.05 * (t + 1)

    def out(self, t: int) -> float:
        return (self.alive(t) + self.alive(t)) * 10.0 + (1.0 if self.half(t) else 0.0) + self.on + self.half_on


def test_the_python_path_returns_python_bools() -> None:
    model = BoolModel()
    assert type(model.alive(0)) is bool and type(model.on) is bool
    assert model.alive(0) + model.alive(0) == 2  # numpy 의 `bool_` 이면 논리합인 True 입니다
    assert model.half(0) is True  # bool(0.05)
    assert model.half_on is True
    assert model.out(0) == 20.0 + 1.0 + 1 + 1


def test_compute_stores_bool_definitions_as_int8_zero_or_one() -> None:
    out = BoolModel(valuation_year=2026, valuation_month=1, projection_months=6).compute()
    assert out.dtype["on"] == np.dtype(np.int8)
    assert out.dtype["alive"].base == np.dtype(np.int8)
    assert int(out["on"]) == 1
    assert out["alive"].tolist() == [1, 1, 1, 1, 1, 0]
