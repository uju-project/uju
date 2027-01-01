"""`uju check` 의 점검 가운데 모델 클래스와 그 소스만 보는 것들입니다. 기록 변수를 고르기 전에 합니다."""

from __future__ import annotations

import sys
from collections.abc import Iterable

from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.bindings import FRAMEWORK_NAME_BINDING_HINT, model_framework_name_bindings
from uju.analysis.findings import Finding, GateError
from uju.analysis.staticgates import STATIC_GATES, StaticGate

from .. import output as cli_output
from .lines import emit

#: 분석기를 만들면서 하는 점검의 이름과, 문제가 없을 때 출력하는 문장입니다.
_ANALYZER_CHECKS = {
    "return_slot_calls": (
        "each definition creates its return slot once, in the form of the return annotation, and returns a value on "
        "every path"
    ),
    "call_forms": (
        "model attributes and framework methods are called through self, and bare-name calls resolve to a name"
    ),
    "spec_names": "the carry and optional policy field names of the model contract (uju_spec) are in the model",
}


def analyze(model_cls: type) -> ModelAnalyzer | None:
    """모델 소스를 점검하고 분석기를 만듭니다. 만들지 못하면 이유를 보고하고 `None` 을 반환합니다."""
    with cli_output.check_section("framework_name_bindings"):
        bindings_ok = report_framework_name_bindings(model_cls)
    if not bindings_ok:
        _say_next("Fix the definitions in the model package source that bind public uju names and run again.")
        return None
    for gate in STATIC_GATES:
        if not report_static_gate(gate, model_cls) and gate.stops_with is not None:
            _say_next(gate.stops_with)
            return None
    return report_analyzer_gates(model_cls)


def report_framework_name_bindings(model_cls: type) -> bool:
    """모델 패키지의 소스가 uju 의 공개 이름을 다른 것으로 정의하는지 봅니다."""
    bindings = model_framework_name_bindings(model_cls)
    if not bindings:
        cli_output.ok("no definition in the model package source binds a public uju name outside uju")
        return True
    for binding in bindings:
        cli_output.error(
            binding.describe(),
            path=binding.path,
            line=binding.line,
            symbol=binding.name,
            form=binding.form,
            hint=FRAMEWORK_NAME_BINDING_HINT,
        )
    print(f"  {FRAMEWORK_NAME_BINDING_HINT}", file=sys.stderr)
    return False


def report_static_gate(gate: StaticGate, model_cls: type) -> bool:
    """분석기를 만들지 않고 소스만 보는 점검 하나를 합니다. 문제가 없으면 참입니다."""
    with cli_output.check_section(gate.name):
        findings = gate.findings(model_cls)
        if findings:
            _report_findings(findings, gate.hint)
        else:
            emit("ok", gate.ok_message)
    return not findings


def report_analyzer_gates(model_cls: type) -> ModelAnalyzer | None:
    """분석기를 만듭니다. 만드는 동안의 점검에서 문제가 나오면 보고하고 `None` 을 반환합니다."""
    try:
        analyzer = ModelAnalyzer(model_cls)
    except GateError as caught:
        with cli_output.check_section(caught.check):
            _report_findings(caught.findings, caught.hint)
        _say_next(caught.next_step)
        return None
    for name, message in _ANALYZER_CHECKS.items():
        with cli_output.check_section(name):
            cli_output.ok(message)
    return analyzer


def _report_findings(findings: Iterable[Finding], hint: str) -> None:
    for found in findings:
        emit("error", found.text, **{"hint": hint, **found.fields})
    print(f"  {hint}", file=sys.stderr)


def _say_next(step: str) -> None:
    print(f"\n{step}", file=sys.stderr)
