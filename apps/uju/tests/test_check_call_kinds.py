"""`uju check` 의 `call_kinds` 점검입니다.

프로퍼티를 호출하거나(`self.rate(t)`), 시간 메서드를 호출하지 않고 읽거나(`self.in_force * 2.0`), 시점으로 실수를 넘기는
(`self.in_force(t * 1.0)`) 곳을 찾습니다.
"""

from __future__ import annotations

import pytest
from modelsource import function_node, marked_line

from uju import Uju
from uju.analysis.staticgates import (
    CALL_KINDS,
    FLOAT_TIME_ARGUMENT,
    PROPERTY_CALLED,
    TIME_METHOD_AS_VALUE,
    call_kind_mismatches,
)
from uju.cli import output as cli_output
from uju.cli.check import shape
from uju.cli.check.model import check_model

PROPERTIES = {"rate", "premium"}
TIME_METHODS = {"in_force", "loaded"}


def _line(marker: str) -> int:
    return marked_line(__file__, marker)


def _kinds(body: str) -> list[tuple[str, str]]:
    return [(kind, form) for _, kind, form in call_kind_mismatches(function_node(body), PROPERTIES, TIME_METHODS)]


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("return self.rate(t) * self.in_force(t)", [(PROPERTY_CALLED, "self.rate(…): rate is a property")]),
        (
            "return self.in_force * 2.0",
            [(TIME_METHOD_AS_VALUE, "self.in_force: a time method used as a value without a call")],
        ),
        ("return 2.0 * self.in_force(t * 1.0)", [(FLOAT_TIME_ARGUMENT, "self.in_force(t * 1.0): the time is a float")]),
        ("return 2.0 * self.in_force(t / 12)", [(FLOAT_TIME_ARGUMENT, "self.in_force(t / 12): the time is a float")]),
        (
            "return 2.0 * self.in_force(float(t))",
            [(FLOAT_TIME_ARGUMENT, "self.in_force(float(t)): the time is a float")],
        ),
        ("return 2.0 * self.in_force(3.0)", [(FLOAT_TIME_ARGUMENT, "self.in_force(3.0): the time is a float")]),
        ("return 2.0 * self.in_force(t=t / 12)", [(FLOAT_TIME_ARGUMENT, "self.in_force(t / 12): the time is a float")]),
        (
            "return 2.0 * self.in_force(-(t + 0.5))",
            [(FLOAT_TIME_ARGUMENT, "self.in_force(-(t + 0.5)): the time is a float")],
        ),
    ],
)
def test_each_mismatch_is_counted(body, expected) -> None:
    assert _kinds(body) == expected


@pytest.mark.parametrize(
    "body",
    [
        "return self.rate * self.in_force(t)",
        "return 2.0 * self.in_force(t=t - 1)",
        "return 2.0 * self.in_force(int(t / 12))",
        "return 2.0 * self.in_force(t // 12)",
        "return 2.0 * self.in_force(self.premium)",  # 정수인지 모르는 식
        "return self.in_force(t).real",
        "return 2.0 * self.loaded(t - 1) if t > 0 else 1.0",
    ],
)
def test_matching_kinds_and_unknown_expressions_pass(body) -> None:
    assert _kinds(body) == []


def test_a_name_that_is_both_kinds_across_products_is_skipped() -> None:
    assert call_kind_mismatches(function_node("return self.rate(t) + self.rate"), {"rate"}, {"rate"}) == []


class _Mismatch(Uju):
    @property
    def rate(self) -> float:
        return 0.01

    def in_force(self, t: int) -> float:
        if t == 0:
            return 1.0
        return self.in_force(t - 1) * (1.0 - self.rate)

    def loaded(self, t: int) -> float:
        return self.rate(t) * self.in_force(t)  # 프로퍼티-호출

    def doubled(self, t: int) -> float:
        return self.in_force * 2.0  # 값으로

    def scaled(self, t: int) -> float:
        return 2.0 * self.in_force(t * 1.0)  # 실수-시점


def test_the_finding_says_attribute_line_and_kind() -> None:
    found = [item.fields for item in CALL_KINDS.findings(_Mismatch)]
    assert [(item["attribute"], item["line"], item["kind"]) for item in found] == [
        ("doubled", _line("값으로"), TIME_METHOD_AS_VALUE),
        ("loaded", _line("프로퍼티-호출"), PROPERTY_CALLED),
        ("scaled", _line("실수-시점"), FLOAT_TIME_ARGUMENT),
    ]


# =============================================================================
# uju check
# =============================================================================
MODEL_INIT = '''"""프로퍼티를 시간 메서드처럼 부르는 모델입니다."""
from uju import Uju


class Model(Uju):
    @property
    def rate(self) -> float:
        return self.policy_field("RATE", default=0.01)

    def in_force(self, t: int) -> float:
        if t == 0:
            return 1.0
        return self.in_force(t - 1) * (1.0 - self.rate)

    def loaded(self, t: int) -> float:
        return self.rate(t) * self.in_force(t)
'''

#: `MODEL_INIT` 에서 `self.rate(t)` 의 줄.
CALL_LINE = 16


def test_the_sample_line_matches_the_source() -> None:
    assert MODEL_INIT.splitlines()[CALL_LINE - 1].strip() == "return self.rate(t) * self.in_force(t)"


def test_check_reports_the_site_and_exits_non_zero(load_package, capsys) -> None:
    module, model_cls = load_package("callkindmodel", MODEL_INIT)

    with cli_output.json_output(True) as report:
        status = check_model(module, model_cls)

    err = capsys.readouterr().err
    assert status == 1
    assert f"[error] loaded:{CALL_LINE}: self.rate(…): rate is a property" in err
    assert CALL_KINDS.hint in err
    errors = [item for item in report.items if item["status"] == "error"]
    assert [(item["name"], item["attribute"], item["line"], item["kind"]) for item in errors] == [
        ("call_kinds", "loaded", CALL_LINE, PROPERTY_CALLED)
    ]


def test_check_says_ok_when_every_call_matches_its_kind(capsys) -> None:
    class Model(Uju):
        @property
        def rate(self) -> float:
            return 0.01

        def in_force(self, t: int) -> float:
            return 1.0 if t == 0 else self.in_force(t=t - 1) * (1.0 - self.rate)

    assert shape.report_static_gate(CALL_KINDS, Model)
    assert "[ok] no self.X call or reference that does not match the kind of the definition" in capsys.readouterr().out
