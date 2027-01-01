"""여러 테스트가 함께 쓰는 정기보험 모델과 그 입력입니다.

모델은 계약의 필드, 요율표, 시나리오 표, 순방향 정의, 역방향 정의를 모두 씁니다. :data:`VARIANTS` 는 이 모델에 정의를
더한 것입니다.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from pathlib import Path

import pandas as pd
from modelfolder import WorkFolder, write_work_folder

SOURCE = '''"""정기보험의 현금흐름과 준비금을 계산하는 모델입니다."""

from typing import Annotated

from uju import Array, Shape, Uju, return_value


class Model(Uju):
    @property
    def prod(self) -> str:
        return self.policy_field("PROD", default="")

    @property
    def sex(self) -> str:
        return self.policy_field("SEX", default="")

    @property
    def age(self) -> int:
        return self.policy_field("AGE", default=0)

    @property
    def term(self) -> int:
        return self.policy_field("TERM", default=0)

    @property
    def premium(self) -> float:
        return self.policy_field("PREMIUM", default=0.0)

    @property
    def qx(self) -> float:
        return self.table_lookup("rates", self.prod, self.sex, "QX")

    @property
    def load(self) -> float:
        return self.table_lookup("rates", self.prod, self.sex, "LOAD")

    @property
    def scen_ref(self) -> Annotated[Array[int], Shape(5)]:
        out = return_value()
        self.grid_ref(out, "CURVES", "KRW")
        return out

    def interest_rate(self, t: int) -> float:
        month = self.valuation_year * 12 + self.valuation_month + t
        return self.grid_cell(self.scen_ref, self.scenario_id, month)

    def mortality(self, t: int) -> float:
        return min(1.0, self.qx * (1.0 + 0.03 * (self.age - 40 + t // 12)))

    def in_force(self, t: int) -> float:
        if t == 0:
            return 1.0
        return self.in_force(t - 1) * (1.0 - self.mortality(t - 1))

    def disc(self, t: int) -> float:
        if t == 0:
            return 1.0
        return self.disc(t - 1) / (1.0 + self.interest_rate(t - 1) / 12.0)

    def premium_cf(self, t: int) -> float:
        if t < self.term:
            return self.premium * (1.0 - self.load) * self.in_force(t)
        return 0.0

    def claim_cf(self, t: int) -> float:
        if t < self.term:
            return 1000.0 * self.mortality(t) * self.in_force(t)
        return 0.0

    def pv_premium(self, t: int) -> float:
        return self.premium_cf(t) * self.disc(t)

    def reserve(self, t: int) -> float:
        net = self.claim_cf(t) - self.premium_cf(t)
        if t >= self.projection_months - 1:
            return net
        return net + self.reserve(t + 1) / (1.0 + self.interest_rate(t) / 12.0)
'''

#: 정수가 int64 를 넘칩니다. 해석기도 int64 로 계산하므로 엔진과 값이 같습니다.
INT_OVERFLOW = (
    SOURCE
    + """
    def big(self, t: int) -> int:
        return 3 ** (self.term + 20)

    def wrapped(self, t: int) -> float:
        return float(self.big(t) % 997) * self.in_force(t)
"""
)

#: 커널이 읽는 Record 에 길이가 시나리오 수인 배열이 있습니다. 그 뒤의 필드(`SCALE`)는 시나리오 수에 따라 위치가
#: 달라집니다.
SCENARIO_RECORD = (
    """from typing import Annotated

from uju import Array, Record, Shape, lane_axis

S = lane_axis()


class Fan(Record):
    RATE: Annotated[Array[float], Shape(S, 2)]
    SCALE: float


"""
    + SOURCE
    + """
    @property
    def fan(self) -> Fan:
        out = return_value(Fan)
        for s in range(S):
            out.RATE[s, 0] = self.qx * (s + 1)
            out.RATE[s, 1] = self.load + 0.01 * s
        out.SCALE = self.premium / 100.0
        return out

    def fan_cf(self, t: int) -> float:
        return self.fan.RATE[self.scenario_id, t % 2] * self.fan.SCALE * self.in_force(t)
"""
)

#: 시간 메서드가 `t` 에 새 값을 대입합니다. 분석과 빌드가 거절합니다.
TIME_REASSIGNED = (
    SOURCE
    + """
    def lagged(self, t: int) -> float:
        if t == 0:
            return 0.0
        t = t - 1
        return self.in_force(t)
"""
)

#: 모델 문법에 없는 함수를 부르는 정의가 있습니다. 그것을 읽지 않는 정의는 계산할 수 있습니다.
UNKNOWN_FUNCTION = (
    """import math

import numpy as np

FACTORS = {"A": 1.1, "B": 0.9}


def factor(prod):
    return FACTORS.get(prod, 1.0)


"""
    + SOURCE
    + """
    def summed(self, t: int) -> float:
        return math.fsum([self.premium, 1.0]) * self.in_force(t)

    def noise(self, t: int) -> float:
        return np.random.random() + self.in_force(t)

    def loaded(self, t: int) -> float:
        return factor(self.prod) * self.in_force(t)

    def loaded_pv(self, t: int) -> float:
        if t >= self.projection_months - 1:
            return self.loaded(t)
        return self.loaded(t) + self.loaded_pv(t + 1) / (1.0 + self.interest_rate(t) / 12.0)
"""
)

VARIANTS: Mapping[str, str] = {
    "term": SOURCE,
    "int_overflow": INT_OVERFLOW,
    "scenario_record": SCENARIO_RECORD,
    "time_reassigned": TIME_REASSIGNED,
    "unknown_function": UNKNOWN_FUNCTION,
}

POLICIES = {
    "PROD": ["A", "B", "A", "B"],
    "SEX": ["M", "F", "F", "M"],
    "AGE": [30, 45, 60, 25],
    "TERM": [12, 18, 24, 36],
    "PREMIUM": [100.0, 250.5, 80.25, 333.3],
}
RATES = pd.DataFrame(
    {"QX": [0.0012, 0.0009, 0.0021, 0.0015], "LOAD": [0.05, 0.04, 0.08, 0.06]},
    index=pd.MultiIndex.from_product([["A", "B"], ["M", "F"]], names=["PROD", "SEX"]),
)
#: 시나리오 표의 시나리오 수입니다. 엔진은 시나리오를 8개씩 함께 계산하므로, 그보다 많고 배수가 아닌 수입니다.
SCENARIOS = 11


def _curves() -> pd.DataFrame:
    """시나리오 표입니다. 2025년 1월부터의 이율이 시나리오, 통화, 월마다 다릅니다."""
    months = pd.period_range("2025-01", periods=60, freq="M").strftime("%Y%m")
    index = pd.MultiIndex.from_product([range(1, SCENARIOS + 1), ["KRW", "USD"]], names=["SIM", "CCY"])
    rows = [
        [
            0.02 + 0.004 * sim + 0.01 * (ccy == "USD") + 0.0002 * i + 0.001 * math.sin(0.7 * i + sim)
            for i in range(len(months))
        ]
        for sim, ccy in index
    ]
    return pd.DataFrame(rows, index=index, columns=months)


def term_folder(
    root: Path, source: str = SOURCE, *, vars: Mapping[str, Sequence[int]] | None = None, **config: object
) -> WorkFolder:
    """정기보험 모델의 작업 폴더를 만듭니다. ``config`` 는 :meth:`modelfolder.WorkFolder.configure` 의 인자입니다."""
    return write_work_folder(
        root,
        source,
        vars=vars or {"reserve": [0]},
        policies={"P": POLICIES},
        tables={"rates": RATES, "CURVES": _curves()},
        **{"projection_months": 24, **config},
    )
