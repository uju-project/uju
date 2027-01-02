"""`examples/` 의 예제 모델을 README 의 순서대로 실행합니다.

예제를 임시 폴더에 복사해 입력을 만들고 `uju check` 와 `uju run` 을 실행한 뒤, 결과를 NumPy 로 따로 계산한 값과
비교합니다.
"""

from __future__ import annotations

import csv
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from uju import cacheroot
from uju.finance import call_price

EXAMPLES = Path(__file__).resolve().parents[3] / "examples"


def _run(root: Path, *command: str) -> None:
    done = subprocess.run(
        [sys.executable, *command],
        cwd=root,
        capture_output=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8", cacheroot.CACHE_DIR_ENV: str(root / ".cache")},
        timeout=900,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr


def _add_larger_policies(path: Path) -> None:
    """계약 파일 끝에 계약 수만 열 배인 같은 계약들을 더합니다."""
    with path.open(encoding="utf-8", newline="") as file:
        policies = list(csv.DictReader(file))
    larger = [{**policy, "policy_count": str(10.0 * float(policy["policy_count"]))} for policy in policies]
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, list(policies[0]))
        writer.writeheader()
        writer.writerows(policies + larger)


def _results(name: str, tmp_path: Path, *, add_larger_policies: bool = False) -> Path:
    """예제 `name` 을 README 의 순서대로 실행하고 결과 폴더를 돌려줍니다."""
    if not (EXAMPLES / name).is_dir():
        pytest.skip(f"examples/{name} 이 없습니다")
    root = tmp_path / name
    shutil.copytree(EXAMPLES / name, root, ignore=shutil.ignore_patterns("data", "out", "build", "__pycache__"))
    if add_larger_policies:
        _add_larger_policies(root / "inputs" / "policies.csv")
    _run(root, "make_data.py")
    _run(root, "-m", "uju", "check")
    _run(root, "-m", "uju", "run")
    return root / "out" / "1"


@pytest.mark.slow
def test_term_life(tmp_path: Path) -> None:
    results = _results("term-life", tmp_path)
    by_policy = pd.read_parquet(results / "policies.by_policy.parquet")
    by_month = pd.read_parquet(results / "policies.by_month.parquet")
    assert len(by_policy) == 3 and len(by_month) == 240
    assert "reserve" in by_policy.columns and "net_cash_flow(12)" in by_policy.columns

    # 만기가 투영 기간보다 짧은 계약이 둘 있습니다.
    months = np.arange(240)
    discount = 1.03 ** (-1.0 / 12.0)
    policies = [(30, 240, 100_000.0, 8.0), (45, 180, 200_000.0, 60.0), (60, 120, 50_000.0, 55.0)]
    for row, (age, term, face_amount, premium) in enumerate(policies):
        qx_m = 1.0 - (1.0 - 0.0005 * 1.09 ** (age - 20)) ** (1.0 / 12.0)
        in_force = np.where(months < term, (1.0 - qx_m) ** months, 0.0)
        net = in_force * (qx_m * face_amount - premium)
        expected = float(np.sum(net * discount**months))
        assert by_policy["reserve"].iloc[row] == pytest.approx(expected, rel=1e-9)


def _present_values(name: str, tmp_path: Path) -> list[float]:
    """계약마다 월별 순현금흐름을 연 3% 로 할인해 더합니다.

    계약 수가 열 배인 계약도 함께 실행해, 순현금흐름이 달마다 열 배인지 확인합니다.
    """
    results = _results(name, tmp_path, add_larger_policies=True)
    by_policy = pd.read_parquet(results / "policies.by_policy.parquet")
    columns = [column for column in by_policy.columns if column.partition("(")[0] == "net_cash_flow"]
    flows, larger = np.split(by_policy[columns].to_numpy(), 2)
    np.testing.assert_allclose(larger, 10.0 * flows, rtol=0.0, atol=1e-10 * np.abs(flows).max())
    discount = 1.03 ** (-np.arange(flows.shape[1]) / 12.0)
    return (flows @ discount).tolist()


@pytest.mark.slow
def test_whole_life(tmp_path: Path) -> None:
    """원본인 lifelib 의 `WholeLife_KR_S` 가 같은 계약 열 건에서 계산한 값과 비교합니다."""
    results = _results("kr/whole-life", tmp_path)
    by_policy = pd.read_parquet(results / "policies.by_policy.parquet")
    flows = by_policy[["net_cash_flow", *(f"net_cash_flow({t})" for t in range(1, 1032))]].sum(axis=1)
    assert flows.tolist() == pytest.approx(
        [
            *(-30061540.20, -27316410.99, -33603907.84, -16801105.26, -1030833.27),
            *(-7568841.45, -28270705.78, -31644603.45, -29308335.09, -118184959.98),
        ],
        abs=0.01,
    )
    assert by_policy["surrender_value(239)"].tolist() == pytest.approx(
        [
            *(52023973.59, 52023973.59, 52023973.59, 6915027.32, 2606632.70),
            *(52023973.59, 57411045.18, 58539556.65, 54077741.85, 315000904.95),
        ],
        abs=0.01,
    )
    # 저해지 계약의 해약환급금은 납입이 끝나는 달에 표준형의 절반에서 전부로 오릅니다.
    policy = by_policy.iloc[0]
    assert policy["surrender_value(227)"] / policy["surrender_value(239)"] < 0.5


@pytest.mark.slow
@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (
            "term-life",
            [
                163009.2,
                -128370.68,
                1131214.19,
                -168792.02,
                -303656.37,
                711106.52,
                995194.18,
                349143.77,
                8039646.92,
                1635043.81,
            ],
        ),
        (
            "immediate-annuity",
            [
                4943603.4,
                5423958.81,
                4983567.89,
                694793.2,
                33823291.94,
                4438943.18,
                1385009.88,
                22272078.75,
                2269635.77,
                279661838.22,
            ],
        ),
        (
            "pension-savings",
            [
                16006415.94,
                16327251.53,
                8272112.01,
                2427682.01,
                14180695.87,
                4242908.1,
                16172419.6,
                30685375.46,
                13945315.17,
            ],
        ),
        (
            "cancer-insurance",
            [
                -995334.11,
                355537.45,
                1963428.71,
                547334.47,
                517225.39,
                1164846.14,
                1026566.72,
                -62174.64,
                2541183.83,
                -78904.22,
            ],
        ),
        (
            "medical-indemnity",
            [
                97979.99,
                1203.64,
                157877.22,
                234178.06,
                -25252.65,
                183180.91,
                185639.82,
                -10725276.02,
                92690.01,
                596876.99,
            ],
        ),
        (
            "long-term-care",
            [189751.15, 318802.77, 174507.45, 561859.87, 1857156.8, 150807.44, -46913.44, 3908925.29, 1548275.28],
        ),
        (
            "critical-illness",
            [
                -3603585.46,
                -1585493.53,
                2882768.55,
                -1652235.13,
                -1542281.86,
                -3093361.42,
                -102176.94,
                1372898.38,
                1417769.96,
            ],
        ),
        (
            "child-health",
            [
                -88600.0,
                -285238.2,
                -388167.69,
                -249204.16,
                611723.95,
                -883507.77,
                -465169.61,
                319809.61,
                11911.27,
                121366.35,
            ],
        ),
        (
            "variable-annuity",
            [
                1693624.04,
                1711186.83,
                1169973.97,
                3408389.9,
                680917.57,
                2022010.45,
                537206.39,
                2783684.75,
                2198164.22,
                5265750.33,
            ],
        ),
    ],
)
def test_korean_products(name: str, expected: list[float], tmp_path: Path) -> None:
    """계약마다 연 3% 로 할인한 순현금흐름의 합을 원본인 lifelib 의 모델이 계산한 값과 비교합니다."""
    assert _present_values(f"kr/{name}", tmp_path) == pytest.approx(expected, abs=0.01)


@pytest.mark.slow
@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("term-life", [-93.03, -87.82]),
        (
            "whole-life",
            [
                -20507.87,
                -3145.31,
                -3938.97,
                -9705.7,
                -3709.99,
                -1406.81,
                -2150.82,
                1866.83,
                -11039.18,
                -4479.24,
                2527.01,
                7585.64,
                1065.8,
                -3782.28,
                -3157.61,
            ],
        ),
        (
            "immediate-annuity",
            [
                -234024.82,
                -346328.19,
                -234024.82,
                -234024.82,
                -251616.58,
                -97022.49,
                -109116.48,
                -181314.28,
                -182562.08,
                -6982.42,
                -97022.49,
                -90683.02,
                -59773.94,
                -1509.99,
                -59773.94,
            ],
        ),
        (
            "deferred-income-annuity",
            [
                -57502.17,
                -57502.04,
                -56945.27,
                -63158.48,
                -56830.73,
                -64985.97,
                -56731.88,
                -46000.41,
                -56579.95,
                -81467.6,
                -105788.2,
                -125706.92,
                -75787.26,
                -57076.29,
                -36851.8,
                -60749.53,
                -56231.38,
            ],
        ),
        ("fixed-deferred-annuity", [-6449.76, -6445.45, -11130.35, -5182.04, -4140.07, -6386.69, -7910.32]),
        (
            "fixed-indexed-annuity",
            [-139898.76, 5633.46, -111945.38, -9001.35, -10299.98, -13765.45, -102428.83, -6179.87, 1167.49],
        ),
        (
            "registered-index-linked-annuity",
            [
                -6749.96,
                26660.09,
                -8651.76,
                -27408.94,
                -7943.54,
                10447.14,
                17659.14,
                15734.03,
                -2424.61,
                -11866.64,
                -17094.22,
                17619.34,
                -14506.22,
                -11991.45,
                29905.91,
            ],
        ),
        (
            "variable-annuity",
            [36331.22, -71775.55, 49648.35, 38562.53, 38413.57, 51289.59, 45725.18, 49438.26, 27633.56],
        ),
        ("universal-life", [1403.24, 2064.95, -14868.86]),
        ("guaranteed-universal-life", [-181461.65, -43891.55, -203749.68, -12989.99]),
        ("indexed-universal-life", [-49112.56, -43111.93, -10967.06, -48839.79, 1962.49]),
        ("variable-universal-life", [-75687.62, -5615.4, -94958.41]),
    ],
)
def test_us_products(name: str, expected: list[float], tmp_path: Path) -> None:
    """계약마다 연 3% 로 할인한 순현금흐름의 합을 원본인 lifelib 의 모델이 계산한 값과 비교합니다."""
    assert _present_values(f"us/{name}", tmp_path) == pytest.approx(expected, abs=0.01)


def _note_payments(face: float, coupon: float, maturity: int, prices: np.ndarray, rate: float) -> np.ndarray:
    """경로마다 노트가 내는 돈의 현재가치입니다. `prices[경로, 달 - 1, 자산]` 은 첫날을 1 로 한 가격입니다."""
    worst = prices[:, :maturity].min(axis=2)
    dates = np.arange(6, maturity, 6)
    early = worst[:, dates - 1] >= 0.95 - 0.05 * (dates // 6 - 1)
    ends = np.where(early.any(axis=1), dates[early.argmax(axis=1)], maturity)
    final = worst[:, -1]
    loss = (ends == maturity) & (worst.min(axis=1) < 0.5) & (final < 0.95 - 0.05 * (maturity // 6 - 1))
    return np.where(loss, face * final, face * (1.0 + coupon * ends / 12.0)) * np.exp(-rate * ends / 12.0)


@pytest.mark.slow
def test_worst_of_note(tmp_path: Path) -> None:
    by_policy = pd.read_parquet(_results("worst-of-note", tmp_path) / "notes.by_policy.parquet")
    paths, rate = 20_000, 0.03
    volatility = np.array((0.22, 0.28, 0.25)) / math.sqrt(12.0)
    correlation = np.array(((1.0, 0.6, 0.5), (0.6, 1.0, 0.4), (0.5, 0.4, 1.0)))
    normal = np.random.default_rng(1).standard_normal((paths, 36, 3)) @ np.linalg.cholesky(correlation).T
    prices = np.exp(np.cumsum(rate / 12.0 - 0.5 * volatility**2 + volatility * normal, axis=1))

    # 난수가 서로 달라 표준오차의 네 배까지 봅니다.
    for row, note in enumerate([(100.0, 0.06, 36), (100.0, 0.08, 36), (100.0, 0.10, 24)]):
        payments = _note_payments(*note, prices, rate)
        error = payments.std() * math.sqrt(2.0 / paths)
        assert abs(by_policy["note_value"].iloc[row] - payments.mean()) < 4.0 * error

    formula = call_price(1.0, 1.0, 3.0, rate, 0.22)
    call = np.maximum(prices[:, -1, 0] - 1.0, 0.0) * math.exp(-rate * 3.0)
    assert by_policy["call_formula(36)"].iloc[0] == pytest.approx(formula, rel=1e-12)
    assert abs(by_policy["call_payment(36)"].iloc[0] - formula) < 4.0 * call.std() / math.sqrt(paths)


@pytest.mark.slow
def test_worst_of_note_split_over_workers_compares_with_a_tolerance(tmp_path: Path) -> None:
    """워커에 나눠 실행해도 계약별 값은 바이트까지 같고, 합계는 문서가 권하는 `--rtol 1e-9` 안에서 같습니다.

    `by_month` 는 값을 차례로 더한 합계라서 나누는 방법이 다르면 반올림이 다릅니다. 이 예제(값 6만 개)에서는 그 차이가
    기본 규칙(상대 1e-12)을 넘습니다.
    """
    root = _results("worst-of-note", tmp_path).parents[1]
    _run(root, "-m", "uju", "run", "--jobs", "2", "--out", "out_jobs")
    _run(root, "-m", "uju", "compare", "out_jobs", "out", "--rtol", "1e-9")
    whole, split = (pd.read_parquet(root / out / "1" / "notes.by_policy.parquet") for out in ("out", "out_jobs"))
    assert split.to_numpy().tobytes() == whole.to_numpy().tobytes()
