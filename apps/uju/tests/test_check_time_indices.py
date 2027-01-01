"""`uju check` 의 `time_indices` 점검입니다. 시간 배열의 길이를 언제나 넘는 시점에서 읽는 곳을 찾습니다.

시간 배열의 길이는 `uju_spec.calc_end_max` 이고, 없으면 `projection_months` 입니다.
"""

from __future__ import annotations

from enum import StrEnum

import pytest

from uju import ModelSpec, Uju, case
from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.axisreads import always_overflowing
from uju.analysis.info import AttributeInfo, ReturnKind
from uju.cli import output as cli_output
from uju.cli.check import closure, times
from uju.definitions import DefinitionKind


# =============================================================================
# uju check 의 줄
# =============================================================================
class PeekModel(Uju):
    """`int(self.last)` 는 얼마인지 모르므로 넘는다고 하지 않습니다."""

    uju_spec = ModelSpec(calc_end_max=4)

    @property
    def last(self) -> float:
        return float(self.policy["LAST"])

    def base(self, t: int) -> float:
        return float(t) + 100.5

    @property
    def peek(self) -> float:
        return self.base(int(self.last))

    def out(self, t: int) -> float:
        return self.peek + self.base(t) + self.base(max(t - 1, 0))


class SafeModel(Uju):
    uju_spec = ModelSpec(calc_end_max=4)

    def base(self, t: int) -> float:
        return float(t)

    def out(self, t: int) -> float:
        return self.base(t) + self.base(0) + self.base(min(t + 1, 3))


class NoAxisPeekModel(PeekModel):
    uju_spec = ModelSpec()


def _report(model_cls: type, monkeypatch, capsys, horizon: int | None = None) -> str:
    from uju.run import job as runjob

    monkeypatch.setattr(runjob, "root_job", lambda: {"projection_months": horizon} if horizon else {})
    times.report_time_indices(closure.Closure.build(ModelAnalyzer(model_cls), recorded=["out"]))
    return capsys.readouterr().out


def test_a_read_with_an_unknown_lower_bound_passes(monkeypatch, capsys) -> None:
    out = _report(PeekModel, monkeypatch, capsys)
    assert (
        "[ok] no indexed read that surely exceeds the time array (uju_spec.calc_end_max = 4) (closure of recorded variables)"
        in out
    )
    assert "peek" not in out


def test_without_calc_end_max_the_length_is_projection_months(monkeypatch, capsys) -> None:
    assert "the time array (uju_spec.calc_end_max = 4)" in _report(PeekModel, monkeypatch, capsys, horizon=12)
    assert "the time array (projection_months = 12)" in _report(NoAxisPeekModel, monkeypatch, capsys, horizon=12)


class Product(StrEnum):
    TL = "TL"
    UL = "UL"


class ProductOverflowModel(Uju):
    uju_spec = ModelSpec(calc_end_max=4, products=Product)

    def base(self, t: int) -> float:
        return float(t)

    @case(Product.TL)
    def out(self, t: int) -> float:
        return self.base(t + 100)

    @case(Product.UL)
    def out(self, t: int) -> float:
        return self.base(t)


def test_each_product_counts_only_its_own_body(monkeypatch, capsys) -> None:
    from uju import config
    from uju.run import job as runjob

    monkeypatch.setattr(config, "get_settings", lambda: type("S", (), {"build_products": ["TL", "UL"]})())
    monkeypatch.setattr(runjob, "root_job", dict)
    passed = times.report_time_indices(closure.Closure.build(ModelAnalyzer(ProductOverflowModel), recorded=["out"]))
    captured = capsys.readouterr()
    assert passed is False
    assert "[error] TL: out reads base(t + 100)" in captured.err
    assert "[ok] UL: no indexed read that surely exceeds the time array (uju_spec.calc_end_max = 4)" in captured.out


# =============================================================================
# 언제나 넘는 시점
# =============================================================================


def _time_method(name: str, body: str) -> AttributeInfo:
    return AttributeInfo(
        name=name,
        kind=DefinitionKind.TIME_METHOD,
        return_kind=ReturnKind.SCALAR,
        full_code=f"def {name}(self, t: int) -> float:\n    {body}\n",
        module="mymodel",
        class_name="Model",
        start_line=1,
        return_type=float,
    )


def _overflowing(expr: str) -> list[str]:
    return _overflowing_in(f"return self.a({expr})")


def _overflowing_in(body: str) -> list[str]:
    attributes = {"a": _time_method("a", "return 0.0"), "x": _time_method("x", body)}
    return [read.index for read in always_overflowing(attributes, attributes, axis_length=4)]


@pytest.mark.parametrize("expr", ["t + 4", "t + 100", "4 + t", "int(t + 4)", "t + 2 + 2", "t * 2 + 4", "4", "12 * 100"])
def test_a_certain_overflow_is_a_read_whose_lower_bound_reaches_the_length(expr) -> None:
    assert _overflowing(expr) == [expr]


@pytest.mark.parametrize("expr", ["t + 3", "t + 1", "t", "t - 1", "3", "self.last + 100", "t + self.last", "t * 2"])
def test_a_read_that_may_stay_inside_is_not_certain(expr) -> None:
    assert _overflowing(expr) == []


@pytest.mark.parametrize(
    "body",
    [
        "return sum(self.a(s) for s in range(t + 100, self.end))",
        "u = t + 100; return self.a(u) if u < self.end else 0.0",
        "return self.a(u) if (u := t + 100) < self.end else 0.0",
    ],
)
def test_a_read_at_a_local_variable_may_never_run(body) -> None:
    """반복이 한 번도 실행되지 않거나, 지평선 안일 때만 읽을 수 있습니다."""
    assert _overflowing_in(body) == []


class OverflowModel(Uju):
    uju_spec = ModelSpec(calc_end_max=4)

    @property
    def last(self) -> float:
        return float(self.policy["LAST"])

    def base(self, t: int) -> float:
        return float(t)

    def out(self, t: int) -> float:
        return self.base(t + 100) + self.base(int(self.last))


class NoAxisOverflowModel(OverflowModel):
    uju_spec = ModelSpec()


def test_check_raises_a_certain_overflow_to_an_error(monkeypatch, capsys) -> None:
    from uju.run import job as runjob

    monkeypatch.setattr(runjob, "root_job", dict)
    with cli_output.json_output(True) as report, cli_output.check_section("time_indices"):
        passed = times.report_time_indices(closure.Closure.build(ModelAnalyzer(OverflowModel), recorded=["out"]))
    err = capsys.readouterr().err

    assert passed is False
    assert (
        "[error] out reads base(t + 100), which surely exceeds the time array (uju_spec.calc_end_max = 4): "
        "a policy that reaches this read fails with IndexError" in err
    )
    assert "base(int(self.last))" not in err
    statuses = [(item["name"], item["status"], item.get("subscript")) for item in report.items]
    assert ("time_indices", "error", "t + 100") in statuses
    assert all(name == "time_indices" for name, _status, _subscript in statuses)


def test_without_a_known_length_nothing_is_certain(monkeypatch, capsys) -> None:
    from uju.run import job as runjob

    monkeypatch.setattr(runjob, "root_job", dict)
    passed = times.report_time_indices(closure.Closure.build(ModelAnalyzer(NoAxisOverflowModel), recorded=["out"]))
    captured = capsys.readouterr()
    assert passed is True
    assert "[error]" not in captured.err
    assert "[skip] The time array length is unknown" in captured.out


def test_a_safe_model_passes_the_gate(monkeypatch, capsys) -> None:
    from uju.run import job as runjob

    monkeypatch.setattr(runjob, "root_job", dict)
    assert times.report_time_indices(closure.Closure.build(ModelAnalyzer(SafeModel), recorded=["out"])) is True
