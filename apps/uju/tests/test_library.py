"""모델의 문법으로 쓴 라이브러리(`uju.stats`, `uju.finance`, `uju.life`, `uju.dates`, `uju.linalg`)를 확인합니다.

앞의 절은 파이썬에서 부른 값을 다른 구현이나 정의식과 비교합니다. 뒤의 절은 정의에서 부른 값이 파이썬의 값과 같은지
비교합니다.
"""

from __future__ import annotations

import calendar
import datetime
import importlib
import inspect
import math
import random
import re
import statistics
import textwrap
from pathlib import Path

import numpy as np
import pytest
from irmodels import load_source
from kernelvalues import Compiled, assert_same_values, scenarios

from uju import dates, finance, life, linalg, stats
from uju.ir.model import build_model_ir
from uju.ir.vocabulary import LIBRARY_MODULES

# =============================================================================
# 확률과 난수
# =============================================================================


def test_normal_functions_match_the_standard_library() -> None:
    normal = statistics.NormalDist()
    for probability in (1e-300, 1e-20, 0.003, 0.07, 0.3, 0.5, 0.92, 0.9999, 1 - 1e-15):
        assert stats.normal_inverse(probability) == pytest.approx(normal.inv_cdf(probability), rel=1e-15, abs=0)
        assert stats.normal_cdf(stats.normal_inverse(probability)) == pytest.approx(probability, rel=1e-12)
    for x in (-4.0, -0.5, 0.0, 2.0):
        assert stats.normal_pdf(x) == pytest.approx(normal.pdf(x), rel=1e-15)
        assert stats.normal_cdf(x) == pytest.approx(normal.cdf(x), rel=1e-12)


@pytest.mark.parametrize("probability", [0.0, 1.0, -0.1, math.nan])
def test_normal_inverse_refuses_what_is_not_a_probability(probability: float) -> None:
    with pytest.raises(RuntimeError, match="between 0 and 1"):
        stats.normal_inverse(probability)


@pytest.mark.parametrize("where", [(0, 1, 0, 0), (7, 5, 3, 2), (-3, 2**62, -5, 9), (2**63 - 1, -1, -1, -1)])
def test_random_uniform_is_the_philox_generator_of_numpy(where: tuple[int, int, int, int]) -> None:
    """numpy 는 첫 난수를 내기 전에 카운터에 1 을 더합니다."""
    seed, i, j, k = (word % 2**64 for word in where)
    before = (i + (j << 64) + (k << 128) - 1) % 2**256
    raw = np.random.Philox(key=seed, counter=before).random_raw()
    assert stats.random_uniform(*where) == ((raw >> 12) + 0.5) * 2.0**-52


def test_random_numbers_have_the_moments_of_their_distributions() -> None:
    uniform = np.array([stats.random_uniform(1, i, 2) for i in range(20_000)])
    normal = np.array([stats.random_normal(1, i, 3) for i in range(20_000)])
    assert uniform.mean() == pytest.approx(0.5, abs=0.01)
    assert uniform.var() == pytest.approx(1 / 12, rel=0.03)
    assert normal.mean() == pytest.approx(0.0, abs=0.03)
    assert normal.std() == pytest.approx(1.0, rel=0.03)
    assert abs(np.corrcoef(uniform[:-1], uniform[1:])[0, 1]) < 0.03


def test_random_numbers_take_only_integers() -> None:
    with pytest.raises(TypeError):
        stats.random_uniform(1, 2.0)


# =============================================================================
# 금융
# =============================================================================

BOND = np.array([5.0] * 9 + [105.0])
OPTION = {"spot": 105.0, "strike": 95.0, "years": 2.0, "rate": 0.03, "volatility": 0.25, "dividend": 0.01}


def _slope(function, at: float, step: float) -> float:
    return (function(at + step) - function(at - step)) / (2 * step)


def test_rates_and_annuities_match_their_definitions() -> None:
    assert finance.rate_over(0.03, 1 / 12) == pytest.approx(1.03 ** (1 / 12) - 1, rel=1e-13)
    assert finance.discount_factor(0.03, 7) == pytest.approx(1.03**-7, rel=1e-14)
    assert finance.annuity_value(0.03, 20) == pytest.approx(sum(1.03**-k for k in range(1, 21)), rel=1e-14)
    assert finance.annuity_value(0.03, 20, due=True) == pytest.approx(sum(1.03**-k for k in range(20)), rel=1e-14)
    assert (finance.annuity_value(0.0, 5), finance.annuity_value(1e-12, 5)) == pytest.approx((5.0, 5.0), rel=1e-11)
    payment = finance.level_payment(1000.0, 0.01, 12)
    assert finance.present_value(np.full(12, payment), 0.01, 1) == pytest.approx(1000.0, rel=1e-14)


def test_cash_flow_measures_match_their_definitions() -> None:
    def value(rate: float) -> float:
        return finance.present_value(BOND, rate, 1)

    assert value(0.04) == pytest.approx(sum(flow * 1.04 ** -(k + 1) for k, flow in enumerate(BOND)), rel=1e-14)
    assert finance.duration(BOND, 0.04, 1) == pytest.approx(1.04 * finance.modified_duration(BOND, 0.04, 1))
    assert finance.modified_duration(BOND, 0.04, 1) == pytest.approx(-_slope(value, 0.04, 1e-5) / value(0.04), rel=1e-8)
    curvature = (value(0.041) - 2 * value(0.04) + value(0.039)) / 0.001**2
    assert finance.convexity(BOND, 0.04, 1) == pytest.approx(curvature / value(0.04), rel=1e-4)


@pytest.mark.parametrize(
    ("flows", "expected"),
    [([-100.0, 110.0], 0.1), ([-100.0, 0.0, 121.0], 0.1), ([-100.0, 60.0], -0.4), ([100.0, -50.0, -50.0], 0.0)],
)
def test_internal_rate_finds_the_rate(flows: list[float], expected: float) -> None:
    assert finance.internal_rate(np.array(flows)) == pytest.approx(expected, abs=1e-14)


def test_internal_rate_solves_long_cash_flows() -> None:
    flows = np.concatenate(([-1000.0], np.full(1200, 5.0)))
    rate = finance.internal_rate(flows)
    assert finance.present_value(flows, rate) == pytest.approx(0.0, abs=1e-8)
    with pytest.raises(RuntimeError, match="does not change its sign"):
        finance.internal_rate(np.array([1.0, 2.0]))


def test_curves_convert_into_each_other() -> None:
    par = np.array([0.02, 0.025, 0.03, 0.032])
    spots = finance.spot_rates(par)
    factors = finance.discount_factors(spots)
    for k, coupon in enumerate(par):
        assert coupon * factors[: k + 1].sum() + factors[k] == pytest.approx(1.0, rel=1e-14)
    assert np.cumprod(1 / (1 + finance.forward_rates(spots))) == pytest.approx(factors, rel=1e-14)


def test_option_prices_and_their_slopes() -> None:
    def price(name: str):
        return lambda value: finance.call_price(**{**OPTION, name: value})

    call, put = finance.call_price(**OPTION), finance.put_price(**OPTION)
    assert finance.call_price(100, 100, 1, 0.05, 0.2) == pytest.approx(10.450583572185565, rel=1e-13)
    assert call - put == pytest.approx(105 * math.exp(-0.02) - 95 * math.exp(-0.06), rel=1e-13)
    assert finance.call_delta(**OPTION) == pytest.approx(_slope(price("spot"), 105.0, 1e-3), rel=1e-8)
    assert finance.call_delta(**OPTION) - finance.put_delta(**OPTION) == pytest.approx(math.exp(-0.02), rel=1e-13)
    assert finance.option_vega(**OPTION) == pytest.approx(_slope(price("volatility"), 0.25, 1e-4), rel=1e-6)
    delta = _slope(lambda spot: finance.call_delta(**{**OPTION, "spot": spot}), 105.0, 1e-3)
    assert finance.option_gamma(**OPTION) == pytest.approx(delta, rel=1e-8)
    assert finance.call_price(110, 100, 0, 0.05, 0.2) == 10.0
    assert finance.put_price(110, 100, 0, 0.05, 0.2) == 0.0


# =============================================================================
# 생명표, 날짜, 행렬
# =============================================================================


def test_life_functions_match_their_definitions() -> None:
    deaths = np.array([0.01, 0.02, 0.05, 1.0])
    alive = life.survival_curve(deaths)
    assert alive == pytest.approx(np.concatenate(([1.0], np.cumprod(1 - deaths))))
    assert life.life_expectancy(deaths) == pytest.approx(alive[1:].sum())
    # 언젠가 반드시 죽으면 보험의 가치 = 1 - 할인율 × 연금의 가치입니다.
    annuity, insurance = life.life_annuity_value(deaths, 0.03), life.life_insurance_value(deaths, 0.03)
    assert annuity == pytest.approx(sum(alive[k] * 1.03**-k for k in range(4)))
    assert insurance == pytest.approx(1 - 0.03 / 1.03 * annuity)
    assert life.probability_over(0.1, 1 / 12) == pytest.approx(1 - 0.9 ** (1 / 12))
    assert life.probability_over(1.0, 0.5) == 1.0
    assert life.combined_probability(0.1, 0.2) == pytest.approx(1 - 0.9 * 0.8)
    assert life.dependent_probability(0.1, 0.2) + life.dependent_probability(0.2, 0.1) == pytest.approx(0.28)


def test_dates_match_the_standard_library() -> None:
    draw = random.Random(7)
    for _ in range(3000):
        first = datetime.date(1600, 1, 1) + datetime.timedelta(draw.randrange(400_000))
        last = first + datetime.timedelta(draw.randrange(-900, 9000))
        a, b = int(first.strftime("%Y%m%d")), int(last.strftime("%Y%m%d"))
        assert dates.day_number(a) == (first - datetime.date(1970, 1, 1)).days
        assert dates.date_of_day(dates.day_number(a)) == a
        assert dates.add_days(a, (last - first).days) == b
        assert dates.days_between(a, b) == (last - first).days
        assert dates.days_in_month(a // 100) == calendar.monthrange(first.year, first.month)[1]
        months = dates.months_between(a // 100, b // 100)
        assert dates.add_months(a // 100, months) == b // 100


def test_a_full_year_ends_on_the_birthday() -> None:
    assert [dates.full_years_between(19800305, date) for date in (20260304, 20260305)] == [45, 46]


def test_matrix_functions_match_numpy() -> None:
    matrix = np.random.default_rng(1).normal(size=(5, 5))
    covariance = matrix @ matrix.T
    assert linalg.cholesky(covariance) == pytest.approx(np.linalg.cholesky(covariance), abs=1e-13)
    assert linalg.solve(matrix, matrix[0]) == pytest.approx(np.linalg.solve(matrix, matrix[0]), abs=1e-13)
    assert linalg.inverse(matrix) == pytest.approx(np.linalg.inv(matrix), abs=1e-13)
    with pytest.raises(RuntimeError, match="singular"):
        linalg.solve(np.ones((2, 2)), np.ones(2))
    with pytest.raises(RuntimeError, match="not positive definite"):
        linalg.cholesky(np.array([[1.0, 2.0], [2.0, 1.0]]))
    for function, *arguments in [
        (linalg.solve, np.eye(3), np.ones(2)),
        (linalg.solve, np.ones((2, 3)), np.ones(2)),
        (linalg.inverse, np.ones((2, 3))),
        (linalg.cholesky, np.ones((2, 3))),
    ]:
        with pytest.raises(RuntimeError, match="not square"):
            function(*arguments)


# =============================================================================
# 정의에서 부르기
# =============================================================================

_HEAD = """
import numpy as np

from uju import *
from uju import dates, finance, life, linalg
from uju.stats import normal_cdf, normal_inverse, normal_pdf, random_normal, random_uniform

CORRELATION = ((1.0, 0.5, 0.2), (0.5, 1.0, -0.3), (0.2, -0.3, 1.0))
"""

#: 실수 하나를 돌려주는 본문입니다. `s` 는 시나리오마다 다른 정수입니다.
PROGRAMS = {
    "normal": """
        total = normal_pdf(s * 0.7 - t) + normal_cdf(s - t * 1.5) + normal_inverse((s + 0.5) / 7.0)
        return total + normal_inverse(10.0 ** (-3 * s - 1)) + normal_inverse(1.0 - 10.0 ** (-s - t - 1))
    """,
    "random": """
        total = random_uniform(1, s, t) + random_uniform(seed=s, i=t, k=3) + random_uniform(-5, 7)
        return total + random_normal(9, s, t, 4) + random_normal(3, t)
    """,
    "rates": """
        total = finance.rate_over(0.03 * s, 1 / 12) + finance.rate_over(rate=0.01 * t, periods=5)
        total += finance.discount_factor(0.01 * s, t) + finance.level_payment(1000 * s, 0.02, 12 + t)
        return total + finance.annuity_value(0.01 * s, t) + finance.annuity_value(0.01 * t, 7, due=True)
    """,
    "curves": """
        spots = finance.spot_rates(np.array([0.02, 0.025, 0.03 + 0.001 * s, 0.032]))
        factors = finance.discount_factors(spots)
        return factors.sum() + finance.forward_rates(spots) @ spots
    """,
    "cash_flows": """
        flows = np.array([-100.0 - s, 30.0 + t, 40.0, 50.0 + s, 20.0])
        income = flows + 200.0
        total = finance.present_value(flows, 0.03 * s, 1) + finance.internal_rate(flows)
        total += finance.duration(income, 0.02 * t) + finance.modified_duration(income, 0.02 * s, 0.5)
        return total + finance.convexity(income, 0.03)
    """,
    "options": """
        spot = 90.0 + 5 * s
        total = finance.call_price(spot, 100.0, 0.5 * t, 0.03, 0.2)
        total += finance.put_price(spot, 100.0, 0.5 * t, 0.03, 0.2, dividend=0.01)
        total += finance.call_delta(spot, 100.0, 1.0 + t, 0.03, 0.2) + finance.put_delta(90.0 + t, 100.0, 1.0, 0.03, 0.2)
        return total + finance.option_gamma(spot, 100.0, 1.0, 0.03, 0.2) + finance.option_vega(spot, 100.0, 1.0, 0.03, 0.2)
    """,
    "lives": """
        deaths = np.array([0.01, 0.02, 0.03 * s, 0.05])
        total = life.probability_over(0.2 * s, 1 / 12) + life.combined_probability(0.1 * s, 0.05 * t)
        total += life.dependent_probability(0.1, 0.05 * s) + life.survival_curve(deaths) @ np.arange(5)
        total += life.life_annuity_value(deaths, 0.01 * t) + life.life_insurance_value(deaths, 0.02)
        return total + life.life_expectancy(deaths)
    """,
    "calendar": """
        date = dates.add_days(20230130, 31 * s + t)
        total = dates.add_months(202311, s * 5 - t) + dates.months_between(202001 + t, 202312)
        total += dates.days_in_month(dates.add_months(202401, s)) + dates.day_number(date) + date
        total += dates.days_between(20200229, date) + dates.full_years_between(19800305, date)
        return total + dates.date_of_day(-s * 1000)
    """,
    "matrices": """
        matrix = np.array(CORRELATION)
        matrix[0, 1] += 0.01 * s
        matrix[1, 0] += 0.01 * s
        numbers = np.array([random_normal(1, s, t, k) for k in range(3)])
        shocks = linalg.cholesky(matrix) @ numbers
        return np.sum(shocks) + linalg.solve(matrix, numbers) @ numbers + np.sum(linalg.inverse(matrix) * matrix)
    """,
    "row_exchange": """
        matrix = np.array([[1.0, s - 2.0, 3.0], [s * 1.0, 1.0, t], [2.0, 5.0 - s, 1.0]])
        return np.sum(linalg.solve(matrix, np.arange(3)))
    """,
}  # fmt: skip


def _model(folder: Path, programs: dict[str, str]) -> type:
    lines = ["class Model(Uju):"]
    for name, body in programs.items():
        lines += [f"    def {name}(self, t: int) -> float:", "        s = self.scenario_id"]
        lines += textwrap.indent(textwrap.dedent(body).strip(), "        ").splitlines()
    path = folder / "model.py"
    path.write_text(_HEAD + "\n".join(lines) + "\n", encoding="utf-8")
    return load_source(path).Model


@pytest.mark.parametrize("lanes", [1, 4])
@pytest.mark.parametrize("check", [True, False], ids=["check", "run"])
def test_calls_from_a_definition_match_python(lanes: int, check: bool, tmp_path: Path, build_dir) -> None:
    model_cls = _model(tmp_path, PROGRAMS)
    compiled = Compiled(model_cls, build_dir, lanes=lanes, check=check)
    assert not compiled.excluded
    assert_same_values(compiled, [scenarios(model_cls, 6, months=5)], rtol=1e-12)


def test_every_function_is_called_by_a_program_above() -> None:
    called = set(re.findall(r"\w+(?=\()", "".join(PROGRAMS.values())))
    for name in LIBRARY_MODULES:
        module = importlib.import_module(name)
        written = {key for key, value in vars(module).items() if inspect.isfunction(value) and value.__module__ == name}
        assert {key for key in written if not key.startswith("_")} <= called


@pytest.mark.parametrize(
    ("call", "form", "hint"),
    [
        ("np.random.normal()", "function that is not allowed np.random.normal", "from uju import stats"),
        ("np.linalg.det(np.ones((2, 2)))", "function that is not allowed np.linalg.det", "from uju import linalg"),
        ("random_uniform(1)", "arguments of random_uniform", "missing a required argument: 'i'"),
        ("finance.present_value(np.ones(3), 0.1, interest=1)", "arguments of present_value", "interest"),
    ],
)
def test_a_rejected_call_names_what_to_use(call: str, form: str, hint: str, tmp_path: Path) -> None:
    (rejection,) = build_model_ir(_model(tmp_path, {"v": f"return {call}"})).rejections()
    assert rejection.form == form
    assert hint in rejection.hint
