"""빌드가 저장한 사실로 캐시를 지우는지 확인합니다.

`uju.analysis.facts.runtime_facts` 의 결과가 `Model._uju_runtime_facts` 에 있으면 `uju.core` 는 정적 분석기를 만들지
않습니다. 큰 모델에서는 분석에 수 초가 걸립니다. 저장한 사실로 지우는 캐시는 분석기로 지우는 캐시와 같아야 합니다.
"""

import numpy as np

from uju import ModelSpec
from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.facts import runtime_facts
from uju.core import Uju


class Model(Uju):
    uju_spec = ModelSpec(carry_across_policies=("from_policy",))

    @property
    def from_run(self) -> float:
        return float(self.run_id or 0) * 2.0

    @property
    def downstream_of_run(self) -> float:
        return self.from_run + 1.0

    @property
    def from_scenario(self) -> float:
        return float(self.scenario_id) + 10.0

    @property
    def from_policy(self) -> float:
        return self.policy_field("AGE", default=0.0) * 1.0

    def by_time(self, t: int) -> float:
        return self.from_run * t

    def rid(self, t: int) -> float:
        return float(self.run_id or 0)

    @property
    def via_weak(self) -> float:
        # 시간 메서드를 상수 시점으로 읽으면 약한 의존입니다. `run_id` 를 약한 의존으로만 읽습니다.
        return float(self.rid(0)) * 3.0

    @property
    def unrelated(self) -> float:
        return float(self.valuation_year)


def _facts():
    return runtime_facts(ModelAnalyzer(Model))


def test_facts_match_the_analyzer() -> None:
    """저장한 사실의 각 목록이 분석기로 만든 목록과 같습니다."""
    analyzer = ModelAnalyzer(Model)
    facts = _facts()

    attributes = analyzer.attributes
    assert set(facts["properties"]) == {n for n, i in attributes.items() if i.kind.name == "PROPERTY"}
    assert set(facts["time_methods"]) == {n for n, i in attributes.items() if i.kind.name != "PROPERTY"}
    assert set(facts["policy_dependent"]) == {
        n for n, i in attributes.items() if getattr(i, "is_policy_dependent", False)
    }
    assert set(facts["scenario_dependent"]) == {
        n for n, i in attributes.items() if getattr(i, "is_scenario_dependent", False)
    }


def _stamped_model() -> Uju:
    """생성한 main.py 처럼 사실을 저장한 하위 클래스의 인스턴스입니다."""
    stamped = type("Stamped", (Model,), {})
    stamped._uju_runtime_facts = runtime_facts(ModelAnalyzer(Model))
    model = stamped(
        valuation_year=2026,
        valuation_month=1,
        projection_months=12,
    )
    model._policies = np.array([(30.0,), (40.0,)], dtype=[("AGE", "f8")])
    return model


def _seal_analyzer(model, monkeypatch) -> None:
    """분석기를 만들면 실패하게 합니다."""

    def boom(self):
        raise AssertionError("실행 경로가 분석기를 세웠습니다")

    monkeypatch.setattr(type(model), "_get_static_analyzer", boom)


def test_invalidation_runs_without_the_analyzer(monkeypatch) -> None:
    model = _stamped_model()
    model.run_id = 1
    _seal_analyzer(model, monkeypatch)

    assert model.from_run == 2.0
    assert model.downstream_of_run == 3.0
    assert model.by_time(3) == 6.0

    model.run_id = 2  # 저장한 사실로 캐시를 지웁니다
    assert model.from_run == 4.0
    assert model.downstream_of_run == 5.0
    assert model.by_time(3) == 12.0


def test_changing_the_run_id_clears_every_user_cache(monkeypatch) -> None:
    """`run_id` 를 바꾸면 모델의 모든 캐시를 지웁니다. 약한 의존으로만 읽는 `via_weak` 도 다시 계산합니다."""
    model = _stamped_model()
    model.run_id = 1
    _seal_analyzer(model, monkeypatch)

    assert model.via_weak == 3.0
    assert model.unrelated == 2026.0
    model.run_id = 2
    assert "unrelated" not in model.__dict__
    assert model.via_weak == 6.0


def test_scenario_invalidation_runs_without_the_analyzer(monkeypatch) -> None:
    model = _stamped_model()
    model.run_id = 1
    _seal_analyzer(model, monkeypatch)

    model.scenario_id = 0
    assert model.from_scenario == 10.0
    model.scenario_id = 3
    assert model.from_scenario == 13.0


def test_inverted_clear_walks_the_cached_side(monkeypatch) -> None:
    """지울 이름이 저장된 값보다 많으면 저장된 값을 기준으로 확인합니다. 결과는 같습니다."""
    model = _stamped_model()
    model.run_id = 1
    _seal_analyzer(model, monkeypatch)

    assert model.from_run == 2.0  # 캐시를 채웁니다
    assert model.by_time(3) == 6.0
    # 인스턴스의 `__dict__` 보다 이름이 많은 경우입니다.
    names = {"from_run", "by_time"} | {f"PAD_{i}" for i in range(64)}
    assert len(model.__dict__) < len(names)
    model._clear_user_attribute_caches(names)

    model._run_id = 2  # setter 무효화 없이 값만 바꿔
    assert model.from_run == 4.0  # 캐시가 지워졌음을 확인합니다
    assert model.by_time(3) == 12.0


def test_carry_columns_match_without_the_analyzer(monkeypatch) -> None:
    """계약 사이의 재사용에 쓰는 컬럼이 저장한 사실과 분석기에서 같습니다."""
    model = _stamped_model()
    model.run_id = 1
    with_analyzer = model._carry_columns("from_policy")

    fresh = _stamped_model()
    fresh.run_id = 1
    _seal_analyzer(fresh, monkeypatch)
    assert fresh._carry_columns("from_policy") == with_analyzer == ("AGE",)


# =============================================================================
# 계약의 필드
# =============================================================================


class PolicyReadModel(Uju):
    """계약의 필드를 `self.policy_field` 로만 읽는 모델입니다. `self.policy` 를 직접 쓰지 않습니다."""

    @property
    def age(self) -> float:
        return self.policy_field("AGE", default=0.0)

    @property
    def age_next(self) -> float:
        return self.age + 1.0

    def age_after(self, t: int) -> float:
        return self.age + t


def _policy_model(model_cls: type) -> Uju:
    model = model_cls(valuation_year=2026, valuation_month=1, projection_months=12)
    model._policies = np.array([(30.0,), (40.0,)], dtype=[("AGE", "f8")])
    return model


def test_a_policy_field_read_is_policy_dependent() -> None:
    analyzer = ModelAnalyzer(PolicyReadModel)

    assert "policy" in analyzer.attributes["age"].state_reads
    assert analyzer.attributes["age"].policy_fields.names == {"AGE"}
    dependent = {name for name, info in analyzer.attributes.items() if info.is_policy_dependent}
    assert {"age", "age_next", "age_after"} <= dependent
    assert {"age", "age_next", "age_after"} <= set(runtime_facts(analyzer)["policy_dependent"])


def test_changing_the_policy_clears_policy_field_reads() -> None:
    """계약을 바꾸면 `policy_field` 로 읽은 값도 다시 계산합니다."""
    model = _policy_model(PolicyReadModel)

    model.policy_id = 0
    assert (model.age, model.age_next, model.age_after(2)) == (30.0, 31.0, 32.0)
    model.policy_id = 1
    assert (model.age, model.age_next, model.age_after(2)) == (40.0, 41.0, 42.0)


def test_changing_the_policy_clears_policy_field_reads_without_the_analyzer(monkeypatch) -> None:
    """빌드가 저장한 사실을 써도 같습니다."""
    stamped = type("StampedPolicyRead", (PolicyReadModel,), {})
    stamped._uju_runtime_facts = runtime_facts(ModelAnalyzer(PolicyReadModel))
    model = _policy_model(stamped)
    _seal_analyzer(model, monkeypatch)

    model.policy_id = 0
    assert (model.age_next, model.age_after(2)) == (31.0, 32.0)
    model.policy_id = 1
    assert (model.age_next, model.age_after(2)) == (41.0, 42.0)
