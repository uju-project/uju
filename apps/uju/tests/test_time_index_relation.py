"""시점 식과 `t` 의 차이로 앞 시점인지 뒤 시점인지 정합니다(`uju.analysis.timeindex.TimeIndexScope`).

언제나 뒤이면 뒤 시점, 언제나 앞이면 앞 시점입니다. 알 수 없으면 두 쪽 모두로 보고, 읽히는 정의를 앞의 층에서
계산합니다. 자기 자신을 읽는 시점의 방향을 알 수 없으면 분석을 중단합니다.
"""

from __future__ import annotations

import ast
import math

import pytest

from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.timeindex import TimeIndexScope
from uju.cli.check import times
from uju.core import Uju
from uju.timeaxis import Direction

INF = math.inf
MONTHS = 36


def _relation(body: str) -> tuple[float, float]:
    """`body` 의 마지막 `self.x(…)` 읽기에서 `시점 - t` 의 범위를 구합니다."""
    source = "def r(self, t):\n" + "\n".join(f"    {line}" for line in body.splitlines())
    tree = ast.parse(source)
    scope = TimeIndexScope(tree)
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "x"
    ]
    return scope.relation(calls[-1].args[0], calls[-1])


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("return self.x(12 * (t // 12 + 1))", (1, 12)),
        ("return self.x(t - t % 12 + 12)", (1, 12)),
        ("return self.x(max(t, 5))", (0, 5)),
        ("return self.x(max(t - 12, 0))", (-12, 0)),
        ("return self.x(t - t % 12)", (-11, 0)),
        ("return self.x(2 * t)", (0, INF)),
        ("return self.x(t - -1)", (1, 1)),
        ("return self.x(min(t + 1, 23))", (-INF, 1)),
        ("return self.x(t + self.k)", (-INF, INF)),
        ("return self.x(self.dur(t) + 1)", (-INF, INF)),
        ("nxt = t + 1\nreturn self.x(nxt)", (1, 1)),
        ("nxt = t + 1\nif nxt > 5:\n    nxt = self.N\nreturn self.x(nxt)", (-INF, INF)),
        ("x = t\nx += 1\nreturn self.x(x)", (-INF, INF)),
        ("for s in range(t + 1, 30):\n    y = self.x(s)", (1, 29)),
        ("for k in range(max(t - 11, 0), t + 1):\n    y = self.x(k)", (-11, 0)),
        ("for s in range(t, 0, -1):\n    y = self.x(s)", (-INF, 0)),
        ("return sum(self.x(s) for s in range(t, 40))", (0, 39)),
        ("return self.x(self.k)", (-INF, INF)),
        ("if t == 0:\n    return 0.0\nreturn self.x(1)", (-INF, 0)),
        ("if t >= 12:\n    return self.x(12)\nreturn 0.0", (-INF, 0)),
        ("return self.x(1) if t > 0 else 0.0", (-INF, 0)),
        ("if t >= self.k:\n    return self.x(int(self.k))\nreturn 0.0", (-INF, 0)),
        ("if t < self.k:\n    return 0.0\nreturn self.x(self.k)", (-INF, 0)),
    ],
)
def test_the_offset_of_an_index_from_t(body: str, expected: tuple[float, float]) -> None:
    assert _relation(body) == expected


def test_only_names_that_come_from_t_depend_on_it() -> None:
    tree = ast.parse("def r(self, t):\n    k = 12\n    nxt = t + 1\n    for s in range(0, 12):\n        pass\n")
    scope = TimeIndexScope(tree)
    assert scope.depends_on_t(ast.parse("nxt", mode="eval").body)
    assert not scope.depends_on_t(ast.parse("k", mode="eval").body)
    assert not scope.depends_on_t(ast.parse("s", mode="eval").body)
    assert not scope.depends_on_t(ast.parse("self.k", mode="eval").body)


# =============================================================================
# 시점을 읽는 모델들
# =============================================================================


class _Base(Uju):
    """시나리오마다 값이 다른 순방향 정의와 현금흐름입니다."""

    def in_force(self, t: int) -> float:
        if t == 0:
            return 1.0
        return self.in_force(t - 1) * (0.99 - 0.002 * self.scenario_id)

    def cf(self, t: int) -> float:
        return (self.scenario_id + 1) * (t + 1) * 0.5 + self.in_force(t)

    def sv(self, t: int) -> float:
        return 100.0 * self.in_force(t)


class _AnniversaryModel(_Base):
    """다음 계약해당일의 해약환급금을 읽습니다(`12 * (t // 12 + 1)`)."""

    def out(self, t: int) -> float:
        return self.sv(min(12 * (t // 12 + 1), 35)) * 0.5


class _FloorModel(_Base):
    """최솟값이 있는 시점을 읽습니다(`max(t, 5)`)."""

    def out(self, t: int) -> float:
        return self.sv(max(t, 5)) * 0.5


class _ForwardSumModel(_Base):
    """뒤 시점의 현금흐름을 반복문으로 더합니다(`for s in range(t + 1, …)`)."""

    def out(self, t: int) -> float:
        total = 0.0
        for s in range(t + 1, 36):
            total += self.cf(s)
        return total


class _AliasModel(_Base):
    """지역 이름으로 다음 달을 읽습니다(`nxt = t + 1`). 마지막에는 프로퍼티의 값을 대입합니다."""

    @property
    def last(self) -> int:
        return 35

    def out(self, t: int) -> float:
        nxt = t + 1
        if t >= self.last:
            nxt = self.last
        return self.in_force(nxt) * 7.0


class _AliasRecursionModel(_Base):
    """지역 이름으로 자기 다음 달을 읽는 역방향 정의입니다."""

    def out(self, t: int) -> float:
        net = self.cf(t)
        if t >= 35:
            return net
        nxt = t + 1
        return net + self.out(nxt) / 1.01


class _AnniversaryRecursionModel(_Base):
    """다음 계약해당일의 자기 값을 읽는 역방향 정의입니다."""

    def out(self, t: int) -> float:
        if 12 * (t // 12 + 1) >= 36:
            return self.cf(t)
        return self.cf(t) + self.out(12 * (t // 12 + 1)) / 1.01


class _UnknownSelfReadModel(Uju):
    """`t` 의 앞인지 뒤인지 알 수 없는 시점으로 자기 자신을 읽습니다.

    어느 방향으로 계산해도 아직 계산하지 않은 값을 읽을 수 있습니다.
    """

    @property
    def k(self) -> int:
        return 3

    def out(self, t: int) -> float:
        if t >= 30:
            return 1.0
        return self.out(t + self.k) + 1.0


class _WaitingTargetModel(Uju):
    """`r` 은 앞뒤를 알 수 없는 시점의 `x` 를 읽고 `x` 는 `r(t)` 를 읽습니다. 층을 나눌 수 없습니다."""

    def dur(self, t: int) -> int:
        return t // 2

    def x(self, t: int) -> float:
        return float(t) + self.r(t)

    def r(self, t: int) -> float:
        if t == 0:
            return 0.0
        return self.x(self.dur(t))

    def out(self, t: int) -> float:
        return self.x(t)


def _phases(model_cls: type) -> dict[str, int]:
    analyzer = ModelAnalyzer(model_cls)
    return analyzer.computation_phases(set(analyzer.upstream("out", include_weak=True)))


@pytest.mark.parametrize(
    ("model_cls", "target"),
    [(_AnniversaryModel, "sv"), (_FloorModel, "sv"), (_ForwardSumModel, "cf"), (_AliasModel, "in_force")],
)
def test_a_read_that_may_be_ahead_of_t_moves_the_target_to_an_earlier_stratum(model_cls, target) -> None:
    """순방향 `out` 이 `t` 보다 뒤인 값을 읽을 수 있으므로, 읽히는 정의를 앞의 층에서 모두 계산합니다."""
    info = ModelAnalyzer(model_cls).attributes["out"]
    assert target in info.future_dependencies
    assert info.time_direction is Direction.FORWARD
    phases = _phases(model_cls)
    assert phases[target] < phases["out"]


@pytest.mark.parametrize("model_cls", [_AliasRecursionModel, _AnniversaryRecursionModel])
def test_a_self_read_always_ahead_of_t_is_a_backward_recursion(model_cls) -> None:
    info = ModelAnalyzer(model_cls).attributes["out"]
    assert info.time_direction is Direction.BACKWARD
    assert not info.requires_forward and not info.time_ref_conflict


def test_a_self_read_of_unknown_sign_is_rejected() -> None:
    with pytest.raises(ValueError, match="a form that shows its direction"):
        ModelAnalyzer(_UnknownSelfReadModel)


def test_a_target_that_waits_for_the_reader_names_the_pair() -> None:
    with pytest.raises(ValueError, match="r ← x"):
        _phases(_WaitingTargetModel)


# =============================================================================
# `uju check` 의 같은 층 점검
# =============================================================================


class _ConstantAheadModel(_Base):
    """상수 시점을 읽습니다. 읽히는 정의가 앞의 층에 있어 같은 층의 읽기가 아닙니다(`test_time_order_reads`)."""

    def out(self, t: int) -> float:
        return self.sv(t) + self.sv(12)


def test_the_check_gate_does_not_pass_a_read_that_moved_to_an_earlier_stratum(capsys) -> None:
    """`max(t, 5)` 로 읽는 정의는 앞의 층에 있으므로 같은 층의 읽기로 적지 않습니다."""
    assert times.report_same_step_reads(ModelAnalyzer(_FloorModel), ["out"]) is True
    captured = capsys.readouterr()
    assert "the target comes first" not in captured.out + captured.err
    assert "no call reads" in captured.out + captured.err


def test_the_check_gate_drops_a_constant_index_that_moved_to_an_earlier_stratum(capsys) -> None:
    assert times.report_same_step_reads(ModelAnalyzer(_ConstantAheadModel), ["out"]) is True
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert "sv(12)" not in text
    assert "no call reads" in text
