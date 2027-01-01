"""실행 전 점검: `[run] group_by` 의 그룹 수와 워커마다 쓰는 집계 배열의 크기.

어느 컬럼이든 적을 수 있지만, 그룹마다 하나씩 있는 `by_scenario` 와 `by_month` 배열이 가용 메모리를 넘으면 실행하기 전에
중단합니다.
"""

from __future__ import annotations

import pandas as pd
import pytest
from modelfolder import write_package

from uju import machine as uju_machine
from uju.build.layout import BuildFacts
from uju.cli import gate
from uju.run import preflight
from uju.run.groups import GroupTable

GIB = 1024**3


@pytest.fixture
def memory(monkeypatch):
    """가용 메모리를 정하는 함수입니다."""

    def _set(available: int | None):
        monkeypatch.setattr(uju_machine, "available_memory_bytes", lambda: available)

    return _set


def _policies(folder, name: str, **columns) -> None:
    folder.mkdir(exist_ok=True)
    pd.DataFrame(columns).to_parquet(folder / f"{name}.parquet")


def _memory(column: str, count: int) -> preflight.GroupMemory:
    """그룹이 `count` 개이고 기록 변수가 30개인 큰 실행입니다."""
    groups = GroupTable((column,), tuple((code,) for code in range(count)))
    outputs = [(f"OUT_{index}", 0) for index in range(30)]
    return preflight.GroupMemory(groups, num_scenarios=1000, projection_months=1212, outputs=outputs)


# =============================================================================
# 크기: 그룹 수 × 두 배열
# =============================================================================
def test_the_size_is_groups_times_both_arrays(memory) -> None:
    memory(16 * GIB)

    assert _memory("PLAN_CODE", 23).size == 23 * (1000 * 30 + 1212 * 30) * 8
    assert _memory("PLAN_CODE", 23).problem is None


def test_the_sizes_come_from_the_run_inputs() -> None:
    """`by_scenario` 는 기록 변수의 (이름, 시점)마다, `by_month` 는 이름마다 산출물의 셀이 하나입니다."""
    job = {"num_scenarios": 1000, "projection_months": 100, "vars": [["LIABILITY", 0], ["LIABILITY", 12]]}

    assert preflight.GroupMemory.of(job).size == (1000 * 2 + 100 * 1) * 8
    assert preflight.GroupMemory.of({**job, "group_by": ["PLAN_CODE"], "groups": [[1], [2]]}).size == (
        2 * (1000 * 2 + 100 * 1) * 8
    )


def test_groups_that_do_not_fit_one_worker_are_a_problem(memory) -> None:
    """계약마다 값이 다른 컬럼입니다. 그룹 50,000개의 집계 배열은 24.7 GB 라 메모리 16 GiB 를 넘습니다."""
    memory(16 * GIB)

    problem = _memory("POLICY_NUMBER", 50_000).problem

    assert "POLICY_NUMBER: 50000 groups" in problem
    assert "by_policy" in problem


def test_without_memory_information_there_is_no_judgement(memory) -> None:
    memory(None)

    assert _memory("POLICY_NUMBER", 50_000).problem is None


# =============================================================================
# 보고
# =============================================================================
def test_the_report_says_nothing_without_groups(capsys) -> None:
    assert gate.report_groups(preflight.GroupMemory(GroupTable(), 1000, 1212, [("OUT", 0)]))
    assert capsys.readouterr().out == ""


def test_the_report_prints_the_count_and_the_size(memory, capsys) -> None:
    memory(16 * GIB)

    assert gate.report_groups(_memory("PLAN_CODE", 23))
    assert (
        "[ok] Aggregation groups PLAN_CODE: 23 groups, aggregation arrays per worker 11.6 MB" in capsys.readouterr().out
    )


def test_the_gate_stops_on_groups_that_do_not_fit(tmp_path, memory, run_job, capsys) -> None:
    memory(GIB // 2)
    job = run_job(
        num_scenarios=1000,
        projection_months=1212,
        group_by=["POLICY_NUMBER"],
        groups=[[code] for code in range(50_000)],
    )

    with pytest.raises(SystemExit):
        gate.gate(job, BuildFacts(tmp_path / "main.py", {}))

    assert "POLICY_NUMBER: 50000 groups" in capsys.readouterr().err


# =============================================================================
# `uju check`
# =============================================================================
@pytest.fixture
def check_groups(tmp_path, check_inputs):
    """`[run] group_by` 를 정하고 `uju check` 를 실행하는 함수입니다. 계약 파일은 `policies` 에 있습니다."""

    def check(column: str) -> int:
        write_package(tmp_path, "mymodel", "class Model: ...\n")
        (tmp_path / "tables").mkdir()
        (tmp_path / "uju.toml").write_text(
            "[run]\nvaluation_year = 2026\nvaluation_month = 1\nprojection_months = 12\nnum_scenarios = 2\n"
            f"table_dirs = ['tables']\npolicy_dir = 'policies'\ngroup_by = ['{column}']\n"
            '[[run.vars]]\nname = "LIABILITY"\ntime = 0\n',
            encoding="utf-8",
        )
        return check_inputs(tmp_path)

    return check


def test_check_command_fails_on_a_missing_group_column(tmp_path, check_groups, capsys) -> None:
    _policies(tmp_path / "policies", "a", PLAN_CODE=[1, 2])

    assert check_groups("REGION") == 1
    assert "has no aggregation columns: REGION" in capsys.readouterr().err


def test_check_command_reports_the_group_count(tmp_path, check_groups, capsys, memory) -> None:
    memory(16 * GIB)
    _policies(tmp_path / "policies", "a", PLAN_CODE=[1, 2, 2])

    assert check_groups("PLAN_CODE") == 0
    assert "[ok] Aggregation groups PLAN_CODE: 2 groups" in capsys.readouterr().out
