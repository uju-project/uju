"""`uju check` 의 `build_vars` 항목입니다. `[[run.vars]]` 의 오류를 `uju build` 와 같은 함수로 찾습니다.

`times = "0,6"` 처럼 문자열이거나 `time` 과 `times` 를 함께 적은 항목은 `[error]` 입니다. `uju build` 와 `uju run` 은
같은 항목에서 중단합니다(`uju.build.vars.configured_vars`).
"""

from __future__ import annotations

import pytest

from uju.cli import output as cli_output
from uju.cli.check import inputs

HEAD = """[run]
valuation_year = 2026
valuation_month = 1
projection_months = 12
"""


@pytest.fixture()
def write_vars(edit_config):
    """`[[run.vars]]` 만 바꾸는 함수입니다."""
    return lambda vars_block: edit_config(HEAD + vars_block)


def _report() -> tuple[int, list[dict], tuple]:
    """(오류의 수, `build_vars` 의 항목들, 읽은 기록 변수)를 반환합니다."""
    run_inputs = inputs.RunInputs.read()
    with cli_output.json_output(True) as report, cli_output.tally() as counts, cli_output.check_section("build_vars"):
        inputs.report_build_vars(run_inputs)
    return counts["error"], list(report.items), run_inputs.outputs


def test_a_string_times_is_an_error(write_vars, capsys) -> None:
    write_vars('[[run.vars]]\nname = "RESERVE"\ntimes = "0,6"\n')

    errors, items, outputs = _report()
    capsys.readouterr()

    assert errors == 1
    assert [item["name"] for item in items if item["status"] == "error"] == ["build_vars"]
    assert outputs == ()


def test_two_time_keys_in_one_entry_is_an_error(write_vars, capsys) -> None:
    write_vars('[[run.vars]]\nname = "RESERVE"\ntime = 0\ntimes = [0, 6]\n')

    errors, items, _outputs = _report()
    capsys.readouterr()

    assert errors == 1
    assert [item["name"] for item in items if item["status"] == "error"] == ["build_vars"]


def test_a_sound_block_passes_and_returns_the_outputs(write_vars, capsys) -> None:
    """오류가 없으면 `[ok]` 이고 기록 변수를 읽어 반환합니다."""
    write_vars('[[run.vars]]\nname = "RESERVE"\ntimes = [0, 6]\n')

    errors, _items, outputs = _report()
    capsys.readouterr()

    assert errors == 0
    assert outputs == (("RESERVE", 0), ("RESERVE", 6))


def test_no_block_at_all_is_left_to_the_run_inputs_check(write_vars, capsys) -> None:
    """`[[run.vars]]` 가 없는 것은 `run_inputs` 항목이 알리므로 여기서는 적지 않습니다."""
    write_vars("")

    errors, items, outputs = _report()
    capsys.readouterr()

    assert errors == 0
    assert items == []
    assert outputs == ()
