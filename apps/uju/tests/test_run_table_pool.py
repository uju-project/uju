"""실행이 여는 표 풀을 확인합니다. 풀은 표의 내용이 같으면 하나이고, 내용이 바뀌면 새로 만듭니다.

`uju run` 을 별도 프로세스로 실행합니다(`modelfolder.py`).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from modelfolder import WorkFolder, write_work_folder

from uju.cacheroot import POOL_DIR

pytestmark = pytest.mark.slow

SIZES = "from uju.lanes import lane_axis\n\nSCENARIO_LANES = lane_axis()\n"


# =============================================================================
# 풀을 여는 시점
# =============================================================================

TWO_TABLES_MODEL = f'''"""계약마다 다른 표를 준비 단계에서 읽는 모델입니다."""
from typing import Annotated

from uju import Array, Shape, Uju, return_value


class Model(Uju):
    @property
    def rate(self) -> float:
        return self.table_lookup(self.policy_field("TBL", default=""), "X", "v")

    @property
    def ref(self) -> Annotated[Array[int], Shape(5)]:
        out = return_value()
        self.grid_ref(out, "CURVES", "KRW")
        return out

    @property
    def cell(self) -> float:
        return self.grid_cell(self.ref, 0, {2026 * 12 + 1})

    def v(self, t: int) -> float:
        return self.rate + self.cell
'''


def test_runs_with_different_first_policies_share_one_pool(tmp_path) -> None:
    """풀의 다이제스트에는 문자열의 사전도 들어갑니다. 계약을 계산하기 전에 열어야 실행마다 같은 풀입니다."""
    curves = pd.DataFrame({"SCENARIO": [1], "CCY": ["KRW"], "202601": [0.5]})
    folder = write_work_folder(
        tmp_path,
        TWO_TABLES_MODEL,
        vars={"v": [0]},
        policies={"P": {"TBL": ["RA", "RB"]}},
        tables={
            "CURVES": curves.set_index(["SCENARIO", "CCY"]),
            "RA": pd.DataFrame({"KEY": ["X", "ONLY_IN_A"], "V": [1.0, 9.0]}).set_index("KEY"),
            "RB": pd.DataFrame({"KEY": ["X", "ONLY_IN_B"], "V": [2.0, 9.0]}).set_index("KEY"),
        },
    )
    folder.uju("run", "--policies", "0:1", "--out", str(tmp_path / "first"))
    folder.uju("run", "--policies", "1:2", "--out", str(tmp_path / "second"))
    assert folder.output("by_policy", out="first")["v"].tolist() == [1.5]
    assert folder.output("by_policy", out="second")["v"].tolist() == [2.5]
    pools = [path.name for path in (folder.cache / POOL_DIR).iterdir() if path.is_dir()]
    assert len(pools) == 1, pools


# =============================================================================
# 표를 고친 뒤의 실행
# =============================================================================

RATES_MODEL = {
    "__init__.py": '''"""가정표의 사망률과 시나리오 격자의 이율을 읽는 모델입니다."""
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
    def qx(self) -> float:
        return self.table_lookup("rates", self.prod, self.sex, "QX")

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

    def claim_cf(self, t: int) -> float:
        return 1000.0 * self.mortality(t) * self.in_force(t)

    def disc(self, t: int) -> float:
        if t == 0:
            return 1.0
        return self.disc(t - 1) / (1.0 + self.interest_rate(t - 1) / 12.0)
''',
    "sizes.py": SIZES,
}


def _scenario_grid() -> pd.DataFrame:
    """행이 (SIM, CCY), 컬럼이 YYYYMM 인 시나리오 격자입니다. 시나리오, 월, 통화마다 이율이 다릅니다."""
    rows = {}
    for sim in (1, 2, 3):
        for offset, ccy in enumerate(("KRW", "USD")):
            months = np.arange(24)
            rates = 0.02 + 0.004 * sim + 0.0002 * months + 0.001 * np.sin(0.7 * months + sim) + 0.01 * offset
            rows[(sim, ccy)] = rates.round(10)
    columns = [f"{2025 + index // 12}{index % 12 + 1:02d}" for index in range(24)]
    index = pd.MultiIndex.from_tuples(rows, names=["SIM", "CCY"])
    return pd.DataFrame(list(rows.values()), index=index, columns=columns)


def _edit(folder: WorkFolder, name: str, row: tuple, columns: list[str], change: float) -> None:
    """표의 셀을 고쳐 다시 저장합니다. 파일의 크기는 그대로입니다."""
    path = folder.root / "tables" / f"{name}.parquet"
    before = path.stat().st_size
    frame = pd.read_parquet(path)
    for column in columns:
        frame.loc[row, column] = round(frame.loc[row, column] + change, 10)
    frame.to_parquet(path)
    assert path.stat().st_size == before


def test_a_run_reads_the_edited_tables(tmp_path) -> None:
    """최솟값이나 최댓값이 아닌 셀을 고치면 parquet 의 통계와 파일 크기가 그대로입니다. 그래도 고친 값을 읽습니다.

    격자는 파이썬 경로도 풀을 읽으므로, 실행과 같은 캐시와 빈 캐시에서 한 번씩 계산해 비교합니다.
    """
    rates = pd.DataFrame(
        {"PROD": ["A", "A", "B", "B"], "SEX": ["M", "F", "M", "F"], "QX": [0.0012, 0.0009, 0.0021, 0.0015]}
    )
    folder = write_work_folder(
        tmp_path,
        RATES_MODEL,
        vars={"claim_cf": [0, 3], "disc": [3, 6]},
        policies={"P": {"PROD": ["A", "B", "A", "B"], "SEX": ["M", "F", "F", "M"], "AGE": [30, 45, 60, 25]}},
        tables={"rates": rates.set_index(["PROD", "SEX"]), "CURVES": _scenario_grid()},
        num_scenarios=3,
    )
    folder.uju("run", "--out", str(tmp_path / "before"))
    _edit(folder, "rates", ("A", "M"), ["QX"], 0.0001)
    _edit(folder, "CURVES", (2, "KRW"), ["202602", "202603", "202604"], 0.0001)
    folder.uju("run", "--out", str(tmp_path / "after"))

    shared = folder.matches_python(scenarios=3, out="after")
    fresh = folder.python_values(scenarios=3, cache=tmp_path / "fresh-cache")
    np.testing.assert_array_equal(shared, fresh)

    # 가정표를 고치면 claim_cf 의 모든 시나리오가 바뀌고, 격자를 고치면 disc 의 시나리오 2(행 1)만 바뀝니다.
    before, after = folder.output("by_scenario", out="before"), folder.output("by_scenario", out="after")
    assert (after["claim_cf"] != before["claim_cf"]).all()
    assert (after["disc(6)"] != before["disc(6)"]).tolist() == [False, True, False]
