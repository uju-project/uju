"""시점이 `t` 와 관계없는 읽기입니다.

상수 시점의 읽기와 정의를 실행할 때마다 하는 읽기는, 읽히는 쪽을 앞의 층에서 모두 계산해 둡니다. 가지 안에서만 하는
읽기는 같은 층에 두고 C 엔진이 실행하면서 순서를 검사합니다(`uju.compiler.plan.Plan.order_checks`).
"""

from __future__ import annotations

import ast

import pytest

from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.timereads import unconditional_calls
from uju.core import Uju


class _BackwardConstModel(Uju):
    """역방향 `nres(t)` 가 같은 루프의 역방향 `pvb`·`pvp` 를 상수 시점 0 으로 읽습니다."""

    def cf(self, t: int) -> float:
        return float(self.scenario_id + 1) * (t + 2)

    def pvb(self, t: int) -> float:
        if t >= 7:
            return self.cf(t)
        return self.cf(t) + 0.9 * self.pvb(t + 1)

    def pvp(self, t: int) -> float:
        if t >= 7:
            return 2.0 * self.cf(t)
        return 2.0 * self.cf(t) + 0.8 * self.pvp(t + 1)

    def nres(self, t: int) -> float:
        npr = self.pvb(0) / self.pvp(0)
        return self.pvb(t) - npr * self.pvp(t)


class _ForwardConstModel(Uju):
    """순방향 `pv12(t)` 가 같은 루프의 `disc` 를 상수 시점 6 으로 읽습니다."""

    def disc(self, t: int) -> float:
        if t == 0:
            return 1.0
        return self.disc(t - 1) / (1.0 + 0.01 * (self.scenario_id + 1))

    def pv12(self, t: int) -> float:
        return float(t + 1) * self.disc(6)


class _PropertyModel(Uju):
    """순방향 `ratio(t)` 가 같은 루프의 `in_force` 를 계약마다 다른 시점에서 언제나 읽습니다."""

    @property
    def dur0(self) -> int:
        return int(self.policy["DUR0"])

    def in_force(self, t: int) -> float:
        if t == 0:
            return 1.0
        return self.in_force(t - 1) * (0.9 - 0.01 * self.scenario_id)

    def ratio(self, t: int) -> float:
        return self.in_force(t) / self.in_force(self.dur0)


class _GuardedModel(Uju):
    """순방향 `pay(t)` 가 가지 안에서만 `acc` 를 계약마다 다른 시점에서 읽습니다."""

    @property
    def dur0(self) -> int:
        return int(self.policy["DUR0"])

    def age(self, t: int) -> int:
        return t

    def acc(self, t: int) -> float:
        if t == 0:
            return 1.0 + self.scenario_id
        return self.acc(t - 1) * 1.1

    def pay(self, t: int) -> float:
        if self.age(t) >= 3:
            return self.acc(self.dur0)
        return 0.0


@pytest.mark.parametrize(
    ("model_cls", "reader", "target"),
    [(_BackwardConstModel, "nres", "pvb"), (_ForwardConstModel, "pv12", "disc"), (_PropertyModel, "ratio", "in_force")],
)
def test_constant_and_unconditional_reads_put_the_target_in_an_earlier_layer(model_cls, reader, target) -> None:
    analyzer = ModelAnalyzer(model_cls)
    required = analyzer.upstream(reader, include_weak=True)
    phases = analyzer.computation_phases(required)
    assert phases[target] < phases[reader]
    assert analyzer.same_step_conflicts(required) == []


def test_unconditional_calls_skip_branches_loops_and_reads_after_an_early_exit() -> None:
    tree = ast.parse(
        "def f(self, t):\n"
        "    a = self.A(1)\n"
        "    b = self.B(2) if t else self.C(3)\n"
        "    c = self.D(4) and self.E(5)\n"
        "    for i in range(3):\n"
        "        self.F(i)\n"
        "    if t == 0:\n"
        "        return self.G(0)\n"
        "    return self.H(6)\n"
    )
    names = {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and id(node) in unconditional_calls(tree)
    }
    assert names == {"A", "D"}


def test_the_check_gate_says_the_kernel_checks_the_order_at_run_time(capsys) -> None:
    from uju.cli.check import times

    assert times.report_same_step_reads(ModelAnalyzer(_GuardedModel), ["pay"]) is True
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert "[warning] pay reads acc(self.dur0): layer 0" in text
    assert "the kernel checks this order at run time and leaves a policy that breaks it as [failed]" in text
