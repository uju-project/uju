"""같은 층의 시간 메서드를 `t` 와 같을 수 있는 시점에서 읽는 정의입니다.

`x(int(self.k))` 는 `t` 가 `k` 인 시점에서 같은 시점을 읽으므로 `x` 를 먼저 계산해야 합니다. 그 순서가 `t` 로 읽는
의존과 순환을 이루면 순서를 정할 수 없고 `uju check` 가 알려 줍니다.
"""

from __future__ import annotations

import numpy as np
import pytest

from uju.analysis.analyzer import ModelAnalyzer
from uju.cli.check import times
from uju.core import Uju

MONTHS = 6
NUM_SCENARIOS = 2
k = 3


class _SameStepModel(Uju):
    """`a_read` 가 `x` 보다 이름이 앞서므로, 순서 제약이 없으면 먼저 계산됩니다."""

    @property
    def k(self) -> int:
        return int(self.policy["K"])

    def b_seed(self, t: int) -> float:
        seed = float(self.scenario_id + 1) * (t + 1)
        if t == 0:
            return seed
        return seed + 0.5 * self.x(t - 1)

    def x(self, t: int) -> float:
        return self.b_seed(t) + 1.0

    def a_read(self, t: int) -> float:
        if t >= self.k:
            return self.x(int(self.k))
        return 0.0

    def out(self, t: int) -> float:
        return self.a_read(t)


class _CycleModel(Uju):
    """`x(t)` 가 `a_read(t)` 를 읽고 `a_read(t)` 는 `x(int(self.k))` 를 읽습니다."""

    @property
    def k(self) -> int:
        return 1

    def x(self, t: int) -> float:
        return float(t) + self.a_read(t)

    def a_read(self, t: int) -> float:
        if t > self.k:
            return self.x(int(self.k))
        return 0.0

    def out(self, t: int) -> float:
        return self.x(t)


class _AffineModel(Uju):
    """`t - 1` 은 `t` 와 같을 수 없지만 `max(t - 12, 0)` 은 `t` 가 0 일 때 같습니다."""

    def x(self, t: int) -> float:
        return float(t)

    def y(self, t: int) -> float:
        return self.x(t) + self.x(t - 1) + self.x(int(t - 2)) + self.x(max(t - 12, 0))

    def out(self, t: int) -> float:
        return self.y(t)


def _python_lanes(model_cls, months: int = MONTHS) -> list[float]:
    model = model_cls()
    model._set_policies(np.array([(k,)], dtype=[("K", "i4")]))
    values = []
    for scenario_id in range(NUM_SCENARIOS):
        model.scenario_id = scenario_id
        model._clear_caches("scenario_id")
        values.append(float(model.out(k)))
    return values


def test_the_target_is_computed_before_the_reader() -> None:
    analyzer = ModelAnalyzer(_SameStepModel)
    reads = analyzer.same_step_reads()
    assert [(r.reader, r.target, r.index, r.ordered) for r in reads] == [("a_read", "x", "int(self.k)", True)]
    order = analyzer.computation_order("out")
    assert order.index("x") < order.index("a_read")


def test_a_cyclic_read_stays_unordered_without_breaking_the_sort() -> None:
    analyzer = ModelAnalyzer(_CycleModel)
    reads = analyzer.same_step_reads()
    assert [(r.reader, r.target, r.ordered) for r in reads] == [("a_read", "x", False)]
    order = analyzer.topological_sort(include_weak=True)
    assert order.index("a_read") < order.index("x")
    conflicts = analyzer.same_step_conflicts({"k", "x", "a_read", "out"})
    assert [(read.reader, read.ordered, index) for read, index in conflicts] == [("a_read", False, 0)]


class _IntOfTimeModel(Uju):
    """`a_read` 는 `x` 를 지금 시점에서 읽지만 `t` 를 그대로 적지 않습니다."""

    def x(self, t: int) -> float:
        return float(t)

    def a_read(self, t: int) -> float:
        return self.x(int(t))


def test_int_of_t_is_a_same_step_read() -> None:
    analyzer = ModelAnalyzer(_IntOfTimeModel)
    assert analyzer.attributes["a_read"].same_step_reads == [("x", "int(t)", 0, 0)]
    order = analyzer.topological_sort(include_weak=True)
    assert order.index("x") < order.index("a_read")


def test_an_index_that_cannot_equal_t_is_not_a_same_step_read() -> None:
    reads = ModelAnalyzer(_AffineModel).same_step_reads()
    assert [(r.reader, r.target, r.index, r.ordered) for r in reads] == [("y", "x", "max(t - 12, 0)", True)]


@pytest.mark.parametrize(
    ("model_cls", "ok", "tag"),
    [
        (_SameStepModel, True, "[ok] a_read reads x(int(self.k)): layer 0, the target comes first"),
        (_CycleModel, False, "[error] a_read reads x(int(self.k)): layer 0"),
        (_AffineModel, True, "[ok] y reads x(max(t - 12, 0)): layer 0, the target comes first"),
    ],
)
def test_the_check_gate_lists_reads_and_fails_only_on_unresolved(model_cls, ok, tag, capsys) -> None:
    assert times.report_same_step_reads(ModelAnalyzer(model_cls), ["out"]) is ok
    captured = capsys.readouterr()
    assert tag in captured.out + captured.err
