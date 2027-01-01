"""`uju run` 이 끝날 때의 `[done]` 줄, `-q` 가 생략하는 줄, 계약별 로그를 확인합니다.

- 끝나면 stdout 에 `[done] N policies, K failed, outputs <폴더>, Ns` 한 줄이 있습니다.
- `-q` 는 자식 `main.py` 의 콘솔 로그도 WARNING 이상만 출력합니다.
- 계약마다 한 줄인 로그는 `run.log` 에만 씁니다. 콘솔에는 진행 요약만 있습니다.
"""

from __future__ import annotations

import pytest
from modelfolder import write_work_folder

MODEL_SOURCE = """from uju import Uju


class Model(Uju):
    @property
    def premium(self) -> float:
        return self.policy_field("PREMIUM", default=0.0)

    def out(self, t: int) -> float:
        return self.premium * 2.0 + t
"""
ROWS = 5


@pytest.mark.slow
def test_run_ends_with_a_done_line_and_quiet_leaves_only_that_line(tmp_path) -> None:
    work = write_work_folder(
        tmp_path, MODEL_SOURCE, vars={"out": [0]}, policies={"P": {"PREMIUM": [100.0] * ROWS}}, projection_months=3
    )
    out = tmp_path / "out"
    done_line = f"[done] {ROWS} policies, 0 failed, outputs {out}, "

    def policies_logged() -> int:
        return (out / "run.log").read_text(encoding="utf-8").count("done, elapsed=")

    normal = work.uju("run").stdout
    assert [line.startswith(done_line) for line in normal.splitlines() if line.startswith("[done]")] == [True]
    assert "progress " in normal and "done, elapsed=" not in normal
    assert policies_logged() == ROWS

    quiet = work.uju("-q", "run").stdout
    assert [line.startswith(done_line) for line in quiet.splitlines() if line.strip()] == [True]
    assert policies_logged() == ROWS
