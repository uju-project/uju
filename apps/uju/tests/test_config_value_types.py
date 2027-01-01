"""설정 값의 자료형과 범위를 확인합니다.

값을 다른 자료형으로 바꾸어 받지 않습니다. `projection_months = 12.5` 나 `run_ids = 1` 은 오류입니다. `uju config check`
와 `uju check` 가 같은 오류를 적고, 다른 명령은 설정을 읽을 때 `[failed]` 한 줄로 중단합니다.
"""

from __future__ import annotations

import pytest

from uju import config as uju_config
from uju.cli import config_cmd
from uju.cli import output as cli_output

#: 설정 줄과, 오류 메시지에 있어야 하는 항목 이름입니다.
REJECTED = [
    ("projection_months = 12.5", "projection_months"),
    ('valuation_year = "2026"', "valuation_year"),
    ('num_scenarios = "1"', "num_scenarios"),
    ("num_scenarios = true", "num_scenarios"),
    ("run_ids = 1", "run_ids"),
    ('run_ids = "1"', "run_ids"),
    ("valuation_month = 13", "valuation_month"),
    ("valuation_month = 0", "valuation_month"),
    ("projection_months = 0", "projection_months"),
    ("num_scenarios = 0", "num_scenarios"),
    ("run_ids = [0]", "run_ids"),
    ("table_dirs = 'data/tables'", "table_dirs"),
]


@pytest.mark.parametrize(("line", "key"), REJECTED)
def test_a_wrong_type_or_range_stops_where_the_value_is_read(edit_config, line, key) -> None:
    edit_config(f"[run]\n{line}\n")

    with pytest.raises(ValueError) as caught:
        uju_config.get_settings()

    assert key in str(caught.value)


@pytest.mark.parametrize(("line", "key"), REJECTED)
def test_config_check_says_the_same_thing(edit_config, capsys, line, key) -> None:
    """`uju config check` 가 그 값을 `[error]` 로 적고 종료 코드 1 입니다."""
    edit_config(f"[run]\n{line}\n")

    with cli_output.json_output(True) as report, cli_output.check_section("config_file"):
        status = config_cmd.check()
    capsys.readouterr()

    assert status == 1
    [item] = [item for item in report.items if item["status"] == "error"]
    assert item["kind"] == "invalid_value"
    assert key in item["message"]


def test_a_sound_run_section_passes(edit_config) -> None:
    edit_config(
        "[run]\n"
        "valuation_year = 2026\n"
        "valuation_month = 8\n"
        "projection_months = 1212\n"
        "num_scenarios = 2\n"
        "run_ids = [7]\n"
        "table_dirs = ['../shared/tables']\n"
    )

    settings = uju_config.get_settings()

    assert settings.run_valuation_month == 8
    assert settings.run_projection_months == 1212
    assert settings.run_run_ids == (7,)
    assert settings.run_table_dirs == ("../shared/tables",)


def test_an_empty_value_is_still_unset(edit_config) -> None:
    """빈 문자열은 값을 적지 않은 것과 같습니다."""
    edit_config('[run]\nprojection_months = ""\n')

    assert uju_config.get_settings().run_projection_months is None
