"""`uju run` 의 값이 파이썬 경로와 같은지, 값이 어긋나기 쉬운 모델들로 확인합니다.

모델마다 작업 폴더를 만들고 `uju run` 을 별도 프로세스로 실행합니다(`modelfolder.py`).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from modelfolder import json_document, write_work_folder

from uju.run import aggregate

pytestmark = pytest.mark.slow


# =============================================================================
# 시간 축과 계산 순서
# =============================================================================

BACKWARD_MODEL = '''"""실행의 값 다섯을 읽고, 투영 기간의 끝에서부터 거꾸로 계산하는 모델입니다."""
from uju import Uju


class Model(Uju):
    @property
    def premium(self) -> float:
        return self.policy_field("PREMIUM", default=0.0)

    @property
    def serial(self) -> float:
        return float(self.policy_id + 1)

    @property
    def year_tag(self) -> float:
        return float(self.valuation_year * 100 + self.valuation_month + self.run_id)

    def in_force(self, t: int) -> float:
        if t == 0:
            return 1.0
        return self.in_force(t - 1) * 0.99

    def loaded(self, t: int) -> float:
        if t >= self.projection_months - 1:
            return 0.0
        return self.in_force(t)

    def reserve(self, t: int) -> float:
        if t >= self.projection_months - 1:
            return 0.0
        return (self.reserve(t + 1) + self.premium * self.loaded(t) * self.serial) / 1.01 + self.year_tag
'''


def test_the_scalars_of_the_run(tmp_path) -> None:
    folder = write_work_folder(
        tmp_path,
        BACKWARD_MODEL,
        vars={"reserve": [0, 6]},
        policies={"P": {"PREMIUM": [100.0, 250.5, 0.0]}},
        valuation_month=3,
        run_ids=[7],
    )
    folder.uju("run")
    [values] = folder.matches_python(run_id=7)
    assert (values[2] > 0.0).all()  # 보험료가 0 인 계약에도 평가 연월과 run_id 로 계산한 값이 있습니다


MID_STRATUM_MODEL = '''"""시간 메서드 `mid` 가 앞 단계의 `early` 를 투영 기간 밖의 시점으로 읽는 모델입니다."""
from uju import ModelSpec, Uju


class Model(Uju):
    uju_spec = ModelSpec(calc_end="last", calc_end_max=24)

    @property
    def premium(self) -> float:
        return self.policy_field("PREMIUM", default=0.0)

    @property
    def last(self) -> int:
        return 24

    def early(self, t: int) -> float:
        return 1.0 + t + self.premium

    @property
    def p(self) -> float:
        return self.early(0)

    def mid(self, t: int) -> float:
        return self.p * self.early(self.last - 1)

    @property
    def q(self) -> float:
        return self.mid(0)

    def out(self, t: int) -> float:
        return self.q + t
'''


def test_a_later_stage_reads_past_the_projection(tmp_path) -> None:
    """투영 기간(12) 밖의 시점을 뒤 단계가 읽으면, 앞 단계는 계산 끝(24)까지 계산해야 합니다."""
    folder = write_work_folder(
        tmp_path, MID_STRATUM_MODEL, vars={"out": [0, 5, 11]}, policies={"P": {"PREMIUM": [0.0, 2.5]}}
    )
    folder.uju("run")
    [values] = folder.matches_python()
    assert values[0, 0] == 24.0  # p = early(0) = 1, early(23) = 24


LANE_HEAD_MODEL = '''"""시나리오 1 만 값이 다른 누적 시간 메서드가 있는 모델입니다. 평가 시점은 3 입니다."""
from uju import ModelSpec, Uju


class Model(Uju):
    uju_spec = ModelSpec(calc_origin="start", calc_end_max=12)

    @property
    def start(self) -> int:
        return 3

    @property
    def premium(self) -> float:
        return self.policy_field("PREMIUM", default=0.0)

    @property
    def flag(self) -> float:
        return 1.0 if self.scenario_id == 1 else 0.0

    def x(self, t: int) -> float:
        prev = self.x(t - 1) if t > 0 else self.premium
        return prev + 1.0 + self.flag
'''


def test_the_months_before_the_valuation_are_computed_per_scenario(tmp_path) -> None:
    """평가 시점 이전의 값도 시나리오마다 계산합니다. 시나리오 1 의 값이 시나리오 2 에 남지 않습니다."""
    folder = write_work_folder(
        tmp_path,
        LANE_HEAD_MODEL,
        vars={"x": range(5)},
        policies={"P": {"PREMIUM": [0.0, 10.0]}},
        projection_months=6,
        num_scenarios=3,
    )
    folder.uju("run")
    values = folder.matches_python(scenarios=3)
    assert values[1, 0, 0] != values[2, 0, 0]


SPAN_MODEL = '''"""계약마다 평가 시점과 계산의 끝이 다른 모델입니다. `owed` 는 남은 달의 번호를 뒤에서부터 더합니다."""
from typing import Annotated

import numpy as np

from uju import Array, ModelSpec, Shape, Uju, policy_field


class Model(Uju):
    uju_spec = ModelSpec(calc_origin="months_since_issue", calc_end="term_months", calc_end_max=30)

    months_since_issue = policy_field(int, column="SINCE")
    term_months = policy_field(int, column="TERM")

    @property
    def weight(self) -> float:
        return 1.0 + self.scenario_id

    def owed(self, t: int) -> float:
        if t >= self.term_months - 1:
            return float(t)
        return t + self.owed(t + 1)

    def pair(self, t: int) -> Annotated[Array[np.float64], Shape(2)]:
        return np.array([t + 1.0, self.weight])
'''

#: (평가 시점, 계산의 끝)과 `owed` 의 값입니다. 앞의 넷은 남은 달이 없는 계약입니다.
SPAN_POLICIES = {
    (8, 8): 0.0,  # 만기가 평가월
    (12, 8): 0.0,  # 만기가 지남
    (0, 0): 0.0,  # 기간이 0
    (40, 30): 0.0,  # 평가 시점이 시간 축 밖
    (7, 8): 7.0,  # 마지막 달
    (0, 12): 66.0,
    (-3, 10): 45.0,  # 평가일 뒤에 시작하는 계약. 평가 시점은 0 입니다.
}


def _span_folder(tmp_path):
    since, term = zip(*SPAN_POLICIES, strict=True)
    return write_work_folder(
        tmp_path,
        SPAN_MODEL,
        vars={"owed": [0], "pair": [0]},
        policies={"P": {"SINCE": list(since), "TERM": list(term)}},
        projection_months=40,
        num_scenarios=2,
    )


def test_a_policy_with_no_month_left_is_zero_and_does_not_fail(tmp_path) -> None:
    """평가 시점이 계산의 끝과 같거나 그 뒤인 계약은 계산할 달이 없습니다. 값은 0 이고 실패한 계약이 아닙니다."""
    folder = _span_folder(tmp_path)
    folder.uju("run")  # 실패한 계약이 있으면 종료 코드가 3 입니다.
    by_policy, by_scenario, by_month = (folder.output(part) for part in ("by_policy", "by_scenario", "by_month"))
    assert by_policy["owed"].tolist() == list(SPAN_POLICIES.values())
    # `pair` 는 시나리오마다 값이 다른 배열입니다. 첫 원소는 평가 시점 + 1, 둘째는 두 시나리오의 평균 1.5 입니다.
    assert by_policy["pair(0)"].tolist() == [0.0, 0.0, 0.0, 0.0, 8.0, 1.0, 1.0]
    assert by_policy["pair(1)"].tolist() == [0.0, 0.0, 0.0, 0.0, 1.5, 1.5, 1.5]
    # 계약의 합과 달마다의 합은 남은 달이 있는 세 계약의 것입니다.
    assert by_scenario["owed"].tolist() == [118.0, 118.0]
    assert by_scenario["pair(1)"].tolist() == [3.0, 6.0]
    assert by_month["owed"].tolist()[:2] == [118.0, 111.0]
    assert by_month["pair(1)"].tolist()[:2] == [4.5, 3.0]


def test_recorded_times_keep_their_columns_in_any_order(tmp_path) -> None:
    """시점을 순서 없이 적고 변수마다 다르게 적어도 컬럼마다 제 시점의 값이고, 계산이 끝난 뒤의 시점은 0 입니다."""
    folder = write_work_folder(
        tmp_path,
        SPAN_MODEL,
        vars={"pair": [9, 0, 4], "owed": [6, 1, 25, 0]},
        policies={"P": {"SINCE": [0, 7, 3, 12], "TERM": [12, 8, 30, 8]}},
        projection_months=40,
        num_scenarios=2,
    )
    folder.uju("run")
    by_policy, by_scenario = folder.output("by_policy"), folder.output("by_scenario")
    pairs = [f"{label}({item})" for label in ("pair(9)", "pair", "pair(4)") for item in (0, 1)]
    assert list(by_policy.columns) == list(by_scenario.columns) == [*pairs, "owed(6)", "owed(1)", "owed(25)", "owed"]
    # `owed(t)` 는 t 부터 계산의 끝 앞까지의 합이고, 시나리오와 무관합니다.
    assert by_policy["owed(6)"].tolist() == [51.0, 0.0, 399.0, 0.0]
    assert by_policy["owed(1)"].tolist() == [66.0, 0.0, 429.0, 0.0]
    assert by_policy["owed(25)"].tolist() == [0.0, 0.0, 57.0, 0.0]
    assert by_policy["owed"].tolist() == [66.0, 7.0, 432.0, 0.0]
    assert by_policy["pair(9)(0)"].tolist() == [10.0, 0.0, 13.0, 0.0]
    assert by_policy["pair(4)(1)"].tolist() == [1.5, 0.0, 1.5, 0.0]
    assert by_scenario["pair(0)"].tolist() == [13.0, 13.0]
    assert by_scenario["pair(9)(1)"].tolist() == [2.0, 4.0]
    assert by_scenario["owed(6)"].tolist() == [450.0, 450.0]


def test_many_times_of_many_scenarios_are_added_in_blocks(tmp_path) -> None:
    """저장 시점의 값이 한 번에 더하는 크기(`SNAPSHOT_BLOCK_BYTES`)보다 커서 나눠 더해도 모든 시점을 한 번씩 더합니다."""
    times, scenarios = range(20), 20000
    assert 8 * 2 * len(times) * scenarios > aggregate.SNAPSHOT_BLOCK_BYTES
    folder = write_work_folder(
        tmp_path,
        SPAN_MODEL,
        vars={"pair": times},
        policies={"P": {"SINCE": [0, 2], "TERM": [30, 12]}},
        projection_months=40,
        num_scenarios=scenarios,
    )
    folder.uju("run")
    by_policy, by_scenario = folder.output("by_policy").to_numpy(), folder.output("by_scenario").to_numpy()
    # 둘째 계약은 시점 2 에서 시작해 12 에서 끝나므로 저장 시점 열 개의 값만 있습니다.
    first = np.array([[t + 1.0, (scenarios + 1) / 2] for t in times])
    second = np.array([[t + 3.0, (scenarios + 1) / 2] if t < 10 else [0.0, 0.0] for t in times])
    np.testing.assert_allclose(by_policy, [first.ravel(), second.ravel()], rtol=1e-12)
    numbers = np.arange(scenarios)[:, np.newaxis] + 1.0
    computed = np.array([2.0 if t < 10 else 1.0 for t in times])
    assert (by_scenario[:, 0::2] == first[:, 0] + second[:, 0]).all()
    assert (by_scenario[:, 1::2] == numbers * computed).all()


def test_inspect_reads_the_same_times_as_a_run_at_the_ends_of_the_span(tmp_path) -> None:
    """`uju inspect policy` 도 음수인 `calc_origin` 을 0 으로 읽고, 끝난 계약의 시간 축 밖의 시점을 0 으로 읽습니다."""
    folder = _span_folder(tmp_path)
    numbers = ",".join(map(str, range(len(SPAN_POLICIES))))
    rows = json_document(folder.uju("inspect", "policy", numbers, "--times", "0:31", "--json").stdout)["policies"]
    assert not any(row["failed"] for row in rows)
    values = [{item["variable"]: item["value"] for item in row["values"]} for row in rows]
    assert [value["owed"] for value in values] == list(SPAN_POLICIES.values())
    assert [value["pair"] for value in values] == [[0.0, 0.0]] * 4 + [[8.0, 1.0], [1.0, 1.0], [1.0, 1.0]]
    # 마지막 계약은 시점 0 에서 시작해 10 에서 끝납니다. 30 은 시간 축 밖이지만 계약이 끝난 뒤라서 0 입니다.
    assert [month["owed"] for month in rows[-1]["rows"]][8:] == [17.0, 9.0] + [0.0] * 21


# =============================================================================
# 이름과 문자
# =============================================================================

SAME_NAMES_MODEL = {
    "__init__.py": '''"""같은 이름을 모듈마다 다른 값으로 두는 모델입니다."""
from uju import Uju

from . import sizes
from .core import Core

N = 3


class Model(Core):
    @property
    def loadc(self) -> float:
        return 0.2

    def x(self, t: int) -> float:
        return sizes.loadc * self.premium + self.loadc + N * 10.0 + t
''',
    "core.py": '''"""`N` 이 `__init__.py` 와 다른 믹스인입니다."""
from uju import Uju

N = 5


class Core(Uju):
    @property
    def premium(self) -> float:
        return self.policy_field("PREMIUM", default=0.0)

    def scr(self, t: int) -> float:
        return N * self.premium + t
''',
    "sizes.py": "loadc = 0.5\n",
}


def test_a_name_means_the_value_of_its_own_module(tmp_path) -> None:
    """`core.py` 의 `N` 은 `__init__.py` 의 `N` 이 아니고, `sizes.loadc` 는 프로퍼티 `loadc` 가 아닙니다."""
    folder = write_work_folder(
        tmp_path, SAME_NAMES_MODEL, vars={"scr": [0, 2], "x": [0, 2]}, policies={"P": {"PREMIUM": [100.0, 250.5]}}
    )
    folder.uju("run")
    [values] = folder.matches_python()
    assert values[0].tolist() == [500.0, 502.0, 0.5 * 100.0 + 0.2 + 30.0, 0.5 * 100.0 + 0.2 + 30.0 + 2.0]


CONCAT_MODEL = '''"""문자를 이어 붙이는 프로퍼티가 있는 모델입니다. 표는 읽지 않습니다."""
from uju import Uju


class Model(Uju):
    @property
    def sex(self) -> str:
        return self.policy_field("SEX", default="")

    @property
    def code(self) -> str:
        return "A" + self.sex

    @property
    def local_code(self) -> str:
        s = "B"
        s = s + self.sex
        return s

    def x(self, t: int) -> float:
        first = 2.0 if self.code == "AM" else 1.0
        second = 10.0 if self.local_code == "BF" else 0.0
        return first + second + t
'''


def test_text_concatenation_without_a_table_read(tmp_path) -> None:
    """이어 붙인 문자의 코드는 표 풀의 사전에 있습니다. 표를 읽지 않는 모델에서도 커널이 그 사전을 씁니다."""
    folder = write_work_folder(tmp_path, CONCAT_MODEL, vars={"x": [0, 2]}, policies={"P": {"SEX": ["M", "F", "M"]}})
    folder.uju("run")
    [values] = folder.matches_python()
    assert values[:, 0].tolist() == [2.0, 11.0, 2.0]


TEXT_FIELDS_MODEL = {
    "__init__.py": '''"""문자 필드를 읽는 상품 둘의 모델입니다. 표 읽기(`scale`)가 상품마다 다릅니다."""
from enum import StrEnum
from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, case, return_value

from . import records, sizes


class Product(StrEnum):
    A = "A"
    B = "B"


class Model(Uju):
    uju_spec = ModelSpec(products=Product, product_files={"FILE_A": Product.A, "FILE_B": Product.B})

    @property
    def sex(self) -> str:
        return self.policy_field("SEX", default="")

    @property
    def tags(self) -> records.Tags:
        rec = return_value(records.Tags)
        for i in range(1, records.N_SLOT):
            rec.VAL[i] = self.policy_field(f"T({i})", default="")
        return rec

    @property
    def init(self) -> records.Init:
        rec = return_value(records.Init)
        rec.NAME = self.sex
        rec.LOAD = 0.25 if self.sex == "M" else (0.5 if self.sex == "F" else 0.0)
        return rec

    @property
    def width(self) -> int:
        if sizes.NB > 5:
            raise RuntimeError("NB is too large")
        return sizes.NB

    @property
    def lanes(self) -> Annotated[Array[float], Shape(sizes.SCENARIO_LANES)]:
        out = return_value()
        for s in range(sizes.SCENARIO_LANES):
            out[s] = 1.0 + s
        return out

    @property
    def rate(self) -> float:
        return self.table_lookup("RATES", self.sex, "RATE")

    @case(Product.A)
    def scale(self, t: int) -> float:
        return 8.0 * self.table_lookup("RATES", "M", "RATE")

    @case(Product.B)
    def scale(self, t: int) -> float:
        return 3.0

    def out(self, t: int) -> float:
        base = 1.0 if self.sex == "M" else 2.0
        tag = 10.0 if self.tags.VAL[1] == "Q" else 0.0
        name = 100.0 if self.init.NAME == "M" else 0.0
        lanes = self.width + self.lanes[self.scenario_id]
        return self.scale(t) * (base * (t + 1) + tag + name + self.init.LOAD + self.rate + lanes)
''',
    "records.py": '''"""문자 배열이 있는 Record 와, 문자와 수가 함께 있는 Record 입니다."""
from typing import Annotated

from uju import Array, Record, Shape

N_SLOT = 3


class Tags(Record):
    VAL: Annotated[Array[str], Shape(N_SLOT)]


class Init(Record):
    NAME: str
    LOAD: float
''',
    "sizes.py": """from uju import run_axis
from uju.lanes import lane_axis

SCENARIO_LANES = lane_axis()
NB = run_axis("NB", 2)
""",
}


def test_text_fields_in_a_build_of_two_products(tmp_path) -> None:
    """문자 필드, 문자 배열, 문자가 있는 Record 를 읽고 문자를 키로 표를 읽습니다. 상품 둘을 한 번에 빌드합니다."""
    fields = {"SEX": ["M", "F", "M"], "T(1)": ["Q", "R", ""], "T(2)": ["", "Q", "Q"]}
    rates = pd.DataFrame({"SEX": ["M", "F"], "RATE": [0.125, 0.0625]}).set_index("SEX")
    folder = write_work_folder(
        tmp_path,
        TEXT_FIELDS_MODEL,
        vars={"out": [0, 2]},
        policies={"FILE_A": fields, "FILE_B": fields},
        tables={"RATES": rates},
        products=["a", "b"],
        axes={"NB": 2},
    )
    folder.uju("run")
    for stem in ("FILE_A", "FILE_B"):
        [values] = folder.matches_python(stem)
        assert len(np.unique(values[:, 0])) == 3


# =============================================================================
# 수의 자료형
# =============================================================================

NUMBER_TYPES_MODEL = '''"""불리언, int8, 큰 int64 필드와 불리언 정의를 계산에 쓰는 모델입니다."""
from uju import Uju


class Model(Uju):
    @property
    def policy_number(self) -> int:
        return self.policy_field("POLICY_NUMBER", default=0)

    @property
    def on(self) -> bool:
        return 0.5

    def half(self, t: int) -> bool:
        return 0.05 * (t + 1)

    def alive(self, t: int) -> bool:
        return t < 5

    @property
    def f(self) -> float:
        return self.policy_field("F", default=0)

    @property
    def g(self) -> float:
        return self.policy_field("G", default=0)

    @property
    def age(self) -> float:
        return self.policy_field("AGE", default=0)

    def sum_of_bools(self, t: int) -> float:
        return float(self.f + self.g)

    def tripled_int8(self, t: int) -> float:
        return float(self.age * 3)

    def last_digit(self, t: int) -> float:
        return float(self.policy_number % 10)

    def bool_from_float(self, t: int) -> float:
        return 1.0 if self.half(t) else 0.0

    def bool_arithmetic(self, t: int) -> float:
        not_alive = 1.0 if not self.alive(t) else 0.0
        return (self.alive(t) + self.alive(t)) * 10.0 + not_alive + (self.on + self.on) * 100.0
'''


def test_numbers_do_not_keep_the_dtype_of_the_policy_file(tmp_path) -> None:
    """불리언의 합은 논리합이 아니고 int8 의 곱은 넘치지 않습니다. 2^53 을 넘는 정수는 실행 전 점검이 알립니다."""
    folder = write_work_folder(
        tmp_path,
        NUMBER_TYPES_MODEL,
        vars={
            name: [0, 3, 7]
            for name in ("sum_of_bools", "tripled_int8", "last_digit", "bool_from_float", "bool_arithmetic")
        },
        policies={
            "P": {
                "F": np.array([True, False]),
                "G": np.array([True, True]),
                "AGE": np.array([45, 10], dtype=np.int8),
                "POLICY_NUMBER": np.array([12345678901234561, 7], dtype=np.int64),
            }
        },
    )
    done = folder.uju("run")
    log = done.stdout + done.stderr
    assert "[warning] Field POLICY_NUMBER (int64) of policy file P.parquet" in log
    assert (
        "[info] 3 numeric fields of policy file P.parquet are not float64 or int64: AGE(int8), F(bool), G(bool)" in log
    )

    [values] = folder.matches_python()
    first = dict(zip(folder.labels, values[0], strict=True))
    assert first["sum_of_bools"] == 2.0 and first["tripled_int8"] == 135.0 and first["bool_from_float"] == 1.0
    assert first["bool_arithmetic"] == 20.0 + 200.0 and first["bool_arithmetic(7)"] == 1.0 + 200.0


# =============================================================================
# 프로퍼티의 격자 읽기
# =============================================================================

START = 2026 * 12 + 1
#: 본문을 길게 하는 루프입니다. 값에는 상수만 더합니다.
PADDING = """
        for a in range(3):
            for b in range(3):
                for c in range(3):
                    total += float(a * b + c)
        for d in range(4):
            for e in range(4):
                total += float(d - e)
        for f in range(5):
            for g in range(5):
                total += float(f * g)"""


def _grid_property(name: str, start: str, months: int, padding: str = "") -> str:
    return f"""
    @property
    def {name}(self) -> float:
        total = 0.0{padding}
        for m in range({months}):
            total += self.grid_cell(self.ref, 0, {start} + m)
        return total

    def v_{name}(self, t: int) -> float:
        return self.{name}
"""


GRID_MODEL = (
    '''"""격자를 읽는 프로퍼티가 넷인 모델입니다. 계약에 의존하는지와 본문의 길이가 서로 다릅니다."""
from typing import Annotated

from uju import Array, Shape, Uju, return_value


class Model(Uju):
    @property
    def start(self) -> int:
        return self.policy_field("START", default=0)

    @property
    def ref(self) -> Annotated[Array[int], Shape(5)]:
        out = return_value()
        self.grid_ref(out, "CURVES", "KRW")
        return out
'''
    + _grid_property("run_short", str(START), 6)
    + _grid_property("run_long", str(START), 6, PADDING)
    + _grid_property("policy_short", "self.start", 3)
    + _grid_property("policy_long", "self.start", 3, PADDING)
)


def test_a_property_reads_the_grid(tmp_path) -> None:
    curves = pd.DataFrame({"SCENARIO": [1], "CCY": ["KRW"], **{f"2026{m:02d}": [m + 0.25] for m in range(1, 13)}})
    folder = write_work_folder(
        tmp_path,
        GRID_MODEL,
        vars={f"v_{name}": [0] for name in ("run_short", "run_long", "policy_short", "policy_long")},
        policies={"P": {"START": [START, START + 3]}},
        tables={"CURVES": curves.set_index(["SCENARIO", "CCY"])},
    )
    folder.uju("run")
    [values] = folder.matches_python()
    january, april = values
    assert january[0] == april[0] == sum(m + 0.25 for m in range(1, 7))
    assert january[2] == sum(m + 0.25 for m in range(1, 4)) and april[2] == sum(m + 0.25 for m in range(4, 7))


# =============================================================================
# run_id 가 여럿인 실행
# =============================================================================

RUN_IDS_MODEL = {
    "__init__.py": '''"""run_id 마다 전역 값이 다른 모델입니다. 계약 사이에 재사용하는 정의가 있습니다."""
from uju import ModelSpec, Uju, return_value

from . import records


class Model(Uju):
    uju_spec = ModelSpec(carry_across_policies=("scale",))

    @property
    def prod(self) -> str:
        return self.policy_field("PROD", default="")

    @property
    def premium(self) -> float:
        return self.policy_field("PREMIUM", default=0.0)

    @property
    def shock(self) -> float:
        return self.global_value("SHOCK", default=0.0)

    @property
    def glob(self) -> records.Glob:
        rec = return_value(records.Glob)
        rec.shock = self.global_value("SHOCK", default=0.0)
        rec.OTHER = self.global_value("OTHER", default=0.0)
        return rec

    @property
    def scale(self) -> float:
        """상품마다 다른 배율입니다. 상품이 같은 다음 계약이 재사용합니다."""
        if self.prod == "A":
            return 1.0 + self.shock
        if self.prod == "B":
            return 2.0 + self.shock
        return self.shock

    def rid(self, t: int) -> float:
        return float(self.run_id)

    @property
    def factor(self) -> float:
        """run_id 를 약한 의존(`self.rid(0)`)으로만 읽습니다."""
        rid = int(self.rid(0))
        if rid == 1:
            return 10.0
        if rid == 2:
            return 20.0
        return 0.0

    def out(self, t: int) -> float:
        return self.premium * (1.0 + self.glob.shock) + self.glob.OTHER + 100.0 * self.scale + self.factor + t
''',
    "records.py": """from uju import Record


class Glob(Record):
    shock: float
    OTHER: float
""",
}


def test_each_run_id_is_computed_from_its_own_values(tmp_path) -> None:
    """한 프로세스가 run_id 를 바꿔 가며 계산해도, run_id 마다 새로 계산한 값과 같습니다.

    첫 계약과 마지막 계약의 상품이 같습니다. run_id 2 의 첫 계약이 run_id 1 의 마지막 계약에서 `scale` 을 재사용하면
    값이 틀립니다. 한 프로세스 안에서 보는 테스트는 `test_run_id_switch.py` 입니다.
    """
    settings = pd.DataFrame({"NAME": ["SHOCK", "OTHER"], "run_1": [0.0, 5.0], "run_2": [0.1, 6.0]})
    folder = write_work_folder(
        tmp_path,
        RUN_IDS_MODEL,
        vars={"out": [0, 3]},
        policies={"P": {"PROD": ["A", "B", "A"], "PREMIUM": [100.0, 250.5, 40.0]}},
        tables={"run_settings": settings.set_index("NAME")},
        run_ids=[1, 2],
    )
    folder.uju("run")
    first, second = folder.matches_python(run_id=1), folder.matches_python(run_id=2)
    assert not np.array_equal(first, second)


LOWERCASE_GLOBAL_MODEL = {
    "__init__.py": '''"""전역 표의 변수를 소문자 이름으로 읽는 모델입니다."""
from uju import Uju


class Model(Uju):
    @property
    def expense_rate(self) -> float:
        return self.global_value("expense_rate", default=-1.0)

    @property
    def lapse_shock(self) -> float:
        return self.global_value("lapse_shock", default=-1.0)

    def out(self, t: int) -> float:
        return self.expense_rate + self.lapse_shock + t
''',
}


def test_a_global_value_is_read_by_a_lowercase_name(tmp_path) -> None:
    """파일의 행 이름이 소문자든 대문자든, 소문자 이름으로 읽은 값이 기본값이 아니라 표의 값입니다."""
    settings = pd.DataFrame({"name": ["expense_rate", "LAPSE_SHOCK"], "run_1": [0.012, 1.5]})
    folder = write_work_folder(
        tmp_path,
        LOWERCASE_GLOBAL_MODEL,
        vars={"out": [0, 1]},
        policies={"P": {"PREMIUM": [100.0]}},
        tables={"run_settings": settings.set_index("name")},
    )
    folder.uju("run")
    [values] = folder.matches_python()
    assert values.ravel().tolist() == [0.012 + 1.5, 0.012 + 1.5 + 1]


EMPTY_VALUE_MODEL = {
    "__init__.py": '''"""계약 파일의 빈 값을 읽는 모델입니다."""
from uju import Uju, policy_field


class Model(Uju):
    issue_age = policy_field(int, default=40)
    amount = policy_field(float, default=7.0)
    plan = policy_field(str, default="x")

    def age(self, t: int) -> float:
        return float(self.issue_age)

    def paid(self, t: int) -> float:
        return self.amount

    def unnamed(self, t: int) -> float:
        return 1.0 if self.plan == "" else 0.0
''',
}


def test_an_empty_policy_value_reads_as_zero_and_not_as_the_default(tmp_path) -> None:
    """계약 파일의 빈 값(null, NaN)은 0 이나 빈 문자열입니다. 기본값은 컬럼이 없을 때만 쓰입니다."""
    folder = write_work_folder(tmp_path, EMPTY_VALUE_MODEL, vars={"age": [0], "paid": [0], "unnamed": [0]}, policies={})
    rows = pa.table(
        {
            "issue_age": pa.array([30.0, None, float("nan")], type=pa.float64()),
            "amount": pa.array([1.5, None, float("nan")], type=pa.float64()),
            "plan": pa.array(["k", None, "m"], type=pa.string()),
        }
    )
    pq.write_table(rows, folder.root / "policies" / "P.parquet")
    folder.uju("run")
    [values] = folder.matches_python()
    assert values.tolist() == [[30.0, 1.5, 0.0], [0.0, 0.0, 1.0], [0.0, 0.0, 0.0]]


def test_a_time_recorded_twice_in_the_config_is_one_column(tmp_path) -> None:
    """`[[run.vars]]` 에 같은 변수의 같은 시점이 겹쳐도 실행되고, 산출물에는 그 컬럼이 한 번만 있습니다."""
    folder = write_work_folder(tmp_path, EMPTY_VALUE_MODEL, vars={"paid": [0, 3, 3]}, policies={"P": {"amount": [1.5]}})
    folder.uju("run")
    assert list(folder.output("by_policy").columns) == ["paid", "paid(3)"]
    assert folder.output("by_policy").iloc[0].tolist() == [1.5, 1.5]
