"""`uju -q check` 가 진행 상황을 생략하고, stderr 의 판정과 `--json` 문서와 종료 코드는 그대로인지 확인합니다."""

from __future__ import annotations

import pytest

from uju.cli import output as cli_output
from uju.cli.check.model import check_model


@pytest.fixture(autouse=True)
def restore_verbosity():
    previous = cli_output.verbosity()
    yield
    cli_output.set_verbosity(previous)


CLEAN_MODEL = '''"""점검을 모두 통과하는 모델입니다."""
from uju import Uju


class Model(Uju):
    @property
    def premium(self) -> float:
        return self.policy_field("PREMIUM", default=100.0)

    def cash(self, t: int) -> float:
        return self.premium * float(t)
'''

BROKEN_MODEL = '''"""프로퍼티가 `t` 를 읽는 모델입니다."""
from uju import Uju


class Model(Uju):
    @property
    def loaded(self) -> float:
        return 2.0 * t

    def cash(self, t: int) -> float:
        return self.loaded + t
'''

#: `-q` 가 생략하는 줄에 있는 글자입니다. 마지막 줄(`[done]`, `[failed]`)은 `-q` 여도 출력합니다.
NARRATION = ("uju model checker", "[1/8]", "[2/8]", "[8/8]", "-" * 40, "=" * 60, "Model attributes:", "Mixin modules")


def test_quiet_hides_the_progress(load_package, capsys) -> None:
    """통과하는 모델은 `-q` 로 실행하면 stdout 과 stderr 가 비어 있고 종료 코드 0 입니다."""
    module, model_cls = load_package("quietcleanmodel", CLEAN_MODEL)
    cli_output.set_verbosity(cli_output.QUIET)

    status = check_model(module, model_cls)

    captured = capsys.readouterr()
    assert status == 0
    assert captured.out.strip() == ""
    assert captured.err.strip() == ""


def test_the_normal_level_still_narrates(load_package, capsys) -> None:
    """`-q` 가 없으면 진행 상황을 모두 출력합니다."""
    module, model_cls = load_package("quietnormalmodel", CLEAN_MODEL)
    cli_output.set_verbosity(cli_output.NORMAL)

    assert check_model(module, model_cls) == 0

    out = capsys.readouterr().out
    for piece in NARRATION:
        assert piece in out, piece
    assert "[ok]" in out


def test_quiet_keeps_the_errors_and_the_hint_on_stderr(load_package, capsys) -> None:
    """문제가 있는 모델은 `-q` 여도 `[error]` 와 안내를 stderr 에 출력하고 종료 코드 1 입니다."""
    module, model_cls = load_package("quietbrokenmodel", BROKEN_MODEL)
    cli_output.set_verbosity(cli_output.QUIET)

    status = check_model(module, model_cls)

    captured = capsys.readouterr()
    assert status == 1
    assert "[error] loaded:8: free name t in a property body" in captured.err
    assert "A property has no time" in captured.err
    for piece in NARRATION:
        assert piece not in captured.out, piece
    assert "[ok]" not in captured.out


def test_quiet_does_not_change_the_json_items_or_the_exit_code(load_package, capsys) -> None:
    """`-q` 여도 JSON 의 점검 항목과 종료 코드가 같습니다."""
    module, model_cls = load_package("quietjsonmodel", BROKEN_MODEL)
    documents: dict[int, tuple[int, list[dict]]] = {}
    for level in (cli_output.NORMAL, cli_output.QUIET):
        cli_output.set_verbosity(level)
        with cli_output.json_output(True) as report:
            status = check_model(module, model_cls)
        documents[level] = (status, report.items)
        capsys.readouterr()

    assert documents[cli_output.NORMAL] == documents[cli_output.QUIET]
    assert documents[cli_output.QUIET][0] == 1
    assert any(item["name"] == "property_t" and item["status"] == "error" for item in documents[cli_output.QUIET][1])
