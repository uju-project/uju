"""`ujuboard` 명령의 모양과, 서브커맨드 없이 시작하는 보드입니다.

전역 옵션과 종료 코드는 `uju` 와 같은 코드를 쓰므로 여기서는 보드가 그 코드를 부르는지만 확인합니다.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import pytest
from clirules import surface, violations
from snapshotfile import assert_snapshot

from uju import config, console
from uju.cli import output
from ujuboard.cli import export_cmd, main, serve

SNAPSHOT = Path(__file__).parent / "snapshots" / "cli_surface.txt"


def ujuboard(*argv: object) -> int:
    return main.main([str(token) for token in argv])


@pytest.fixture()
def served(monkeypatch) -> list[argparse.Namespace]:
    """서버를 시작하지 않는 보드가 받은 인자입니다."""
    seen: list[argparse.Namespace] = []
    monkeypatch.setattr(serve, "run", lambda args: seen.append(args) or 0)
    return seen


def test_the_commands_follow_the_rules() -> None:
    assert violations(main.build_parser()) == []


def test_the_commands_match_the_snapshot() -> None:
    assert_snapshot(SNAPSHOT, surface(main.build_parser()))


def test_the_parser_is_built_without_numpy() -> None:
    script = "import sys\nfrom ujuboard.cli.main import build_parser\nbuild_parser()\nprint('numpy' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True)
    assert done.stdout == "False\n"


@pytest.mark.parametrize(
    ("argv", "port", "view"),
    [
        ([], None, None),
        (["-C", "FOLDER"], None, None),
        (["-C", "FOLDER", "--port", "8123"], 8123, None),
        (["case.ujuview", "--port", "8123"], 8123, "case.ujuview"),
        (["--port", "8123", "case.ujuview", "-C", "FOLDER"], 8123, "case.ujuview"),
    ],
)
def test_the_board_starts_without_a_subcommand(argv, port, view, tmp_path, served) -> None:
    assert ujuboard(*[tmp_path if token == "FOLDER" else token for token in argv]) == 0
    assert [(args.port, args.view) for args in served] == [(port, view)]


def test_a_folder_named_like_a_command_is_a_folder(tmp_path, monkeypatch, served) -> None:
    (tmp_path / "export").mkdir()
    monkeypatch.chdir(tmp_path)
    assert ujuboard("-C", "export") == 0
    assert len(served) == 1
    assert config.app_root() == tmp_path / "export"


def test_an_export_reads_its_own_view_file(monkeypatch) -> None:
    seen: list[argparse.Namespace] = []
    monkeypatch.setattr(export_cmd, "run", lambda args: seen.append(args) or 0)
    assert ujuboard("-q", "export", "case.ujuview", "--out", "values.csv") == 0
    assert [(args.view, args.out) for args in seen] == [("case.ujuview", "values.csv")]


def test_a_missing_work_folder_is_a_failure(tmp_path, served, capsys) -> None:
    assert ujuboard("-C", tmp_path / "missing") == 1
    assert capsys.readouterr().err.startswith("[failed] ")
    assert served == []


def test_a_missing_model_folder_is_a_failure(tmp_path, served, capsys) -> None:
    assert ujuboard("--model", tmp_path / "missing") == 1
    assert capsys.readouterr().err == f"[failed] --model folder not found: {tmp_path / 'missing'}\n"
    assert served == []


@pytest.mark.parametrize(
    "argv",
    [
        ["-C", "a", "-C", "b"],
        ["-q", "-v"],
        ["export"],
        ["--port", "8123", "export", "--out", "values.csv"],
        ["--host", "0.0.0.0", "export", "--out", "values.csv"],
        ["a.ujuview", "b.ujuview"],
        ["a.ujuview", "export", "--out", "values.csv"],
    ],
)
def test_a_usage_error_runs_nothing(argv, served) -> None:
    with pytest.raises(SystemExit) as stopped:
        ujuboard(*argv)
    assert stopped.value.code == 2
    assert served == []


def test_quiet_is_accepted_without_a_command(tmp_path, served) -> None:
    assert ujuboard("-C", tmp_path, "-q") == 0
    assert output.verbosity() == output.QUIET


@pytest.mark.parametrize(("command", "argv"), [(serve, []), (export_cmd, ["export", "--out", "values.csv"])])
def test_ctrl_c_is_one_line_and_exit_code_130(command, argv, tmp_path, monkeypatch, capsys) -> None:
    def interrupted(_args: argparse.Namespace) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(command, "run", interrupted)
    assert ujuboard("-C", tmp_path, *argv) == 130
    captured = capsys.readouterr()
    assert captured.err.startswith("[failed] Interrupted by Ctrl-C") and "Traceback" not in captured.err


def test_the_console_is_configured_before_the_help_is_printed(monkeypatch, capsys) -> None:
    printed_before: list[str] = []
    monkeypatch.setattr(console, "configure_console", lambda: printed_before.append(capsys.readouterr().out))
    with pytest.raises(SystemExit):
        ujuboard("--version")
    assert printed_before == [""]
    assert capsys.readouterr().out.startswith("ujuboard ")
