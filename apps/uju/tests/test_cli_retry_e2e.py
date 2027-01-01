"""작은 모델을 실행하고, 실패한 계약 하나를 `uju retry` 로 고칩니다.

모델은 계약마다 표에서 요율 하나를 `default=` 없이 읽습니다. 둘째 계약의 키가 표에 없어 그 계약이 실패합니다. 표에 키를
더하고 재시도하면 값이 채워집니다.

고친 폴더의 값은 전체를 다시 실행한 값과 같습니다. `by_policy` 는 바이트까지 같고, `by_scenario` 와 `by_month` 는 더하는
순서가 달라 상대 차가 1e-15 이내입니다. 명령의 다른 경우들은 `test_cli_retry.py` 가 확인합니다.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from modelfolder import write_work_folder
from numpy.testing import assert_allclose, assert_array_equal

from uju.run.manifest import EXIT_PARTIAL, read_manifest
from uju.run.retry import RETRY_DIRNAME, RETRY_LOG_FILENAME

MODEL_SOURCE = """from uju import Uju


class Model(Uju):
    @property
    def key(self) -> int:
        return self.policy_field("KEY", default=0)

    @property
    def rate(self) -> float:
        return self.table_lookup("RATES", self.key, "RATE")

    def out(self, t: int) -> float:
        return self.rate * 100.0 + t
"""


def _rates(*keys: int) -> pd.DataFrame:
    return pd.DataFrame({"KEY": keys, "RATE": [key / 10.0 for key in keys]}).set_index("KEY")


def _final(text: str) -> str:
    lines = [line for line in text.splitlines() if line.startswith(("[done]", "[skip]", "[failed]"))]
    assert len(lines) == 1, text
    return lines[0]


@pytest.mark.slow
def test_retry_fills_the_failed_policy_and_matches_a_whole_run(tmp_path) -> None:
    work = write_work_folder(
        tmp_path,
        MODEL_SOURCE,
        vars={"out": [0]},
        policies={"P": {"KEY": [1, 9, 3]}},
        tables={"RATES": _rates(1, 2, 3)},
        num_scenarios=2,
        projection_months=3,
    )
    out = tmp_path / "out"

    # 1. 둘째 계약이 표 조회에서 실패하고 나머지는 계산합니다.
    work.uju("run", code=EXIT_PARTIAL)
    [failure] = read_manifest(out).failed
    assert (failure.stem, failure.policy_id) == ("P", 1) and "RATES" in failure.detail
    assert np.isnan(work.output("by_policy")["out"]).tolist() == [False, True, False]

    # 2. 표를 고치지 않고 재시도하면 같은 계약이 다시 실패합니다. 산출물은 그대로이고 종료 코드 3 입니다.
    again = work.uju("retry", str(out), code=EXIT_PARTIAL)
    assert _final(again.stdout).startswith("[done] Retried 1: 0 succeeded, 1 failed again")
    assert "RATES" in again.stderr
    assert [(item.stem, item.policy_id) for item in read_manifest(out).failed] == [("P", 1)]
    assert np.isnan(work.output("by_policy")["out"]).tolist() == [False, True, False]
    assert not (out / RETRY_DIRNAME).exists()
    assert (out / RETRY_LOG_FILENAME).is_file()

    # 3. 표를 고치고 `--out` 으로 사본을 만듭니다. 대상 폴더는 바뀌지 않습니다.
    work.write_table("RATES", _rates(1, 2, 3, 9))
    copied = work.uju("retry", str(out), "--out", str(tmp_path / "copy"))
    assert _final(copied.stdout).startswith("[done] Retried 1: 1 succeeded, 0 failed again")
    assert read_manifest(tmp_path / "copy").failed == ()
    assert len(read_manifest(out).failed) == 1

    # 4. 대상 폴더를 고칩니다.
    fixed = work.uju("retry", str(out))
    assert _final(fixed.stdout).startswith("[done] Retried 1: 1 succeeded, 0 failed again")
    patched = read_manifest(out)
    assert patched.failed == () and patched.whole and not patched.patch

    # 5. 고친 표로 전체를 다시 실행한 결과와 비교합니다.
    work.uju("run", "--out", str(tmp_path / "whole"))
    for folder in ("out", "copy"):
        assert_array_equal(work.output("by_policy", out=folder), work.output("by_policy", out="whole"))
        for part in ("by_scenario", "by_month"):
            assert_allclose(work.output(part, out=folder), work.output(part, out="whole"), rtol=1e-15)

    # 6. 고친 폴더는 샤드이므로 `uju merge` 로 합칠 수 있습니다.
    work.uju("merge", str(out), "--out", str(tmp_path / "merged"))
    assert_array_equal(work.output("by_policy", out="merged"), work.output("by_policy", out="whole"))

    # 7. 실패가 없는 폴더의 재시도는 할 일이 없습니다.
    assert _final(work.uju("retry", str(out)).stdout).startswith("[skip]")
