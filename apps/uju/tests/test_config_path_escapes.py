"""큰따옴표로 적은 경로의 백슬래시가 이스케이프로 읽히면 그 항목과 고칠 방법을 적습니다.

`"D:\\tables\\base"` 의 `\\t` 와 `\\b` 는 유효한 이스케이프이므로 TOML 파싱은 성공하고, 경로는 탭과 백스페이스가 든 다른
문자열입니다. `uju config check` 와 실행 전 점검이 경로를 repr 로 적고 작은따옴표
안내(:data:`uju.config.PATH_QUOTE_HINT`)를 붙입니다.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from uju import config as uju_config
from uju import configcheck
from uju.cli import config_cmd
from uju.cli import output as cli_output
from uju.run import preflight

#: TOML 원문 그대로입니다. 백슬래시 뒤가 모두 유효한 이스케이프라 tomllib 이 오류 없이 읽습니다.
ESCAPED_TABLES = '"D:\\tables\\base"'
ESCAPED_POLICIES = '"D:\\new\\folder"'


def test_the_value_really_parses_into_control_characters(edit_config) -> None:
    """파싱 오류가 없으므로 `parse_config` 의 안내가 나오지 않습니다."""
    edit_config(f"[run]\npolicy_dir = {ESCAPED_POLICIES}\n")

    assert uju_config.load_config()["run"]["policy_dir"] == "D:\new\folder"


@pytest.mark.parametrize(
    ("line", "key"),
    [
        (f"table_dirs = [{ESCAPED_TABLES}]", "run.table_dirs"),
        (f"policy_dir = {ESCAPED_POLICIES}", "run.policy_dir"),
        ('out_dir = "D:\\results\\run"', "run.out_dir"),
    ],
)
def test_config_check_names_the_escaped_path(edit_config, capsys, line, key) -> None:
    """`uju config check` 가 그 항목을 `[error]` 로 적고 작은따옴표 안내를 붙입니다. 종료 코드 1 입니다."""
    edit_config(f"[run]\n{line}\n")

    with cli_output.json_output(True) as report, cli_output.check_section("config_file"):
        status = config_cmd.check()
    capsys.readouterr()

    assert status == 1
    [item] = [item for item in report.items if item["status"] == "error"]
    assert item["kind"] == "escaped_path"
    assert key in item["message"]
    assert uju_config.PATH_QUOTE_HINT in item["message"]


def test_single_quoted_paths_pass(edit_config) -> None:
    """작은따옴표로 적은 경로는 통과합니다."""
    edit_config("[run]\ntable_dirs = ['D:\\tables\\base']\npolicy_dir = 'D:\\new\\folder'\n")

    assert configcheck.escaped_path_problem() is None


def test_preflight_shows_the_path_as_written_and_the_hint() -> None:
    """`uju check` 와 `uju run` 의 `… does not exist` 줄이 경로를 repr 로 적고 안내를 붙입니다."""
    job = {"table_dirs": ["D:\tables\base"], "policy_dir": "D:\new\folder"}

    problems = preflight.missing_inputs(job, True, Path("uju.toml"))
    messages = [problem.message for problem in problems if problem.path]

    assert len(messages) == 2
    for message in messages:
        assert "\n" not in message.split("; ")[0]
        assert uju_config.PATH_QUOTE_HINT in message
    assert repr("D:\tables\base") in messages[0]
    assert repr("D:\new\folder") in messages[1]


def test_preflight_keeps_plain_missing_folders_short() -> None:
    """제어 문자가 없는 경로는 예전 문구 그대로입니다."""
    [problem] = preflight.missing_table_dirs({"table_dirs": ["/no/such/folder"]})

    assert "/no/such/folder" in problem.message
    assert uju_config.PATH_QUOTE_HINT not in problem.message
