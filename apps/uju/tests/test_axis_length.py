"""시간 축의 길이와 투영 기간을 확인합니다.

배열의 길이는 모델이 선언한 상한(`uju_spec.calc_end_max`)입니다. `projection_months` 는 평가 시점부터 세는 개월 수이고,
계산은 `min(calc_end, 평가 시점 + projection_months)` 까지입니다. 축이 발행 시점에서 시작하는 모델에서는 발행한 지
오래된 계약의 평가 시점이 `projection_months` 보다 클 수 있으므로 둘을 나눕니다.

투영 기간이 만기보다 짧으면, 앞에서부터 계산하는 변수는 그 기간 안에서 전체를 계산한 값과 같습니다. 뒤에서부터 계산하는
변수(현가)는 그 기간까지의 값입니다.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from uju import ModelSpec
from uju.build.layout import BuildFacts
from uju.core import Uju
from uju.run.preflight import worker_bytes
from uju.spec import model_spec


class CappedModel(Uju):
    uju_spec = ModelSpec(calc_origin="start", calc_end="last + 6", calc_end_max=300)

    @property
    def start(self) -> float:
        return float(self.policy["START"])

    @property
    def last(self) -> float:
        return float(self.policy["LAST"])

    def out(self, t: int) -> float:
        return float(t) + self.start


class HorizonOnlyModel(Uju):
    """계산 끝(`calc_end`)은 없고 상한만 있는 모델입니다. 투영 기간만 계산을 제한합니다."""

    uju_spec = ModelSpec(calc_origin="start", calc_end_max=300)

    @property
    def start(self) -> float:
        return float(self.policy["START"])

    def out(self, t: int) -> float:
        return float(t) + self.start


class PlainModel(Uju):
    @property
    def scale(self) -> float:
        return float(self.policy["SCALE"])

    def out(self, t: int) -> float:
        return float(t) * self.scale


def test_contract_reads_the_cap_as_an_integer() -> None:
    assert model_spec(CappedModel).calc_end_max == 300
    assert model_spec(PlainModel).calc_end_max is None

    with pytest.raises(TypeError):
        ModelSpec(calc_end_max="300")  # type: ignore[arg-type]


class _Stratified(Uju):
    """프로퍼티 `p` 가 시간 메서드 `a` 를 읽으므로 계산을 두 단계로 나누는 모델입니다."""

    uju_spec = ModelSpec(calc_origin="start", calc_end="last + 6", calc_end_max=300)

    @property
    def start(self) -> float:
        return float(self.policy["START"])

    @property
    def last(self) -> float:
        return float(self.policy["LAST"])

    def a(self, t: int) -> float:
        return float(t) + self.start

    def out(self, t: int) -> float:
        return self.a(t) + self.p


class ConstantReadModel(_Stratified):
    @property
    def p(self) -> float:
        return self.a(24) * 2.0  # 상수 시점은 투영 기간 안입니다


class OriginReadModel(_Stratified):
    @property
    def p(self) -> float:
        return self.a(int(self.start)) * 2.0  # 평가 시점은 투영 기간 안입니다


class ScanningModel(_Stratified):
    @property
    def p(self) -> float:
        return self.a(int(self.last)) * 2.0  # 만기는 투영 기간 밖일 수 있습니다


def _early_stratum(script: str) -> str:
    _head, _, rest = script.partition("def compute_policy_p0")
    assert rest, "프로퍼티 p 가 a 를 읽으므로 앞 층이 있어야 합니다"
    return rest.split("\ndef ", 1)[0]


class MidStratumScanModel(Uju):
    """시간 메서드 `mid` 가 앞 단계의 `a` 를 만기 시점으로 읽습니다. 계산은 a, p·mid, q·out 의 세 단계입니다."""

    uju_spec = ModelSpec(calc_origin="start", calc_end="last + 6", calc_end_max=300)

    @property
    def start(self) -> float:
        return float(self.policy["START"])

    @property
    def last(self) -> float:
        return float(self.policy["LAST"])

    def a(self, t: int) -> float:
        return float(t) + self.start

    @property
    def p(self) -> float:
        return self.a(0)

    def mid(self, t: int) -> float:
        return self.p * self.a(int(self.last))  # 만기는 투영 기간 밖일 수 있습니다

    @property
    def q(self) -> float:
        return self.mid(0)

    def out(self, t: int) -> float:
        return self.q + float(t)


@pytest.mark.parametrize(("time_axis", "steps"), [(300, 300), (None, 10)])
def test_worker_memory_estimate_uses_the_axis_length(time_axis: int | None, steps: int) -> None:
    facts = BuildFacts(Path("main.py"), {"TIME_AXIS": time_axis, "ENGINE_STATE": {"fixed": 0, "per_step": 8}})

    assert worker_bytes({"projection_months": 10, "num_scenarios": 1, "vars": [["out", 0]]}, facts) == (
        steps * 8 + (1 + 10) * 8
    )
