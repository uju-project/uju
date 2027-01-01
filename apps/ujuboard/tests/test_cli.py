"""`ujuboard` 명령의 모양과, 서브커맨드를 생략하면 실행하는 `serve` 입니다.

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
from ujuboard.cli import export_cmd, main, serve_cmd

SNAPSHOT = Path(__file__).parent / "snapshots" / "cli_surface.txt"


def ujuboard(*argv: object) -> int:
    return main.main([str(token) for token in argv])


@pytest.fixture()
def served(monkeypatch) -> list[argparse.Namespace]:
    """서버를 시작하지 않는 `serve` 가 받은 인자입니다."""
    seen: list[argparse.Namespace] = []
    monkeypatch.setattr(serve_cmd, "run", lambda args: seen.append(args) or 0)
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
    ("argv", "port"),
    [
        ([], None),
        (["-C", "FOLDER"], None),
        (["-C", "FOLDER", "--port", "8123"], 8123),
        (["model.ujuview", "--port", "8123"], 8123),
        (["serve", "--port", "8123"], 8123),
    ],
)
def test_the_default_command_is_serve(argv, port, tmp_path, served) -> None:
    assert ujuboard(*[tmp_path if token == "FOLDER" else token for token in argv]) == 0
    assert [(args.command, args.port) for args in served] == [("serve", port)]


@pytest.mark.parametrize("name", ["serve", "export"])
def test_a_folder_named_like_a_command_is_a_folder(name, tmp_path, monkeypatch, served) -> None:
    (tmp_path / name).mkdir()
    monkeypatch.chdir(tmp_path)
    assert ujuboard("-C", name) == 0
    assert [args.command for args in served] == ["serve"]
    assert config.app_root() == tmp_path / name


def test_a_missing_work_folder_is_a_failure(tmp_path, served, capsys) -> None:
    assert ujuboard("-C", tmp_path / "missing") == 1
    assert capsys.readouterr().err.startswith("[failed] ")
    assert served == []


def test_a_missing_model_folder_is_a_failure(tmp_path, served, capsys) -> None:
    assert ujuboard("--model", tmp_path / "missing") == 1
    assert capsys.readouterr().err == f"[failed] --model folder not found: {tmp_path / 'missing'}\n"
    assert served == []


@pytest.mark.parametrize("argv", [["-C", "a", "serve", "-C", "b"], ["-q", "serve", "-v"], ["export"]])
def test_a_usage_error_runs_nothing(argv, served) -> None:
    with pytest.raises(SystemExit) as stopped:
        ujuboard(*argv)
    assert stopped.value.code == 2
    assert served == []


def test_quiet_is_accepted_without_a_command(tmp_path, served) -> None:
    assert ujuboard("-C", tmp_path, "-q") == 0
    assert output.verbosity() == output.QUIET


@pytest.mark.parametrize(("command", "argv"), [(serve_cmd, []), (export_cmd, ["export", "--out", "values.csv"])])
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
