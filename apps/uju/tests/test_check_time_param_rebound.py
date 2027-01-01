"""`uju check` 의 `time_param_rebound` 점검입니다. 시간 메서드가 인자 `t` 의 값을 바꾸면 C 엔진이 빌드하지 못합니다."""

from __future__ import annotations

import pytest
from modelsource import function_node, marked_line

from uju import Uju
from uju.analysis.staticgates import TIME_PARAM_REBOUND, time_param_rebinds
from uju.cli import output as cli_output
from uju.cli.check import shape
from uju.cli.check.model import check_model


def _line(marker: str) -> int:
    return marked_line(__file__, marker)


def _forms(body: str, head: str = "def loaded(self, t: int) -> float:") -> list[str]:
    return [form for _, form in time_param_rebinds(function_node(body, head))]


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("if t > 0:\n    t = t - 1\nreturn 2.0 * self.in_force(t)", ["t = …"]),
        ("k = self.in_force(t)\nt += 1\nreturn 2.0 * k", ["t += …"]),
        ("acc = 0.0\nfor t in range(3):\n    acc += float(t)\nreturn acc * self.in_force(t)", ["for t in …"]),
        ("t: int = 0\nreturn float(t)", ["t: … = …"]),
        ("a, t = 1, 2\nreturn float(t)", ["t = …"]),
        ("xs = [t for t in range(3)]\nreturn float(len(xs))", ["… for t in …"]),
        ("return float(t := 3)", ["t := …"]),
        ("with open('x') as t:\n    pass\nreturn 1.0", ["with … as t"]),
        ("try:\n    pass\nexcept Exception as t:\n    pass\nreturn 1.0", ["except … as t"]),
        ("import math as t\nreturn 1.0", ["import … as t"]),
        ("def inner(t):\n    return t\nreturn float(inner(1))", ["def inner(… t …)"]),
        ("f = lambda t: t\nreturn float(f(1))", ["lambda … t …: …"]),
    ],
)
def test_every_way_of_rebinding_t_is_counted(body, expected) -> None:
    assert _forms(body) == expected


@pytest.mark.parametrize(
    "body",
    [
        "k = t - 1\nreturn 2.0 * self.in_force(k)",
        "for i in range(3):\n    pass\nreturn float(t)",
        "xs = [k for k in range(t)]\nreturn float(len(xs))",
        "return float(t)",
    ],
)
def test_binding_another_name_passes(body) -> None:
    assert _forms(body) == []


def test_a_property_has_no_time_parameter() -> None:
    assert _forms("t = 1\nreturn float(t)", head="def loaded(self) -> float:") == []


def test_the_time_parameter_may_have_another_name() -> None:
    assert _forms("month = month - 1\nreturn float(month)", head="def loaded(self, month: int) -> float:") == [
        "month = …"
    ]


class _Rebinds(Uju):
    def in_force(self, t: int) -> float:
        if t == 0:
            return 1.0
        return self.in_force(t - 1) * 0.9

    def loaded(self, t: int) -> float:
        acc = 0.0
        for t in range(3):  # noqa: PLR1704  # 루프-변수
            acc += float(t)
        return acc * self.in_force(t)

    @property
    def scale(self) -> float:
        t = 2  # 프로퍼티의-t
        return float(t)


def test_the_finding_says_attribute_line_and_form() -> None:
    (found,) = TIME_PARAM_REBOUND.findings(_Rebinds)
    assert found.fields == {"attribute": "loaded", "line": _line("루프-변수"), "form": "for t in …"}


# =============================================================================
# uju check
# =============================================================================
MODEL_INIT = '''"""시간 메서드가 t 에 새 값을 정하는 모델입니다."""
from uju import Uju


class Model(Uju):
    def in_force(self, t: int) -> float:
        if t == 0:
            return 1.0
        return self.in_force(t - 1) * 0.9

    def loaded(self, t: int) -> float:
        k = self.in_force(t)
        t += 1
        return 2.0 * k + float(t) * 0.0
'''

#: `MODEL_INIT` 에서 `t += 1` 의 줄.
REBIND_LINE = 13


def test_the_sample_line_matches_the_source() -> None:
    assert MODEL_INIT.splitlines()[REBIND_LINE - 1].strip() == "t += 1"


def test_check_reports_the_site_and_exits_non_zero(load_package, capsys) -> None:
    module, model_cls = load_package("trebindmodel", MODEL_INIT)

    with cli_output.json_output(True) as report:
        status = check_model(module, model_cls)

    err = capsys.readouterr().err
    assert status == 1
    assert f"[error] loaded:{REBIND_LINE}: rebinds the time parameter: t += …" in err
    assert TIME_PARAM_REBOUND.hint in err
    errors = [item for item in report.items if item["status"] == "error"]
    assert [(item["name"], item["attribute"], item["line"], item["form"]) for item in errors] == [
        ("time_param_rebound", "loaded", REBIND_LINE, "t += …")
    ]


def test_check_says_ok_when_t_is_never_rebound(capsys) -> None:
    class Model(Uju):
        def in_force(self, t: int) -> float:
            k = t - 1
            return 1.0 if t == 0 else self.in_force(k) * 0.9

    assert shape.report_static_gate(TIME_PARAM_REBOUND, Model)
    assert "[ok] no assignment rebinds the time parameter t in time method bodies" in capsys.readouterr().out
