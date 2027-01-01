"""`uju check` 의 `run_inputs` 항목입니다. 실행에 필요한 입력 가운데 없는 것을 모두 적습니다.

없는 것마다 `[error]` 한 줄에 어디에 무엇을 적어야 하는지 있고, 종료 코드는 1 입니다. `uju init` 직후의 프로젝트에서는
이 목록이 할 일 목록입니다. 설정 파일이 없으면 `config_file` 항목이 알리므로 여기서는 적지 않습니다.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from modelfolder import write_package

from uju.build.layout import BuildFacts
from uju.cli import gate
from uju.run import preflight

ALL_KEYS = [
    "run.valuation_year",
    "run.valuation_month",
    "run.projection_months",
    "run.table_dirs",
    "run.policy_dir",
    "run.vars",
]


def _job(tmp_path: Path, **overrides) -> dict:
    tables = tmp_path / "tables"
    policies = tmp_path / "policies"
    tables.mkdir(exist_ok=True)
    policies.mkdir(exist_ok=True)
    (policies / "pol.parquet").write_bytes(b"")
    job = {
        "valuation_year": 2026,
        "valuation_month": 1,
        "projection_months": 12,
        "table_dirs": [str(tables)],
        "policy_dir": str(policies),
    }
    job.update(overrides)
    return job


def _missing(tmp_path: Path, job: dict, *, has_vars: bool = True) -> list[preflight.InputProblem]:
    return list(preflight.missing_inputs(job, has_vars, tmp_path / "uju.toml"))


# =============================================================================
# 판정: preflight.missing_inputs
# =============================================================================


def test_an_empty_run_section_lists_every_item_with_where_to_write_it(tmp_path) -> None:
    """없는 것마다 한 줄이고, 설정 항목(`[run]`, `[[run.vars]]`)과 예시 값이 있습니다."""
    problems = _missing(tmp_path, {}, has_vars=False)

    assert [problem.key for problem in problems] == ALL_KEYS
    messages = "\n".join(problem.message for problem in problems)
    assert "as in `valuation_year = 2026` (valuation year)" in messages
    assert "`valuation_month = 1`" in messages
    assert "`projection_months = 12`" in messages
    assert "`table_dirs = ['data/tables']`" in messages
    assert "`policy_dir = 'data/policies'`" in messages
    assert '`[[run.vars]]`, `name = "reserve"`, `times = [0]`' in messages
    assert str(tmp_path / "uju.toml") in problems[0].message


def test_a_complete_project_passes_with_a_summary(tmp_path, capsys) -> None:
    assert _missing(tmp_path, _job(tmp_path)) == []
    assert gate.report_run_inputs(_job(tmp_path), True, tmp_path / "uju.toml")
    assert (
        "[ok] Run inputs: valuation date 2026-01, projection 12 months, 1 table folder, 1 policy file, [[run.vars]] set"
    ) in capsys.readouterr().out


def test_a_missing_table_folder_names_the_folder(tmp_path) -> None:
    missing = tmp_path / "nowhere"
    [problem] = _missing(tmp_path, _job(tmp_path, table_dirs=[str(tmp_path / "tables"), str(missing)]))

    assert problem.key == "run.table_dirs"
    assert problem.path == str(missing)
    assert f"A folder of [run] table_dirs does not exist: {missing}" in problem.message


def test_run_and_retry_stop_on_a_missing_table_folder_but_not_on_an_empty_one(tmp_path, run_job, capsys) -> None:
    """없는 표 폴더를 건너뛰면 뒤 폴더의 표로 계산하므로 중단합니다. 빈 폴더는 바꿀 표가 없다는 뜻이라 받습니다."""
    facts = BuildFacts(tmp_path / "main.py", {})
    tables, empty, missing = tmp_path / "tables", tmp_path / "overrides", tmp_path / "overides"
    tables.mkdir()
    empty.mkdir()
    gate.gate(run_job(table_dirs=[str(empty), str(tables)]), facts)

    with pytest.raises(SystemExit) as stop:
        gate.gate(run_job(table_dirs=[str(missing), str(tables)]), facts)
    assert stop.value.code == 1
    assert f"A folder of [run] table_dirs does not exist: {missing}" in capsys.readouterr().err


def test_the_policy_folder_must_exist_and_hold_a_parquet(tmp_path) -> None:
    """계약 폴더가 없을 때와 비어 있을 때의 메시지가 다릅니다. 둘 다 `policy_dir` 항목입니다."""
    folder = tmp_path / "policies-2"
    job = _job(tmp_path, policy_dir=str(folder))

    [problem] = _missing(tmp_path, job)
    assert (problem.key, problem.path) == ("run.policy_dir", str(folder))
    assert "does not exist" in problem.message

    folder.mkdir()
    [problem] = _missing(tmp_path, job)
    assert "has no policy files (*.parquet)" in problem.message

    (folder / "a.parquet").write_bytes(b"")
    assert _missing(tmp_path, job) == []


def test_an_output_folder_blocked_by_a_file_is_reported(tmp_path) -> None:
    """출력 폴더는 없어도 됩니다(실행이 만듭니다). 그 자리나 위의 경로가 파일이면 만들 수 없습니다."""
    taken = tmp_path / "taken"
    taken.write_text("", encoding="utf-8")

    assert list(preflight.blocked_out_dir({})) == []
    assert list(preflight.blocked_out_dir({"out_dir": str(tmp_path / "new" / "out")})) == []
    assert list(preflight.blocked_out_dir({"out_dir": str(tmp_path)})) == []
    for out in (taken, taken / "sub" / "out"):
        [problem] = preflight.blocked_out_dir({"out_dir": str(out)})
        assert (problem.key, problem.path) == ("run.out_dir", str(out))
        assert f"this path is a file: {taken};" in problem.message


def test_the_check_reports_a_blocked_output_folder_but_the_list_for_the_board_does_not(tmp_path, capsys) -> None:
    """출력 폴더는 실행만 씁니다. 보드는 `missing_inputs` 에 경로가 있는 문제가 하나라도 있으면 열지 않습니다."""
    taken = tmp_path / "taken"
    taken.write_text("", encoding="utf-8")
    job = _job(tmp_path, out_dir=str(taken))

    assert _missing(tmp_path, job) == []
    assert not gate.report_run_inputs(job, True, tmp_path / "uju.toml")
    assert "[error] The output folder cannot be created" in capsys.readouterr().err


def test_missing_vars_is_its_own_item(tmp_path) -> None:
    [problem] = _missing(tmp_path, _job(tmp_path), has_vars=False)

    assert problem.key == "run.vars"
    assert "[[run.vars]] is not set" in problem.message


def test_report_writes_an_error_per_item_and_a_next_step(tmp_path, capsys) -> None:
    assert not gate.report_run_inputs({}, False, tmp_path / "uju.toml")
    err = capsys.readouterr().err
    assert err.count("[error]") == len(ALL_KEYS)
    assert "→ Fill in what is missing and run `uju check` again" in err


# =============================================================================
# `uju check`
# =============================================================================
@pytest.fixture()
def check(tmp_path, check_inputs):
    """`uju.toml` 의 내용을 정하고 `uju check` 를 실행하는 함수입니다."""

    def run(toml: str, *options: str) -> int:
        write_package(tmp_path, "mymodel", "class Model: ...\n")
        (tmp_path / "uju.toml").write_text(toml, encoding="utf-8")
        return check_inputs(tmp_path, *options)

    return run


def test_check_command_turns_a_fresh_project_into_a_todo_list(tmp_path, check, capsys) -> None:
    """`uju init` 직후처럼 표 폴더만 있으면, 빠진 항목마다 한 줄을 적고 실패합니다."""
    (tmp_path / "data" / "tables").mkdir(parents=True)
    (tmp_path / "data" / "policies").mkdir(parents=True)

    assert check("[run]\ntable_dirs = ['data/tables']\npolicy_dir = 'data/policies'\n") == 1

    err = capsys.readouterr().err
    assert "[error] [run] valuation_year is not set" in err
    assert "[error] [run] valuation_month is not set" in err
    assert "[error] [run] projection_months is not set" in err
    assert "[error] [run] policy_dir has no policy files (*.parquet)" in err
    assert "[error] [[run.vars]] is not set" in err
    assert "table_dirs" not in err


def test_check_command_passes_a_complete_project(tmp_path, check, capsys) -> None:
    (tmp_path / "data" / "tables").mkdir(parents=True)
    (tmp_path / "data" / "policies").mkdir(parents=True)
    (tmp_path / "data" / "policies" / "pol.parquet").write_bytes(b"")
    toml = (
        "[run]\nvaluation_year = 2026\nvaluation_month = 1\nprojection_months = 12\n"
        "table_dirs = ['data/tables']\npolicy_dir = 'data/policies'\n\n"
        '[[run.vars]]\nname = "RESERVE"\ntimes = [0]\n'
    )

    assert check(toml) == 0
    assert "[ok] Run inputs: valuation date 2026-01, projection 12 months" in capsys.readouterr().out


def test_check_json_carries_the_items_under_run_inputs(check, capsys) -> None:
    """`--json` 의 항목 이름은 `run_inputs` 이고, 설정 항목의 이름은 `key` 에 있습니다."""
    assert check("[run]\n", "--json") == 1

    document = json.loads(capsys.readouterr().out)
    items = [item for item in document["items"] if item["name"] == "run_inputs"]
    assert document["exit_code"] == 1
    assert [item["status"] for item in items] == ["error"] * len(ALL_KEYS)
    assert [item["key"] for item in items] == ALL_KEYS
