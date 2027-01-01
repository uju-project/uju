import numpy as np

from uju.core import Uju


class CacheModel(Uju):
    @property
    def p(self) -> int:
        return int(self.policy["X"])

    @property
    def q(self) -> int:
        return self.p + 1

    @property
    def r(self) -> int:
        return 999

    @property
    def s(self) -> int:
        return self.scenario_id + 5

    @property
    def w(self) -> int:
        return self.s + 1

    @property
    def u(self) -> int:
        return self.policy_id + 100

    @property
    def v(self) -> int:
        return (self.run_id or 0) + 7

    @property
    def x(self) -> int:
        # 값은 중요하지 않습니다. `global_table_name` 을 읽기만 하면 됩니다.
        return 1 if self.global_table_name is None else 2

    def tm(self, t: int) -> int:
        return self.p + t


def _model() -> CacheModel:
    """계약 둘이 있는 모델입니다. `__init__` 은 프레임워크의 것이므로 만든 뒤에 계약을 넣습니다."""
    m = CacheModel(valuation_year=2025, valuation_month=12)
    m._policies = np.array([(10,), (20,)], dtype=[("X", "i4")])
    return m


def test_policy_id_change_clears_policy_dependent_attribute_caches() -> None:
    m = _model()

    _ = m.q
    _ = m.r
    _ = m.w
    _ = m.u
    _ = m.tm(0)

    assert "p" in m.__dict__
    assert "q" in m.__dict__
    assert "r" in m.__dict__
    assert "s" in m.__dict__
    assert "w" in m.__dict__
    assert "u" in m.__dict__
    assert hasattr(m, "_cache_tm")

    m.policy_id = 1

    # 계약을 읽는 정의와 그것을 읽는 정의만 지웁니다.
    assert "p" not in m.__dict__
    assert "q" not in m.__dict__
    # 시간 메서드의 캐시는 dict 를 바꾸지 않고 비웁니다. `TimeMethodCache` 가 바운드 메서드와 함께 그 dict 를
    # 참조합니다.
    assert m.__dict__.get("_cache_tm") == {}
    assert m.tm(0) == 20  # 앞 계약의 10 이 아니라

    # `policy_id` 를 직접 읽는 정의도 지웁니다.
    assert "u" not in m.__dict__

    # 계약과 무관한 정의는 남습니다.
    assert "r" in m.__dict__
    assert "s" in m.__dict__
    assert "w" in m.__dict__


def test_run_id_change_clears_run_id_dependent_attribute_caches() -> None:
    m = _model()

    _ = m.v
    assert "v" in m.__dict__

    m.run_id = 3

    assert "v" not in m.__dict__


def test_global_table_name_change_clears_global_table_name_dependent_attribute_caches() -> None:
    m = _model()

    _ = m.x
    assert "x" in m.__dict__

    m.global_table_name = "global"

    assert "x" not in m.__dict__


def test_scenario_id_change_clears_scenario_dependent_attribute_caches() -> None:
    m = _model()

    _ = m.q
    _ = m.w

    assert "p" in m.__dict__
    assert "q" in m.__dict__
    assert "s" in m.__dict__
    assert "w" in m.__dict__

    m.scenario_id = 3

    # 시나리오를 읽는 정의와 그것을 읽는 정의만 지웁니다.
    assert "s" not in m.__dict__
    assert "w" not in m.__dict__

    # 계약만 읽는 정의는 남습니다.
    assert "p" in m.__dict__
    assert "q" in m.__dict__
