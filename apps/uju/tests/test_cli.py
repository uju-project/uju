"""`uju` 명령의 모양, 서브커맨드의 앞뒤에 적는 전역 옵션, 종료 코드입니다."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from clirules import surface, violations
from snapshotfile import assert_snapshot

from uju import config
from uju.cli import main as cli_main
from uju.cli import output
from uju.cli.args import split_names

SNAPSHOT = Path(__file__).parent / "snapshots" / "cli_surface.txt"


def uju(*argv: object) -> int:
    return cli_main.main([str(token) for token in argv])


def assert_usage_error(*argv: object) -> None:
    with pytest.raises(SystemExit) as stopped:
        uju(*argv)
    assert stopped.value.code == 2


def test_the_commands_follow_the_rules() -> None:
    assert violations(cli_main.build_parser()) == []


def test_the_commands_match_the_snapshot() -> None:
    assert_snapshot(SNAPSHOT, surface(cli_main.build_parser()))


def test_the_version_is_printed_without_numpy() -> None:
    """모든 명령이 파서를 만듭니다. 명령 모듈이 맨 위에서 numpy 를 import 하면 모든 명령이 늦게 시작합니다."""
    script = "import sys\nfrom uju.cli.main import build_parser\nbuild_parser()\nprint('numpy' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True)
    assert done.stdout == "False\n"


@pytest.mark.parametrize(
    ("text", "names"), [("A,B", ["A", "B"]), (" A , B ,", ["A", "B"]), ("A", ["A"]), ("", []), (None, [])]
)
def test_names_are_separated_by_commas(text, names) -> None:
    assert split_names(text) == names


# =============================================================================
# 작업 폴더 `-C`
# =============================================================================
@pytest.mark.parametrize(
    "argv",
    [
        ["-C", "FOLDER", "config", "show"],
        ["config", "--directory", "FOLDER", "show"],
        ["config", "show", "-C", "FOLDER"],
        ["-C", "FOLDER", "config", "show", "-C", "FOLDER"],
    ],
)
def test_the_directory_is_accepted_before_and_after_the_subcommand(argv, tmp_path) -> None:
    assert uju(*[tmp_path if token == "FOLDER" else token for token in argv]) == 0
    assert config.app_root() == tmp_path


def test_a_directory_may_stand_between_two_positionals(tmp_path) -> None:
    args = cli_main.build_parser().parse_args(["merge", "a", "-C", str(tmp_path), "b", "--out", "merged"])
    assert args.inputs == ["a", "b"]


def test_two_different_directories_are_a_usage_error(tmp_path, capsys) -> None:
    assert_usage_error("-C", tmp_path, "config", "show", "-C", tmp_path / "other")
    assert "-C/--directory was given different folders" in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv", [["--dir", "FOLDER", "config", "show"], ["config", "show", "--ra"], ["cache", "show", "--js"]]
)
def test_an_abbreviated_option_is_a_usage_error(argv) -> None:
    assert_usage_error(*argv)


# =============================================================================
# 출력 수준 `-q`, `-v`
# =============================================================================
@pytest.mark.parametrize(
    ("argv", "level"),
    [
        (["config", "show"], output.NORMAL),
        (["-q", "config", "show"], output.QUIET),
        (["config", "-q", "show", "-q"], output.QUIET),
        (["config", "show", "-v"], output.VERBOSE),
        (["-v", "config", "show", "-vv"], 3),
    ],
)
def test_the_output_level_is_collected_from_every_place(argv, level, tmp_path) -> None:
    output.set_verbosity(output.VERBOSE)
    assert uju("-C", tmp_path, *argv) == 0
    assert output.verbosity() == level


@pytest.mark.parametrize("argv", [["-q", "-v", "config", "show"], ["-q", "config", "show", "-v"]])
def test_quiet_and_verbose_together_are_a_usage_error(argv, capsys) -> None:
    assert_usage_error(*argv)
    assert "-q/--quiet and -v/--verbose cannot be combined" in capsys.readouterr().err


# =============================================================================
# 종료 코드
# =============================================================================
@pytest.fixture()
def failing(monkeypatch, tmp_path):
    """명령이 그 예외로 끝난 `uju` 를 실행하고 종료 코드를 반환하는 함수입니다."""

    def run(failure: BaseException, *options: str) -> int:
        def command(_args: object) -> int:
            raise failure

        monkeypatch.setattr(cli_main, "_run", command)
        return uju("-C", tmp_path, *options, "config", "show")

    return run


@pytest.mark.parametrize("failure", [ValueError("no table"), KeyError("no table"), SystemExit("no table")])
def test_an_expected_error_is_one_line_and_exit_code_1(failing, failure, capsys) -> None:
    assert failing(failure) == 1
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", "[failed] no table\n")


def test_verbose_also_prints_the_traceback_of_an_expected_error(failing, capsys) -> None:
    assert failing(ValueError("no table"), "-v") == 1
    assert "Traceback" in capsys.readouterr().err


def test_ctrl_c_is_one_line_and_exit_code_130(failing, capsys) -> None:
    assert failing(KeyboardInterrupt()) == 130
    captured = capsys.readouterr()
    assert captured.err.startswith("[failed] Interrupted by Ctrl-C") and "Traceback" not in captured.err


@pytest.mark.parametrize("code", [2, 3, None])
def test_an_exit_code_passes_through(failing, code) -> None:
    with pytest.raises(SystemExit) as stopped:
        failing(SystemExit(code))
    assert stopped.value.code == code


def test_an_unexpected_error_keeps_its_traceback(failing) -> None:
    with pytest.raises(ZeroDivisionError):
        failing(ZeroDivisionError())
