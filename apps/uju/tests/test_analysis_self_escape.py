"""`self` 를 다른 함수나 변수에 넘기는 정의에서도 분석기가 읽는 값을 모두 찾습니다(`uju.analysis.selfescape`).

`term_of(self)` 안에서 `self.term` 을 읽는 것을 놓치면, 계약이 바뀌어도 이전 계약의 값을 계속 씁니다. 찾을 수 없으면
분석을 중단합니다.
"""

from __future__ import annotations

import math

import pytest

from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.findings import GateError
from uju.analysis.wrongcalls import SELF_ESCAPE_HINT
from uju.build.contract import span_problems
from uju.core import Uju
from uju.spec import ModelSpec


def term_of(m):
    return m.policy_field("TERM", default=0)


def first_rate(m):
    return m.interest_rate(0)


def rate_at(m, t):
    return m.interest_rate(t) * 1.0


def scenario_of(m):
    return m.scenario_id * 0.001


def nested_term(model):
    return term_of(model) + 0.0


class _HelperMixin:
    """`Uju` 를 상속하지 않는 도우미 클래스입니다. 메서드가 모델의 속성을 읽습니다."""

    @property
    def hage(self) -> float:
        return self.age * 1.0

    def lane_rate(self, t):
        return self.interest_rate(t) * 100.0


class _EscapeModel(Uju, _HelperMixin):
    @property
    def term(self) -> int:
        return self.policy_field("TERM", default=0)

    @property
    def age(self) -> int:
        return self.policy_field("AGE", default=0)

    def interest_rate(self, t: int) -> float:
        return 0.01 * self.scenario_id + 0.0 * t

    def scaled(self, k: float) -> float:
        return self.term * k

    @property
    def via_helper(self) -> float:
        return term_of(self) * 2.0

    @property
    def via_nested(self) -> float:
        return nested_term(model=self)

    @property
    def via_getattr(self) -> float:
        return getattr(self, "term") * 2.0  # noqa: B009  (문자열로 읽는 getattr 이 이 테스트의 대상입니다)

    @property
    def via_alias(self) -> float:
        m = self
        return m.term * 2.0

    @property
    def via_method(self) -> float:
        return self.scaled(2.0)

    @property
    def via_mixin(self) -> float:
        return self.hage * 2.0

    @property
    def scen_helper(self) -> float:
        return first_rate(self)

    @property
    def scen_helper_id(self) -> float:
        return scenario_of(self)

    @property
    def scen_getattr(self) -> float:
        return getattr(self, "scenario_id") * 0.001  # noqa: B009

    @property
    def scen_mixin(self) -> float:
        return self.lane_rate(0)

    def scen_time(self, t: int) -> float:
        return rate_at(self, t) * 100.0 + t

    @property
    def plain(self) -> float:
        return 3.0

    def out(self, t: int) -> float:
        return self.via_helper + t


@pytest.fixture(scope="module")
def analyzer() -> ModelAnalyzer:
    return ModelAnalyzer(_EscapeModel)


@pytest.mark.parametrize(
    "name, reads",
    [
        ("via_helper", set()),
        ("via_nested", set()),
        ("via_getattr", {"term"}),
        ("via_alias", {"term"}),
        ("via_method", {"term"}),
        ("via_mixin", {"age"}),
    ],
)
def test_policy_reads_behind_self_escapes_make_the_definition_policy_dependent(analyzer, name, reads) -> None:
    info = analyzer.attributes[name]
    assert info.is_policy_dependent, f"{name} 이 계약 의존으로 판정되지 않았습니다"
    assert reads <= set(info.dependencies)
    assert not info.is_scenario_dependent
    assert not info.wrong_calls


@pytest.mark.parametrize("name", ["scen_helper", "scen_helper_id", "scen_getattr", "scen_mixin", "scen_time"])
def test_scenario_reads_behind_self_escapes_make_the_definition_scenario_dependent(analyzer, name) -> None:
    info = analyzer.attributes[name]
    assert info.is_scenario_dependent, f"{name} 이 시나리오 의존으로 판정되지 않았습니다"


def test_calls_inside_a_followed_body_are_weak_and_ordered(analyzer) -> None:
    """도우미의 `t` 는 이름만 같을 뿐 정의의 `t` 인지 알 수 없습니다. 모든 시점을 읽을 수 있다고 봅니다."""
    info = analyzer.attributes["scen_time"]
    assert "interest_rate" in info.weak_dependencies
    assert info.same_step_reads == [("interest_rate", "t", -math.inf, math.inf)]


def test_a_definition_without_escapes_is_untouched(analyzer) -> None:
    info = analyzer.attributes["plain"]
    assert not info.is_policy_dependent and not info.dependencies


class _CalcEndEscapeModel(Uju):
    """계산 끝 프로퍼티가 `getattr(self, "scenario_id")` 로 시나리오를 읽습니다."""

    uju_spec = ModelSpec(calc_end="end_m", calc_end_max=24)

    @property
    def end_m(self) -> int:
        return 12 if getattr(self, "scenario_id") == 0 else 6  # noqa: B009

    def pvx(self, t: int) -> float:
        return 1.0 + t


def test_a_scenario_dependent_calc_end_behind_getattr_is_refused() -> None:
    problems = span_problems(_CalcEndEscapeModel, [ModelAnalyzer(_CalcEndEscapeModel)])
    assert [problem.spec_field for problem in problems] == ["calc_end"]
    assert "depends on the scenario" in problems[0].message


class _OpaqueModel(Uju):
    @property
    def term(self) -> int:
        return self.policy_field("TERM", default=0)

    @property
    def dyn(self) -> float:
        name = "term"
        return getattr(self, name) * 2.0

    @property
    def boxed(self) -> float:
        return len([self]) * 1.0


def test_an_escape_the_analyzer_cannot_follow_stops_the_analysis() -> None:
    with pytest.raises(GateError) as caught:
        ModelAnalyzer(_OpaqueModel)
    fields = [found.fields for found in caught.value.findings]
    assert {(item["attribute"], item["form"]) for item in fields} == {
        ("dyn", "getattr(self, name)"),
        ("boxed", "[self]"),
    }
    assert {item["hint"] for item in fields} == {SELF_ESCAPE_HINT}
