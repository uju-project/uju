"""`examples/` 의 예제 모델을 README 의 순서대로 실행합니다.

예제를 임시 폴더에 복사해 입력을 만들고 `uju check` 와 `uju run` 을 실행한 뒤, 결과를 NumPy 로 따로 계산한 값과
비교합니다.
"""

from __future__ import annotations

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


def _results(name: str, tmp_path: Path) -> Path:
    """예제 `name` 을 README 의 순서대로 실행하고 결과 폴더를 돌려줍니다."""
    if not (EXAMPLES / name).is_dir():
        pytest.skip(f"examples/{name} 이 없습니다")
    root = tmp_path / name
    shutil.copytree(EXAMPLES / name, root, ignore=shutil.ignore_patterns("data", "out", "build", "__pycache__"))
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
