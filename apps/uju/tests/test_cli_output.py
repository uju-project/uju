"""출력 수준에 따라 달라지는 것은 사람이 읽는 줄뿐입니다. 명령의 답, `--json` 문서, 종료 코드는 같습니다."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

from uju import machine
from uju.cli import args, output
from uju.cli.main import main


def uju(*argv: object) -> int:
    return main([str(token) for token in argv])


# =============================================================================
# 메시지 태그
# =============================================================================
def test_every_tag_has_one_stream(capsys) -> None:
    for line in (output.narrate, output.ok, output.info, output.skip, output.done):
        line("message")
    assert capsys.readouterr() == ("message\n[ok] message\n[info] message\n[skip] message\n[done] message\n", "")

    for line in (output.warn, output.error, output.fail):
        line("message")
    assert capsys.readouterr() == ("", "[warning] message\n[error] message\n[failed] message\n")


def test_quiet_keeps_the_ending_and_the_problems(capsys) -> None:
    output.set_verbosity(output.QUIET)
    for line in (output.narrate, output.ok, output.info, output.skip, output.done, output.warn, output.error):
        line("message")
    assert capsys.readouterr() == ("[done] message\n", "[warning] message\n[error] message\n")


@pytest.mark.parametrize("level", [output.QUIET, output.NORMAL])
def test_details_are_printed_only_with_verbose(level, capsys) -> None:
    output.set_verbosity(level)
    output.detail("message")
    assert capsys.readouterr().out == ""
    output.set_verbosity(output.VERBOSE)
    output.detail("message")
    assert capsys.readouterr().out == "message\n"


def test_verbose_shows_the_memory_budget_of_the_given_jobs(capsys, monkeypatch) -> None:
    monkeypatch.setattr(machine, "memory_budget_jobs", lambda data_bytes=None: 8)
    assert args.resolve_jobs(2) == 2
    assert capsys.readouterr().out == ""
    output.set_verbosity(output.VERBOSE)
    assert args.resolve_jobs(2) == 2
    assert "the current budget is 8" in capsys.readouterr().out


# =============================================================================
# 명령
# =============================================================================
def test_the_json_document_is_the_same_at_every_level(tmp_path, capsys) -> None:
    documents = []
    for options in ([], ["-q"], ["-v"]):
        assert uju("-C", tmp_path, *options, "config", "show", "--json") == 0
        documents.append(json.loads(capsys.readouterr().out))
    assert documents[0]["settings"]
    assert documents[0] == documents[1] == documents[2]


def test_the_exit_code_is_the_same_when_quiet(tmp_path) -> None:
    """설정 파일이 없습니다. `show` 는 없다고 알리는 것이 답이고, `check` 는 실패입니다."""
    for options in ([], ["-q"]):
        assert uju("-C", tmp_path, *options, "config", "show") == 0
        assert uju("-C", tmp_path, *options, "config", "show", "--raw") == 0
        assert uju("-C", tmp_path, *options, "config", "check") == 1


def test_quiet_keeps_the_answer_of_a_command(tmp_path, capsys) -> None:
    assert uju("-C", tmp_path, "-q", "config", "show") == 0
    out = capsys.readouterr().out
    assert "[model]" in out and "[build]" in out


@pytest.fixture()
def model_folder(tmp_path):
    """`uju init` 으로 만든 모델 폴더입니다."""
    folder = tmp_path / "output_model"
    assert uju("-q", "init", folder) == 0
    return folder


def test_quiet_hides_the_progress_of_building_and_publishing(model_folder, tmp_path, capsys) -> None:
    capsys.readouterr()
    index = ("-C", model_folder, "index")
    assert uju(*index) == uju("-q", *index) == 0
    *progress, first, quiet = capsys.readouterr().out.splitlines()
    assert progress and first == quiet and quiet.startswith("[done] Built the index")

    assert uju("-q", "--model", model_folder, "publish", "--out", tmp_path / "models") == 0
    done, *path = capsys.readouterr().out.splitlines()
    assert done.startswith("[done]")
    # `uju.toml` 에 적을 `[model] path` 는 명령의 답입니다.
    assert any(line.strip().startswith("path = ") for line in path)


# =============================================================================
# 오류와 종료 코드
# =============================================================================
def test_a_refusal_by_the_operating_system_is_one_failed_line(tmp_path, capsys) -> None:
    """폴더 자리에 파일을 주는 것처럼 운영체제가 거절한 일은 `[failed]` 한 줄입니다. 까닭과 경로만 적습니다."""
    taken = tmp_path / "taken"
    taken.write_text("", encoding="utf-8")

    assert uju("init", taken) == 1

    captured = capsys.readouterr()
    (line,) = captured.err.splitlines()
    assert line.startswith("[failed] ") and line.endswith(f": {taken}")
    assert "Errno" not in line and "WinError" not in line


def _raising(error: BaseException) -> int:
    raise error


@pytest.mark.parametrize("error", [TypeError("x"), OSError("could not get source code"), ConnectionResetError()])
def test_an_error_of_the_program_keeps_its_traceback(error) -> None:
    """예상된 오류가 아닌 예외는 `[failed]` 로 바꾸지 않습니다. 경로를 거절한 것이 아닌 `OSError` 도 그렇습니다."""
    with pytest.raises(type(error)):
        output.exit_code(lambda: _raising(error))


def test_a_broken_pipe_that_is_not_stdout_is_not_swallowed(capsys) -> None:
    """닫힌 파이프가 stdout 이 아니면 조용히 끝내지 않습니다. 그 오류를 받기로 한 호출자에게는 `[failed]` 한 줄입니다."""
    with pytest.raises(BrokenPipeError):
        output.exit_code(lambda: _raising(BrokenPipeError(32, "Broken pipe")))
    assert output.exit_code(lambda: _raising(BrokenPipeError(32, "Broken pipe")), errors=(OSError,)) == 1
    assert capsys.readouterr().err == "[failed] [Errno 32] Broken pipe\n"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows 는 닫힌 파이프를 다른 오류로 알립니다")
def test_a_pipe_closed_by_the_reader_ends_without_a_traceback() -> None:
    """`uju ... | head` 처럼 읽는 쪽이 먼저 닫으면 조용히 끝냅니다."""
    code = (
        "import sys\n"
        "from uju.cli import output\n"
        "def run():\n"
        "    for _ in range(20000):\n"
        "        print('x' * 100)\n"
        "    return 0\n"
        "sys.exit(output.exit_code(run))\n"
    )
    process = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    assert process.stdout is not None and process.stderr is not None
    process.stdout.read(10)
    process.stdout.close()
    stderr = process.stderr.read().decode()
    process.stderr.close()

    assert process.wait() == 1
    assert stderr == ""
