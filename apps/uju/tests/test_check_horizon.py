"""`uju check` 는 기록 변수의 값이 지평선에 따라 달라지는지 표로 알립니다.

루프는 평가 시점부터 `projection_months` 까지 계산합니다. 기록 변수가 역방향 시간 메서드(현가 등)나 `t` 보다 뒤를 읽는
메서드에 의존하면 투영 기간까지의 값입니다. 어느 시점에서 읽든, 프로퍼티를 거쳐 읽든 같습니다. `t` 도 정수도 평가 시점도
아닌 시점에서 읽히는 루프는 전체 기간을 계산하므로 값이 같습니다(`uju.compiler.schedule.Loop.full_span`). 다만 그 루프가
읽는 앞 루프는 지평선에서 끝나므로, 그런 읽기가 있으면 「가능」으로 적습니다. 정수와 평가 시점으로 적은 시점은 앞 루프를
늘리지 않으므로, 지평선 뒤일 수 있으면 어디서 읽어도 「가능」입니다. `self.projection_months` 를 읽는 정의는 지평선의 값을
바로 쓰므로, 그것에 의존하는 기록 변수도 투영 기간에 따라 달라집니다.
"""

from __future__ import annotations

import enum

from uju import ModelSpec, Record, carry_into, return_value
from uju.analysis.analyzer import ModelAnalyzer
from uju.build import vars as build_vars
from uju.build.vars import OutputSpec
from uju.cli.check import closure, times
from uju.core import Uju


class _Base(Uju):
    uju_spec = ModelSpec(calc_origin="start", calc_end="last + 6", calc_end_max=300)

    @property
    def start(self) -> float:
        return float(self.policy["START"])

    @property
    def last(self) -> float:
        return float(self.policy["LAST"])

    def a(self, t: int) -> float:
        return float(t) + self.start


class ForwardModel(_Base):
    """순방향만 있습니다. 지평선 안의 값은 지평선과 무관합니다."""

    def out(self, t: int) -> float:
        return self.a(t) * 2.0


class _PresentValue(_Base):
    def pv(self, t: int) -> float:
        if t + 1 >= 300:
            return 0.0
        return self.a(t) + self.pv(t + 1) * 0.99


class BackwardModel(_PresentValue):
    """`t + 1` 을 읽는 현가입니다. 지평선에 따라 달라집니다."""

    def out(self, t: int) -> float:
        return self.pv(t)


class FreeIndexModel(_Base):
    """시간 메서드가 `t` 가 아닌 시점을 읽습니다. 읽히는 루프는 전체 기간을 계산합니다."""

    def out(self, t: int) -> float:
        return self.a(t) - self.a(int(self.last))


class OriginReadModel(_Base):
    """평가 시점을 읽습니다. 평가 시점은 항상 지평선 안입니다."""

    def out(self, t: int) -> float:
        return self.a(t) - self.a(int(self.start))


class EarlyFreeIndexModel(_Base):
    """`t` 가 아닌 시점을 프로퍼티가 읽습니다. 프로퍼티가 읽는 앞 루프는 전체 기간을 계산합니다."""

    @property
    def p(self) -> float:
        return self.a(int(self.last))

    def out(self, t: int) -> float:
        return self.a(t) + self.p


class ValuationPresentValueModel(_PresentValue):
    """평가 시점의 현가를 읽습니다. `t` 의 현가를 읽는 것처럼 지평선까지의 값입니다."""

    def out(self, t: int) -> float:
        return self.pv(int(self.start)) + t


class PropertyPresentValueModel(_PresentValue):
    """평가 시점의 현가를 프로퍼티가 읽고, 기록 변수는 그 프로퍼티를 읽습니다."""

    @property
    def pv_now(self) -> float:
        return self.pv(int(self.start))

    def out(self, t: int) -> float:
        return self.a(t) + self.pv_now


class IntegerReadModel(_Base):
    """정수로 적은 시점을 읽습니다. 평가 시점 + `projection_months` 가 24 이하인 계약에서는 계산하지 않은 0 입니다."""

    def out(self, t: int) -> float:
        return self.a(t) - self.a(24)


#: 모듈의 정수 상수입니다. 엔진은 이름으로 적은 정수도 정수 시점으로 봅니다.
FIXED_TIME = 24


class PropertyIntegerReadModel(_Base):
    """정수로 적은 시점을 프로퍼티가 읽습니다. 정수 시점은 읽히는 루프를 지평선 뒤로 늘리지 않습니다."""

    @property
    def later(self) -> float:
        return self.a(30 - 6)

    def out(self, t: int) -> float:
        return self.a(t) + self.later


class NamedIntegerReadModel(_Base):
    """모듈의 정수 상수로 적은 시점을 프로퍼티가 읽습니다."""

    @property
    def later(self) -> float:
        return self.a(FIXED_TIME)

    def out(self, t: int) -> float:
        return self.a(t) + self.later


class LocalNameReadModel(_Base):
    """모듈 상수와 이름이 같은 지역 변수로 읽습니다. 값을 모르는 시점이라 앞 루프를 끝까지 계산합니다."""

    @property
    def later(self) -> float:
        FIXED_TIME = int(self.last)
        return self.a(FIXED_TIME)

    def out(self, t: int) -> float:
        return self.a(t) + self.later


class Step(enum.IntEnum):
    LATER = 24


class EnumReadModel(_Base):
    """정수 열거형의 멤버로 적은 시점을 앞 루프에서 읽습니다. 엔진은 멤버도 정수 시점으로 봅니다."""

    def held(self, t: int) -> float:
        return self.a(Step.LATER)

    def out(self, t: int) -> float:
        return self.held(3) + t


#: 평가 시점에서 빼는 달 수입니다. 음수이면 평가 시점보다 뒤입니다.
MONTHS_BEFORE = -24


class AfterOriginReadModel(_Base):
    """평가 시점에서 음수를 빼 평가 시점보다 24 달 뒤를 읽습니다. 엔진은 평가 시점에서 정수를 뺀 시점을 지평선 안으로 봅니다."""

    def held(self, t: int) -> float:
        return self.a(self.start - MONTHS_BEFORE)

    def out(self, t: int) -> float:
        return self.held(3) + t


class AheadWithOwnPastModel(_Base):
    """자기의 앞 시점과 다른 메서드의 뒤 시점을 읽습니다. 앞 시점부터 계산하지만 마지막 석 달은 지평선 뒤를 읽습니다."""

    def out(self, t: int) -> float:
        if t == 0:
            return self.a(3)
        return self.out(t - 1) + self.a(t + 3)


class UnknownAheadModel(_Base):
    """`t` 보다 뒤인지 알 수 없는 시점을 읽는 메서드를 기록 변수가 읽습니다."""

    def held(self, t: int) -> float:
        return self.a(max(t, int(self.last) - 1))

    def out(self, t: int) -> float:
        return self.held(t) * 2.0


#: 모듈의 정수 상수입니다. 엔진은 `t - LAG` 가 앞 시점인 것을 압니다.
LAG = 2


class NamedLagModel(_Base):
    """모듈의 정수 상수만큼 앞 시점을 읽습니다."""

    def out(self, t: int) -> float:
        return self.a(max(t - LAG, 0)) + t


class GuardedReadModel(_Base):
    """읽는 곳을 감싼 조건이 시점을 `t` 이하로 좁힙니다."""

    def out(self, t: int) -> float:
        if t < 12:
            return 0.0
        return self.a(max(t - 1, 12))


class AheadChoiceModel(_Base):
    """`t` 에 따라 고른 정수 시점을 읽습니다. 엔진은 `t` 로 적은 시점으로 봅니다."""

    def out(self, t: int) -> float:
        return self.a(10 if t > 2 else 0) + t


class AheadPropertyModel(_Base):
    """뒤 시점을 읽는 메서드를 프로퍼티가 `t` 가 아닌 시점에서 읽습니다. 그 메서드는 전체 기간을 계산하지만 읽히는 쪽은 아닙니다."""

    def held(self, t: int) -> float:
        return self.a(min(t + 3, int(self.last)))

    @property
    def picked(self) -> float:
        return self.held(int(self.last) - 4)

    def out(self, t: int) -> float:
        return self.picked + t


class _FullLayer(_Base):
    """`held` 의 루프는 `top` 이 `t` 가 아닌 시점에서 읽어 전체 기간을 계산합니다."""

    def top(self, t: int) -> float:
        return self.held(int(self.last)) + t

    def out(self, t: int) -> float:
        return self.top(3) + t


class FullLayerModel(_FullLayer):
    """전체 기간을 계산하는 루프가 같은 루프와 시점 0 만 읽습니다."""

    def held(self, t: int) -> float:
        return self.a(t) + self.a(0)


class CutLayerModel(_FullLayer):
    """전체 기간을 계산하는 루프가 앞 루프를 `t` 에서 읽습니다. 시점 3 을 읽어 `a` 가 앞 루프가 되고 그 루프는 지평선에서 끝납니다."""

    def held(self, t: int) -> float:
        return self.a(t) + self.a(3)


class _Seen(Record):
    LAST: float
    VAL: float


class CutLayerRecordModel(_Base):
    """Record 의 필드와 `t` 로 적은 시점을 읽습니다. 필드가 `t` 이하인 것을 엔진은 몰라 `a` 를 앞 루프에 둡니다."""

    def kept(self, t: int) -> _Seen:
        rec = return_value(_Seen)
        if t > 0:
            carry_into(rec, self.kept(t - 1))
        rec.LAST = t
        rec.VAL = self.a(max(int(rec.LAST), t - 1))
        return rec

    def top(self, t: int) -> float:
        return self.kept(int(self.last)).VAL + t

    def out(self, t: int) -> float:
        return self.top(3) + t


class ShiftedOriginModel(Uju):
    """평가 시점이 `start` 보다 12 달 앞입니다. `self.start` 는 평가 시점 + 12 입니다."""

    uju_spec = ModelSpec(calc_origin="start - 12", calc_end="last", calc_end_max=300)

    @property
    def start(self) -> int:
        return int(self.policy["START"])

    @property
    def last(self) -> int:
        return int(self.policy["LAST"])

    def a(self, t: int) -> float:
        return float(t)

    def held(self, t: int) -> float:
        return self.a(self.start) + t

    def out(self, t: int) -> float:
        return self.held(3) + t


class CutLayerPropertyModel(_FullLayer):
    """프로퍼티가 시점 0 을 읽어도 `a` 는 앞 루프가 됩니다."""

    @property
    def first(self) -> float:
        return self.a(0)

    def held(self, t: int) -> float:
        return self.a(t) + self.first


class PropertyTimeNameModel(_Base):
    """프로퍼티의 반복 변수 이름이 `t` 입니다. 엔진은 이름을 보고 `t` 로 적은 시점으로 여겨 앞 루프를 늘리지 않습니다."""

    @property
    def total(self) -> float:
        return sum(self.a(t) for t in range(int(self.last)))

    def out(self, t: int) -> float:
        return self.a(t) + self.total


class PropertyOtherNameModel(_Base):
    """같은 합을 다른 이름으로 적습니다. 엔진이 읽히는 루프를 전체 기간까지 계산합니다."""

    @property
    def total(self) -> float:
        return sum(self.a(k) for k in range(int(self.last)))

    def out(self, t: int) -> float:
        return self.a(t) + self.total


class HorizonValueModel(_Base):
    """지평선의 길이를 값으로 씁니다."""

    def out(self, t: int) -> float:
        return self.a(t) + self.projection_months


class HorizonConditionModel(_Base):
    """지평선의 마지막 달을 조건으로 가립니다. 시점은 모두 `t` 이하입니다."""

    def paid(self, t: int) -> float:
        return self.a(t) if t == self.start + self.projection_months - 1 else 0.0

    def out(self, t: int) -> float:
        if t == 0:
            return 100.0
        return self.out(t - 1) - self.paid(t)


class HorizonPropertyModel(_Base):
    """프로퍼티가 지평선의 길이를 읽습니다. 기록 변수의 본문에는 보이지 않습니다."""

    @property
    def final(self) -> int:
        return self.projection_months - 1

    def out(self, t: int) -> float:
        return self.a(t) + self.final


def _classify(model_cls: type, monkeypatch, capsys, horizon: int = 12) -> str:
    from uju.run import job as runjob

    monkeypatch.setattr(runjob, "root_job", lambda: {"projection_months": horizon})
    monkeypatch.setattr(build_vars, "configured_vars", lambda override=None: [OutputSpec("out", 0)])
    analyzer = ModelAnalyzer(model_cls)
    times.report_horizon(closure.Closure.build(analyzer))
    return capsys.readouterr().out


def test_a_read_at_the_valuation_point_is_exact(monkeypatch, capsys) -> None:
    out = _classify(OriginReadModel, monkeypatch, capsys)
    assert "Exact within the horizon: out" in out


def test_a_forward_only_output_is_exact_inside_the_horizon(monkeypatch, capsys) -> None:
    out = _classify(ForwardModel, monkeypatch, capsys)
    assert "[info] projection_months = 12 < uju_spec.calc_end_max = 300" in out
    assert "Exact within the horizon: out" in out


def test_a_present_value_depends_on_the_horizon(monkeypatch, capsys) -> None:
    out = _classify(BackwardModel, monkeypatch, capsys)
    assert "Horizon-dependent: out" in out


def test_a_free_index_read_is_exact(monkeypatch, capsys) -> None:
    """`t` 도 정수도 평가 시점도 아닌 시점에서 읽히는 루프는 엔진이 전체 기간을 계산합니다."""
    for model_cls in (FreeIndexModel, EarlyFreeIndexModel, FullLayerModel):
        assert "Exact within the horizon: out" in _classify(model_cls, monkeypatch, capsys), model_cls


def test_a_read_that_is_never_after_t_is_exact(monkeypatch, capsys) -> None:
    """모듈의 정수 상수와 읽는 곳을 감싼 조건으로 `t` 이하인 것을 압니다."""
    for model_cls in (NamedLagModel, GuardedReadModel):
        assert "Exact within the horizon: out" in _classify(model_cls, monkeypatch, capsys), model_cls


def test_a_read_after_t_depends_on_the_horizon(monkeypatch, capsys) -> None:
    """지평선 앞의 몇 달이 지평선 뒤를 읽습니다. 자기의 앞 시점도 읽어 앞에서부터 계산하는 메서드도 같습니다."""
    for model_cls in (AheadWithOwnPastModel, AheadChoiceModel, AheadPropertyModel):
        assert "Horizon-dependent: out" in _classify(model_cls, monkeypatch, capsys), model_cls
    assert "Possibly horizon-dependent: out" in _classify(UnknownAheadModel, monkeypatch, capsys)


def test_a_property_that_reads_through_a_local_named_t_is_flagged(monkeypatch, capsys) -> None:
    assert "Possibly horizon-dependent: out" in _classify(PropertyTimeNameModel, monkeypatch, capsys)
    assert "Exact within the horizon: out" in _classify(PropertyOtherNameModel, monkeypatch, capsys)


def test_reading_the_length_of_the_horizon_depends_on_it(monkeypatch, capsys) -> None:
    for model_cls in (HorizonValueModel, HorizonConditionModel, HorizonPropertyModel):
        out = _classify(model_cls, monkeypatch, capsys)
        assert "Horizon-dependent: out" in out, model_cls
        assert "or read projection_months" in out


def test_a_full_layer_that_reads_a_cut_layer_is_flagged(monkeypatch, capsys) -> None:
    """전체 기간을 계산하는 루프가 지평선 뒤에서 읽는 앞 루프의 값은 계산하지 않은 0 입니다."""
    for model_cls in (CutLayerModel, CutLayerPropertyModel, CutLayerRecordModel):
        assert "Possibly horizon-dependent: out" in _classify(model_cls, monkeypatch, capsys), model_cls


def test_the_offset_of_the_valuation_point_counts(monkeypatch, capsys) -> None:
    """`calc_origin = "start - 12"` 이면 `a(self.start)` 는 지평선이 12 이하일 때 지평선 뒤입니다."""
    assert "Possibly horizon-dependent: out" in _classify(ShiftedOriginModel, monkeypatch, capsys, horizon=12)
    assert "Exact within the horizon: out" in _classify(ShiftedOriginModel, monkeypatch, capsys, horizon=13)


def test_a_present_value_read_at_another_time_depends_on_the_horizon(monkeypatch, capsys) -> None:
    for model_cls in (ValuationPresentValueModel, PropertyPresentValueModel):
        assert "Horizon-dependent: out" in _classify(model_cls, monkeypatch, capsys), model_cls


def test_a_fixed_time_at_or_past_the_horizon_length_is_flagged(monkeypatch, capsys) -> None:
    """`a(24)` 는 지평선이 24 이하이면 평가 시점이 0 인 계약에서 지평선 뒤이고, 25 이상이면 언제나 안입니다."""
    fixed = (IntegerReadModel, PropertyIntegerReadModel, NamedIntegerReadModel, EnumReadModel, AfterOriginReadModel)
    for model_cls in fixed:
        assert "Possibly horizon-dependent: out" in _classify(model_cls, monkeypatch, capsys, horizon=24), model_cls
        assert "Exact within the horizon: out" in _classify(model_cls, monkeypatch, capsys, horizon=25), model_cls
    assert "Exact within the horizon: out" in _classify(LocalNameReadModel, monkeypatch, capsys, horizon=24)


def test_the_note_does_not_promise_values_up_to_the_horizon(monkeypatch, capsys) -> None:
    """뒤의 층이 지평선 뒤에서 읽는 층의 현가는 만기까지의 값이라, 「다를 수 있다」고만 말합니다."""
    out = _classify(BackwardModel, monkeypatch, capsys)
    assert "can differ from the values computed to maturity" in " ".join(out.split())


def test_no_note_when_the_horizon_covers_the_axis(monkeypatch, capsys) -> None:
    out = _classify(ForwardModel, monkeypatch, capsys, horizon=300)
    assert "[info]" not in out
    assert "Exact within the horizon: out" in out
