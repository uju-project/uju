"""파이썬 경로로 긴 투영을 읽어도 `RecursionError` 가 나지 않습니다.

시간 메서드가 `self.x(t - 1)` 로 앞 시점을 부르므로 `m.x(1499)` 는 1,500 단을 재귀합니다. 파이썬의 기본 한계는 1,000
입니다. 한 시점이 쓰는 프레임의 수는 모델마다 달라 투영 길이로 계산할 수 없습니다. 그래서 `Uju` 를 만들 때 한계를
`PYTHON_PATH_RECURSION_LIMIT` 이상으로 올립니다. 그래도 한계에 닿으면 사용자가 부른 변수와 시점, `compute()` 안내를
예외의 메모에 적습니다.
"""

from __future__ import annotations

import sys

import pytest

from uju import ModelSpec, Uju
from uju.core import PYTHON_PATH_RECURSION_LIMIT


class Model(Uju):
    def x(self, t: int) -> float:
        if t == 0:
            return 0.0
        return self.x(t - 1) + 1.0


class CappedModel(Uju):
    """`projection_months` 없이도 `calc_end_max` 까지 읽는 모델입니다."""

    uju_spec = ModelSpec(calc_end_max=2400)

    def x(self, t: int) -> float:
        if t == 0:
            return 0.0
        return self.x(t - 1) + 1.0


class CycleModel(Uju):
    """메서드 셋을 거쳐 앞 시점을 읽는 모델입니다. 한 시점이 쓰는 프레임이 직접 재귀의 세 배입니다."""

    uju_spec = ModelSpec(calc_end_max=5000)

    def x(self, t: int) -> float:
        if t == 0:
            return 0.0
        return self.y(t) + 1.0

    def y(self, t: int) -> float:
        return self.z(t)

    def z(self, t: int) -> float:
        return self.x(t - 1)


@pytest.fixture()
def default_limit():
    """파이썬의 기본 한계에서 시작합니다. 앞선 테스트가 올린 한계가 남지 않습니다."""
    limit = sys.getrecursionlimit()
    sys.setrecursionlimit(1000)
    yield 1000
    sys.setrecursionlimit(max(limit, sys.getrecursionlimit()))


def test_a_long_projection_can_be_read_at_its_far_end(default_limit) -> None:
    model = Model(valuation_year=2026, valuation_month=1, projection_months=1500)

    assert sys.getrecursionlimit() == PYTHON_PATH_RECURSION_LIMIT
    assert model.x(1499) == 1499.0


def test_the_limit_does_not_depend_on_projection_months(default_limit) -> None:
    """`projection_months` 를 주지 않아도 `calc_end_max` 끝까지 읽습니다."""
    model = CappedModel(valuation_year=2026, valuation_month=1)

    assert model.x(2399) == 2399.0


def test_an_indirect_cycle_is_covered(default_limit) -> None:
    model = CycleModel(valuation_year=2026, valuation_month=1)

    assert model.x(4999) == 4999.0


def test_the_limit_is_never_lowered(default_limit) -> None:
    sys.setrecursionlimit(PYTHON_PATH_RECURSION_LIMIT + 1)

    Model(valuation_year=2026, valuation_month=1, projection_months=12)

    assert sys.getrecursionlimit() == PYTHON_PATH_RECURSION_LIMIT + 1


def test_a_recursion_error_names_the_outer_call_and_points_to_compute(default_limit) -> None:
    """한계에 닿으면 예외 메모에 사용자가 호출한 변수와 시점이 적힙니다. 가장 깊은 시점이 아닙니다."""
    model = CycleModel(valuation_year=2026, valuation_month=1)
    sys.setrecursionlimit(1000)

    with pytest.raises(RecursionError) as info:
        model.x(3000)

    notes = [note for note in getattr(info.value, "__notes__", []) if note.startswith("[uju] ")]
    assert len(notes) == 1
    assert notes[0].startswith("[uju] The Python-path recursion of x(3000) reached the limit 1000.")
    assert "compute(['x'])" in notes[0]
    # 메모를 붙이는 동안 새 예외를 만들지 않습니다. 한계에 닿은 프레임에는 여유가 없습니다.
    assert info.value.__context__ is None
