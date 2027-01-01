"""`uju check` 의 종료 코드를 확인합니다. 점검 항목 가운데 `error` 가 하나라도 있으면 1 입니다."""

from __future__ import annotations

import pytest

from uju.build import vars as build_vars
from uju.build.vars import OutputSpec
from uju.cli import check_cmd
from uju.cli import output as cli_output
from uju.cli.check.model import check_model

MODEL = '''"""점검을 모두 통과하는 모델입니다."""
from uju import ModelSpec, Uju


class Model(Uju):
    uju_spec = ModelSpec(calc_end_max=300)

    @property
    def premium(self) -> float:
        return self.policy_field("PREMIUM", default=100.0)

    def reserve(self, t: int) -> float:
        return self.premium * float(t)
'''


@pytest.fixture(autouse=True)
def restore_verbosity():
    previous = cli_output.verbosity()
    yield
    cli_output.set_verbosity(previous)


def _with_vars(monkeypatch, *names: str) -> None:
    """설정 파일 대신 `[[run.vars]]` 와 `[run] projection_months` 를 정합니다."""
    from uju.run import job as runjob

    monkeypatch.setattr(runjob, "root_job", lambda: {"projection_months": 12})
    specs = [OutputSpec(name, 0) for name in names]
    monkeypatch.setattr(build_vars, "configured_vars", lambda override=None: specs)


def _run(module, model_cls) -> tuple[int, list[dict]]:
    with cli_output.json_output(True) as report:
        status = check_model(module, model_cls)
    return status, list(report.items)


def test_an_unknown_recorded_variable_fails_the_gate(load_package, monkeypatch, capsys) -> None:
    """`[[run.vars]]` 의 이름이 모델에 없으면 `[error]` 이고 종료 코드 1 입니다."""
    module, model_cls = load_package("checkexitunknownvar", MODEL)
    _with_vars(monkeypatch, "RESERVE")

    status, items = _run(module, model_cls)
    capsys.readouterr()

    assert status == 1
    assert any(
        item["name"] == "horizon_dependency" and item["status"] == "error" and "RESERVE" in item["message"]
        for item in items
    )


def test_any_error_item_means_exit_one(load_package, monkeypatch, capsys) -> None:
    """`items` 에 `error` 가 있으면 어느 항목이든 종료 코드 1 입니다."""
    module, model_cls = load_package("checkexitcontract", MODEL)
    _with_vars(monkeypatch, "RESERVE")

    status, items = _run(module, model_cls)
    capsys.readouterr()

    assert [item["status"] for item in items if item["status"] == "error"]
    assert status == 1


def test_a_clean_model_still_passes(load_package, monkeypatch, capsys) -> None:
    """`items` 에 `error` 가 없으면 종료 코드 0 입니다."""
    module, model_cls = load_package("checkexitcleanmodel", MODEL)
    _with_vars(monkeypatch, "reserve")

    status, items = _run(module, model_cls)
    capsys.readouterr()

    assert [item for item in items if item["status"] == "error"] == []
    assert status == 0


def test_the_summary_line_survives_quiet(capsys) -> None:
    """마지막 한 줄은 `-q` 여도 출력합니다. 통과하면 stdout 의 `[done]`, 실패하면 stderr 의 `[failed]` 입니다."""
    cli_output.set_verbosity(cli_output.QUIET)

    with cli_output.tally() as counts:
        check_cmd._report_summary(counts, 0)
        captured_pass = capsys.readouterr()
        check_cmd._report_summary(counts, 1)
        captured_fail = capsys.readouterr()

    assert captured_pass.out.startswith("[done] ")
    assert "0 failed" in captured_pass.out
    assert captured_fail.err.startswith("[failed] ")


def test_a_property_as_recorded_variable_fails_the_gate_like_run(load_package, monkeypatch, capsys) -> None:
    """`[[run.vars]]` 의 이름이 프로퍼티면 `[error]` 이고 종료 코드 1 입니다.

    `uju run` 의 빌드도 같은 설정에서 중단합니다.
    """
    module, model_cls = load_package("checkexitpropertyvar", MODEL)
    _with_vars(monkeypatch, "premium")

    status, items = _run(module, model_cls)
    capsys.readouterr()

    assert status == 1
    (item,) = [item for item in items if item["status"] == "error"]
    assert item["name"] == "horizon_dependency" and item["variables"] == ["premium"]
    assert "premium(PROPERTY)" in item["message"] and "def X(self, t: int)" in item["message"]
