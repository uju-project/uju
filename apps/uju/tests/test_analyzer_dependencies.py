import numpy as np
import pytest

from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.modelclasses import helper_sources, helper_state_reads
from uju.core import Uju
from uju.definitions import DefinitionKind
from uju.timeaxis import Direction


class _PythonOnly:
    """`Uju` 를 상속하지 않는 믹스인입니다."""

    def python_lookup(self, *args, **kwargs) -> float:
        return 0.0


class MiniModel(Uju, _PythonOnly):
    @property
    def q(self) -> int:
        return 1

    @property
    def p(self) -> int:
        return self.q

    def b(self, t: int) -> float:
        return 0.0

    def c(self, t: int) -> float:
        return 0.0

    def d(self, t: int) -> float:
        return 0.0

    def a(self, t: int) -> float:
        # 정확히 t를 전달한 호출만 의존성으로 간주
        return self.b(t) + self.d(t + 2)

    def e(self, t: int) -> float:
        # 키워드 인자도 지원
        x = self.b(t=t)
        y = self.b(t=t - 1)
        return x + y

    def f(self, t: int) -> float:
        return self.e(t)

    def g(self, t: int) -> float:
        return self.f(t)

    def h(self, t: int) -> float:
        # t 미포함 상수 인자 호출
        return self.c(10)

    def i(self, t: int) -> float:
        # t 미포함 속성 인자 호출
        return self.c(self.q)

    @property
    def use_uju(self) -> int:
        # 헬퍼 메서드(python_lookup) 및 policy/policy_id/scenario_id 사용 여부를 기록합니다.
        _ = self.python_lookup("dummy")
        _ = self.policy
        return self.policy_id + self.scenario_id


def test_property_dependencies_collect_all_user_refs() -> None:
    analyzer = ModelAnalyzer(MiniModel)
    p = analyzer.attributes["p"]
    assert p.kind is DefinitionKind.PROPERTY
    assert set(p.dependencies) == {"q"}


def test_time_method_dependencies_exact_t_only() -> None:
    analyzer = ModelAnalyzer(MiniModel)
    a = analyzer.attributes["a"]
    assert a.kind is DefinitionKind.TIME_METHOD
    assert set(a.dependencies) == {"b"}
    assert set(a.weak_dependencies) == {"d"}
    assert a.time_direction is Direction.BACKWARD


def test_keyword_t_dependency_and_offset() -> None:
    analyzer = ModelAnalyzer(MiniModel)
    e = analyzer.attributes["e"]
    assert set(e.dependencies) == {"b"}
    assert set(e.weak_dependencies) == {"b"}
    assert e.time_direction is Direction.FORWARD


def test_backward_direction_propagates_through_dependencies() -> None:
    class PropagateModel(Uju):
        def a(self, t: int) -> float:
            # 직접 미래(t+...)를 참조하므로 BACKWARD
            return self.base(t + 1)

        def base(self, t: int) -> float:
            return 1.0

        def b(self, t: int) -> float:
            # a(t)만 사용하지만, a가 BACKWARD이면 b도 BACKWARD여야 함
            return self.a(t) * 10.0

    analyzer = ModelAnalyzer(PropagateModel)
    assert analyzer.attributes["a"].time_direction is Direction.BACKWARD
    assert analyzer.attributes["b"].time_direction is Direction.BACKWARD


def test_topological_sort_puts_what_is_read_first() -> None:
    order = ModelAnalyzer(MiniModel).topological_sort()
    assert order.index("b") < order.index("a")
    assert order.index("b") < order.index("e")


def test_upstream_include_weak_dependencies() -> None:
    analyzer = ModelAnalyzer(MiniModel)
    order = analyzer.upstream("a", include_weak=True)
    assert set(order) == {"a", "b", "d"}
    assert order.index("b") < order.index("a")
    assert order.index("d") < order.index("a")


def test_non_t_argument_calls_are_weak_dependencies() -> None:
    analyzer = ModelAnalyzer(MiniModel)

    h = analyzer.attributes["h"]
    assert set(h.dependencies) == set()
    assert set(h.weak_dependencies) == {"c"}

    i = analyzer.attributes["i"]
    # self.q 속성 참조는 일반 의존성으로 수집되고, self.c(self.q)는 약한 의존성으로 수집됩니다.
    assert set(i.dependencies) == {"q"}
    assert set(i.weak_dependencies) == {"c"}


def test_topological_sort_with_weak_cycle_does_not_raise() -> None:
    class WeakCycleModel(Uju):
        def a(self, t: int) -> float:
            return self.b(t + 1)

        def b(self, t: int) -> float:
            return self.a(t - 1)

    analyzer = ModelAnalyzer(WeakCycleModel)
    order = analyzer.topological_sort(include_weak=True)
    assert set(order) == {"a", "b"}


def test_cycle_detection() -> None:
    class CycleModel(Uju):
        def x(self, t: int) -> float:
            return self.y(t)

        def y(self, t: int) -> float:
            return self.x(t)

    with pytest.raises(ValueError):
        ModelAnalyzer(CycleModel)


def test_framework_members_and_state_reads() -> None:
    analyzer = ModelAnalyzer(MiniModel)
    info = analyzer.attributes["use_uju"]
    assert bool(info.uju_method_calls) is True
    assert bool(info.uju_property_reads) is True
    assert set(info.uju_property_reads) == {"policy", "policy_id", "scenario_id"}
    assert info.state_reads == {"policy", "policy_id", "scenario_id"}

    q = analyzer.attributes["q"]
    assert bool(q.uju_method_calls) is False
    assert bool(q.uju_property_reads) is False
    assert q.uju_property_reads == []
    assert not q.state_reads


def test_upstream_downstream() -> None:
    analyzer = ModelAnalyzer(MiniModel)

    assert analyzer.upstream("g") == ["b", "e", "f", "g"]
    assert analyzer.downstream("e") == ["e", "f", "g"]
    with pytest.raises(KeyError, match="NOPE"):
        analyzer.upstream("NOPE")


def test_downstream_supports_multiple_roots() -> None:
    analyzer = ModelAnalyzer(MiniModel)

    impacted = analyzer.downstream(["q", "e"])

    assert set(impacted) == {"q", "p", "e", "f", "g", "i"}
    assert impacted.index("q") < impacted.index("p")
    assert impacted.index("e") < impacted.index("f") < impacted.index("g")


def test_property_reading_time_method_at_constant_time_is_late_not_invalid() -> None:
    """프로퍼티도 시간 메서드를 정해진 시점에서 읽을 수 있습니다. 그 시점을 계산한 뒤의 층에서 계산합니다."""

    class LatePropertyModel(Uju):
        def b(self, t: int) -> float:
            return 0.0

        @property
        def p(self) -> float:
            return self.b(0)

    analyzer = ModelAnalyzer(LatePropertyModel)

    info = analyzer.attributes["p"]
    assert "b" not in info.dependencies
    assert "b" in info.weak_dependencies
    assert analyzer.computation_phases({"p", "b"}) == {"b": 0, "p": 1}


def test_property_must_not_depend_on_time_method_value() -> None:
    class InvalidPropertyModel(Uju):
        def b(self, t: int) -> float:
            return 0.0

        @property
        def p(self) -> float:
            return self.b

    with pytest.raises(ValueError):
        ModelAnalyzer(InvalidPropertyModel)


def test_reading_other_methods_ahead_and_behind_splits_the_layers() -> None:
    """다른 속성의 앞 시점과 뒤 시점을 모두 읽으면, 계산하는 방향과 맞지 않는 쪽을 앞의 층에서 모두 계산해 둡니다."""

    class MixedTimeModel(Uju):
        def b(self, t: int) -> float:
            return 0.0

        def c(self, t: int) -> float:
            return 0.0

        def a(self, t: int) -> float:
            return self.b(t + 1) + self.c(t - 1)

    analyzer = ModelAnalyzer(MixedTimeModel)

    assert analyzer.attributes["a"].time_direction is Direction.BACKWARD
    required = set(analyzer.upstream("a", include_weak=True))
    phase = analyzer.computation_phases(required)
    assert phase["c"] < phase["a"]
    assert phase["b"] <= phase["a"]


def test_time_method_must_not_mix_own_future_and_own_past() -> None:
    class InvalidSelfMixedModel(Uju):
        def a(self, t: int) -> float:
            return self.a(t + 1) + self.a(t - 1)

    with pytest.raises(ValueError):
        ModelAnalyzer(InvalidSelfMixedModel)


def test_own_past_keeps_forward_and_pushes_backward_dependency_earlier() -> None:
    class OwnPastModel(Uju):
        def ahead(self, t: int) -> float:
            return self.ahead(t + 1)

        def a(self, t: int) -> float:
            return self.a(t - 1) + self.ahead(t + 1)

    analyzer = ModelAnalyzer(OwnPastModel)

    assert analyzer.attributes["ahead"].time_direction is Direction.BACKWARD
    assert analyzer.attributes["a"].time_direction is Direction.FORWARD
    required = set(analyzer.upstream("a", include_weak=True))
    assert analyzer.computation_phases(required)["ahead"] < analyzer.computation_phases(required)["a"]


def test_return_annotation_required() -> None:
    class MissingReturnAnnotationModel(Uju):
        @property
        def p(self):
            return 1

    with pytest.raises(ValueError):
        ModelAnalyzer(MissingReturnAnnotationModel)


def test_topological_sort_orders_by_kind_and_time_direction() -> None:
    class OrderModel(Uju):
        @property
        def p0(self) -> int:
            return 0

        @property
        def p1(self) -> int:
            return self.p0

        def none_m(self, t: int) -> float:
            # t 참조가 없는 경우
            return 0.0

        def fwd(self, t: int) -> float:
            # t-1은 FORWARD로 분류
            return self.none_m(t - 1)

        def bwd(self, t: int) -> float:
            # t+1은 BACKWARD로 분류
            return self.none_m(t + 1)

    analyzer = ModelAnalyzer(OrderModel)
    order = analyzer.topological_sort()

    # PROPERTY -> TIME_METHOD
    assert order.index("p0") < order.index("none_m")
    assert order.index("p1") < order.index("none_m")

    # TIME_METHOD: NONE -> FORWARD -> BACKWARD
    assert order.index("none_m") < order.index("fwd")
    assert order.index("fwd") < order.index("bwd")


class _Helpers:
    """모델이 상속하지만 `Uju` 를 상속하지 않는 믹스인입니다."""

    def _field_read(self, name: str):
        return self.policy[name]

    def read_field(self, name: str):
        return self._field_read(name)

    def scenario_no(self) -> int:
        return int(self.scenario_id) + 1

    def pure_helper(self, x: float) -> float:
        return x * 2


class _HelperModel(_Helpers, Uju):
    @property
    def via_helper(self) -> float:
        return float(self.read_field("issue_age"))

    @property
    def via_helper_scenario(self) -> float:
        return float(self.scenario_no())

    @property
    def pure(self) -> float:
        return self.pure_helper(1.0)


def test_a_policy_read_inside_a_helper_is_seen() -> None:
    """헬퍼가 읽는 `self.policy` 를 놓치면 계약이 바뀌어도 앞 계약의 값을 계속 씁니다."""
    analyzer = ModelAnalyzer(_HelperModel)

    assert "policy" in analyzer.attributes["via_helper"].state_reads
    assert "scenario_id" in analyzer.attributes["via_helper_scenario"].state_reads
    assert analyzer.attributes["via_helper_scenario"].is_scenario_dependent


def test_a_pure_helper_reads_no_state() -> None:
    analyzer = ModelAnalyzer(_HelperModel)

    info = analyzer.attributes["pure"]
    assert not info.state_reads


def test_helper_state_reads_follow_the_call_chain() -> None:
    reads = helper_state_reads(helper_sources(_HelperModel))

    assert reads["_field_read"] == reads["read_field"] == {"policy"}
    assert reads["scenario_no"] == {"scenario_id"}
    assert reads["pure_helper"] == set()


def test_a_policy_change_reaches_a_read_inside_a_helper() -> None:
    analyzer = ModelAnalyzer(_HelperModel)
    roots = [name for name, info in analyzer.attributes.items() if info.state_reads & {"policy", "policy_id"}]
    invalidated = analyzer.downstream(roots)

    assert "via_helper" in invalidated
    assert "pure" not in invalidated


class _LeftAlignedDocstringModel(Uju):
    @property
    def premium(self) -> float:
        return float(self.policy["PREMIUM"])

    def doubled(self, t: int) -> float:
        """설명입니다.
        왼쪽 끝에서 시작하는 줄입니다.
        """
        return self.premium * 2.0


def test_a_docstring_line_at_the_left_edge_does_not_hide_the_dependencies() -> None:
    """의존을 놓치면 계약이 바뀌어도 앞 계약의 값을 계속 씁니다."""
    info = ModelAnalyzer(_LeftAlignedDocstringModel).attributes["doubled"]
    assert info.dependencies == ["premium"]
    assert info.is_policy_dependent

    model = _LeftAlignedDocstringModel(projection_months=1)
    values = []
    for premium in (10.0, 20.0):
        model._set_policies(np.array([(premium,)], dtype=[("PREMIUM", "f8")]))
        values.append(model.doubled(0))
    assert values == [20.0, 40.0]
