"""`uju merge` 가 끝날 때 출력하는 알림과, `-q` 가 생략하는 진행 줄을 확인합니다.

샤드 기록의 알림은 `uju run`, `uju run --jobs`, `uju merge`, `uju retry` 가 모두 `uju.cli.report.report_manifest` 로
출력합니다. 합치는 동안의 파일별 진행 줄은 `-q` 에서 생략하고, 마지막 `[done]` 줄은 항상 출력합니다.
"""

from __future__ import annotations

from argparse import Namespace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from uju.cli import merge_cmd
from uju.cli import output as cli_output
from uju.run.manifest import EXIT_PARTIAL, FailedPolicy, Manifest
from uju.run.slices import plan_shares

STEM = "P"
RUN_ID = 3
ROWS = 4
SCENARIOS = 2
MONTHS = 3


def _part(folder: Path, policies: tuple[int, int], failed: tuple[FailedPolicy, ...] = ()) -> Path:
    """샤드 하나를 씁니다. 그 구간의 `by_policy`, 전체 크기의 집계 둘, 샤드 기록입니다."""
    target = folder / str(RUN_ID)
    target.mkdir(parents=True, exist_ok=True)
    count = policies[1] - policies[0]
    values = np.arange(policies[0], policies[1], dtype=np.float64)
    pd.DataFrame({"V": values}).to_parquet(target / f"{STEM}.by_policy.parquet")
    pd.DataFrame({"V": np.full(SCENARIOS, float(count))}).to_parquet(target / f"{STEM}.by_scenario.parquet")
    pd.DataFrame({"V": np.full(MONTHS, float(count))}).to_parquet(target / f"{STEM}.by_month.parquet")
    Manifest(
        num_scenarios=SCENARIOS,
        projection_months=MONTHS,
        run_ids=(RUN_ID,),
        policies=policies,
        scenarios=(0, SCENARIOS),
        files=plan_shares([(STEM, ROWS)], policies),
        build_digest="abc",
        failed=failed,
    ).write(folder)
    return folder


def _merge(tmp_path: Path) -> int:
    inputs = [str(tmp_path / "a"), str(tmp_path / "b")]
    return merge_cmd.run(Namespace(inputs=inputs, out=str(tmp_path / "all"), policies=None, scenarios=None, json=False))


def test_quiet_hides_the_merge_progress_but_keeps_the_done_line(tmp_path, capsys) -> None:
    """`[done]` 줄은 스크립트가 찾는 줄이므로 `-q` 에서도 출력합니다."""
    _part(tmp_path / "a", (0, 2))
    _part(tmp_path / "b", (2, ROWS))

    assert _merge(tmp_path) == 0
    loud = capsys.readouterr().out
    cli_output.set_verbosity(cli_output.QUIET)
    try:
        assert _merge(tmp_path) == 0
    finally:
        cli_output.set_verbosity(cli_output.NORMAL)
    quiet = capsys.readouterr().out

    assert f"{STEM}: policies 0:{ROWS}/{ROWS} rows" in loud
    assert "[done]" in loud and "[done]" in quiet
    assert f"{STEM}: policies" not in quiet
    assert "2 shards →" not in quiet


@pytest.mark.parametrize("quiet", [False, True])
def test_the_exit_code_does_not_depend_on_the_output_level(tmp_path, capsys, quiet: bool) -> None:
    """`-q` 여도 종료 코드는 같습니다."""
    _part(tmp_path / "a", (0, 2), (FailedPolicy(1, STEM, "KeyError: x", run_id=RUN_ID, scenarios=(0, SCENARIOS)),))
    _part(tmp_path / "b", (2, ROWS))
    if quiet:
        cli_output.set_verbosity(cli_output.QUIET)
    try:
        assert _merge(tmp_path) == EXIT_PARTIAL
    finally:
        cli_output.set_verbosity(cli_output.NORMAL)
    assert "[warning] 1 failed policies are left out of the outputs" in capsys.readouterr().err
