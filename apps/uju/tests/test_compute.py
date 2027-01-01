"""모델 전체나 고른 변수를 파이썬 경로로 계산하는 `uju.compute` 입니다. `Uju.compute` 가 부릅니다."""

import csv
import gc
import logging
import weakref
from typing import Annotated

import numpy as np
import pytest

from uju.compute import ComputeSession, model_ir, prepare_bodies
from uju.core import Uju
from uju.definitions import return_value
from uju.ir import pyfunction
from uju.schema import Array, Record, Shape


class _Rec(Record):
    x: float


class _Model(Uju):
    @property
    def a(self) -> float:
        return 2.0

    @property
    def rec(self) -> _Rec:
        r = return_value(_Rec)
        r["x"] = 1.0
        return r

    def f(self, t: int) -> float:
        if t <= 0:
            return self.a
        return self.a + float(self.f(t - 1))

    def b(self, t: int) -> float:
        last = int(self.projection_months) - 1
        if t >= last:
            return 1.0
        return float(self.b(t + 1)) + 1.0

    def mat(self, t: int) -> Annotated[Array[float], Shape(2, 3)]:
        out = return_value()
        for i in range(2):
            for j in range(3):
                out[i, j] = float(t)
        return out


def _model(cls=_Model, months=5):
    return cls(valuation_year=2025, valuation_month=12, projection_months=months)


# =============================================================================
# 고른 변수의 계산
# =============================================================================
class _ShiftDependencyModel(Uju):
    def base(self, t: int) -> float:
        return float(t)

    def target(self, t: int) -> float:
        last = int(self.projection_months) - 1
        if t >= last:
            return 0.0
        return float(self.base(t + 1))


class _NonTWeakDependencyModel(Uju):
    def base(self, t: int) -> float:
        return float(t)

    def target(self, t: int) -> float:
        return float(self.base(1))


def test_compute_all_returns_every_value_with_its_shape() -> None:
    m = _model(months=5)
    out = m.compute()

    assert set(out.dtype.names) == {"a", "rec", "f", "b", "mat"}

    assert out["a"].shape == ()
    assert out["rec"].dtype.names == ("x",)
    assert out["f"].shape == (5,)
    assert out["b"].shape == (5,)
    assert out["mat"].shape == (5, 2, 3)

    assert float(out["a"]) == 2.0
    assert float(out["rec"]["x"]) == 1.0
    assert np.allclose(out["f"], np.array([2.0, 4.0, 6.0, 8.0, 10.0]))
    assert np.allclose(out["b"], np.array([5.0, 4.0, 3.0, 2.0, 1.0]))
    assert np.allclose(out["mat"][3], np.full((2, 3), 3.0))


def test_compute_selected_outputs_only() -> None:
    m = _model(months=4)
    out = m.compute(["f", "mat"])

    # `outputs` 로 하나만 골라도 결과 배열에는 모든 정의의 필드가 있습니다.
    assert "mat" in out.dtype.names
    assert "a" in out.dtype.names  # 계산하지 않은 필드입니다

    assert out["f"].shape == (4,)

    assert out["mat"].shape == (4, 2, 3)

    assert np.allclose(out["f"], np.array([2.0, 4.0, 6.0, 8.0]))


def test_compute_closure_without_time_methods() -> None:
    """시간 메서드가 없는 정의만 있어도 계산합니다. 이때 시간 축의 길이는 0 입니다."""
    m = _model(months=4)
    out = m.compute(["a", "rec"])

    assert float(out["a"]) == 2.0
    assert float(out["rec"]["x"]) == 1.0


def test_compute_selected_outputs_include_weak_dependencies() -> None:
    m = _model(_ShiftDependencyModel)
    out = m.compute(["target"])

    # `target` 이 읽는 `base(t + 1)` 은 약한 의존입니다. `base` 도 함께 계산합니다.
    assert np.allclose(out["target"], np.array([1.0, 2.0, 3.0, 4.0, 0.0]))
    assert np.allclose(out["base"], np.array([0.0, 1.0, 2.0, 3.0, 4.0]))


def test_compute_selected_outputs_include_non_t_weak_dependencies() -> None:
    m = _model(_NonTWeakDependencyModel)
    out = m.compute(["target"])

    # `target` 이 읽는 `base(1)` 은 약한 의존입니다. `base` 도 함께 계산합니다.
    assert np.allclose(out["target"], np.array([1.0, 1.0, 1.0, 1.0, 1.0]))
    assert np.allclose(out["base"], np.array([0.0, 1.0, 2.0, 3.0, 4.0]))


def test_compute_writes_profile_csv_when_enabled(caplog, tmp_path) -> None:
    m = _model(months=3)
    profile_path = tmp_path / "profile.csv"

    with caplog.at_level(logging.INFO, logger="uju.computeprofile"):
        out = m.compute(["f", "mat"], profile=True, profile_path=profile_path)

    assert np.allclose(out["f"], np.array([2.0, 4.0, 6.0]))
    assert profile_path.exists()

    messages = [record.getMessage() for record in caplog.records]
    totals = [message.partition(":")[0] for message in messages[:-1]]
    assert totals == [
        "preprocess_total",
        "properties_total",
        "forward_loop_total",
        "backward_loop_total",
        "compute_total",
    ]
    assert messages[-1] == f"compute profile CSV saved: {profile_path}"

    rows = list(csv.DictReader(profile_path.open(encoding="utf-8")))
    assert any(row["section"] == "preprocess" and row["name"] == "preprocess_total" for row in rows)
    assert any(row["kind"] == "PROPERTY" and row["name"] == "a" for row in rows)
    assert any(row["kind"] == "TIME_METHOD" and row["name"] == "f" and row["calls"] == "3" for row in rows)
    assert any(row["kind"] == "TIME_METHOD" and row["name"] == "mat" and row["calls"] == "3" for row in rows)


def test_compute_profile_uses_non_overwriting_default_path(tmp_path, monkeypatch) -> None:
    m = _model(months=1)
    monkeypatch.chdir(tmp_path)

    m.compute(["f"], profile=True)

    m.compute(["f"], profile=True)

    profile_files = list(tmp_path.glob("uju_compute_profile_*.csv"))
    assert len(profile_files) == 2


def test_compute_without_names_returns_an_empty_record() -> None:
    m = _model(months=1)
    assert m.compute([]).dtype.names == ()


# =============================================================================
# 결과 레코드에 넣을 수 없는 값
# =============================================================================
#: 0 으로 두지 않고 중단합니다.
class _Inner(Record):
    CODE: str
    y: float


class _NamedRec(Record):
    NAME: str
    x: float
    INNER: _Inner


#: 고정폭 문자 필드(`schema.TYPE_DTYPES[str]`, 64자)보다 긴 문자입니다.
LONG_TEXT = "가나다라마바사아자차카타파하" * 6


class _StoreModel(Uju):
    @property
    def label(self) -> str:
        return "12"

    @property
    def long_label(self) -> str:
        return LONG_TEXT

    @property
    def labels(self) -> Annotated[Array[str], Shape(2)]:
        out = return_value()
        out[0] = "가"
        out[1] = "나"
        return out

    @property
    def named(self) -> _NamedRec:
        r = return_value(_NamedRec)
        r.NAME = "abc"
        r.x = 2.5
        inner = r.INNER
        inner["CODE"] = "in"
        inner["y"] = 1.5
        return r

    @property
    def nothing(self) -> float:
        return None

    @property
    def no_text(self) -> str:
        return None

    @property
    def not_text(self) -> Annotated[Array[str], Shape(2)]:
        return np.zeros(2)

    def state(self, t: int) -> str:
        if t == 0:
            return "start"
        return "later"

    def named_by_time(self, t: int) -> _NamedRec:
        r = return_value(_NamedRec)
        r.NAME = "first" if t == 0 else "next"
        r.x = float(t)
        return r

    @property
    def wrong(self) -> Annotated[Array[float], Shape(3)]:
        return np.zeros(2)


def test_text_definitions_keep_their_text() -> None:
    """문자 정의의 값은 문자 그대로입니다. 문자의 번호로 바뀌지 않습니다.

    프로퍼티, 시간 메서드, 문자 배열은 길이 제한이 없는 필드(object)이고, Record 의 문자 필드는 그 Record 의 dtype
    그대로입니다.
    """
    model = _StoreModel(valuation_year=2026, valuation_month=1, projection_months=3)
    out = model.compute(["label", "long_label", "labels", "state", "named", "named_by_time"])
    assert out["label"][()] == "12"
    assert out["long_label"][()] == LONG_TEXT
    assert out["labels"].tolist() == ["가", "나"]
    assert out["state"].tolist() == ["start", "later", "later"]
    assert out["named"]["NAME"] == "abc"
    assert float(out["named"]["x"]) == 2.5
    assert out["named"]["INNER"]["CODE"] == "in"
    assert float(out["named"]["INNER"]["y"]) == 1.5
    assert out["named_by_time"]["NAME"].tolist() == ["first", "next", "next"]
    assert out["named_by_time"]["x"].tolist() == [0.0, 1.0, 2.0]


def test_none_leaves_the_zero_of_its_kind() -> None:
    """`None` 은 그 종류의 0 입니다. 문자 정의에서는 빈 문자열입니다."""
    out = _StoreModel().compute(["nothing", "no_text"])
    assert float(out["nothing"]) == 0.0
    assert out["no_text"][()] == ""


def test_a_non_text_value_in_a_text_slot_stops() -> None:
    with pytest.raises(ValueError, match=r"definition not_text .*string"):
        _StoreModel().compute("not_text")


def test_a_value_that_does_not_fit_its_slot_stops_with_the_definition_and_both_shapes() -> None:
    with pytest.raises(ValueError, match=r"definition wrong .*shape \(3,\).*shape \(2,\)"):
        _StoreModel().compute("wrong")


# =============================================================================
# 앞서 계산한 값을 다시 쓰는 계산
# =============================================================================
def test_split_requests_match_one_request_byte_for_byte() -> None:
    whole = _model().compute(["a", "f", "mat", "b"])
    session = ComputeSession(_model())
    session.compute(["a"])
    session.compute(["f"])
    split = session.compute(["mat", "b"])
    assert split.dtype == whole.dtype
    assert split.tobytes() == whole.tobytes()
    assert session.done == {"a", "f", "mat", "b"}


def test_time_values_survive_a_request_of_properties_only() -> None:
    """프로퍼티만 더 요청해도 앞서 계산한 시간 메서드의 값은 그대로 남습니다."""
    session = ComputeSession(_model())
    session.compute(["f"])
    out = session.compute(["rec"])
    assert np.array_equal(out["f"], [2.0, 4.0, 6.0, 8.0, 10.0])
    assert float(out["rec"]["x"]) == 1.0


def test_a_request_inside_what_is_done_returns_the_same_values() -> None:
    session = ComputeSession(_model())
    first = session.compute(["f", "b"])
    again = session.compute(["a"])
    assert again.tobytes() == first.tobytes()


class _Counting(Uju):
    @property
    def base(self) -> float:
        return 3.0

    def one(self, t: int) -> float:
        return self.base + t

    def two(self, t: int) -> float:
        return self.base * t


def test_values_done_before_are_not_computed_again() -> None:
    session = ComputeSession(_model(_Counting))
    runs: list[str] = []
    run = session.evaluator._run

    def counted(definition, *time):
        runs.append(definition.name)
        return run(definition, *time)

    session.evaluator._run = counted
    session.compute(["one"])
    out = session.compute(["two"])
    assert runs.count("base") == 1
    assert np.array_equal(out["one"], [3.0, 4.0, 5.0, 6.0, 7.0])
    assert np.array_equal(out["two"], [0.0, 3.0, 6.0, 9.0, 12.0])


def test_compute_all_after_a_part_matches_compute_all() -> None:
    session = ComputeSession(_model())
    session.compute(["f"])
    assert session.compute().tobytes() == _model().compute().tobytes()


def test_prepare_bodies_compiles_the_closure_without_values() -> None:
    count = prepare_bodies(_Model, None, ["f"])
    assert count == 2  # f 와, f 가 읽는 a 입니다.
    definitions = model_ir(_Model).definitions()
    assert all(definition in pyfunction._BODIES for definition in definitions if definition.name in {"a", "f"})
    assert prepare_bodies(_Model) == len(definitions)


def _fresh_class():
    class Fresh(Uju):
        @property
        def a(self) -> float:
            return 2.0

        @property
        def rec(self) -> _Rec:
            r = return_value(_Rec)
            r["x"] = self.a
            return r

        def f(self, t: int) -> float:
            if t <= 0:
                return self.a
            return self.a + float(self.f(t - 1))

    return Fresh


def test_a_class_that_goes_away_takes_its_ir_and_bodies_with_it() -> None:
    """ujuboard 는 모델을 고칠 때마다 클래스를 새로 만듭니다. 이전 클래스의 IR 이 남으면 메모리가 계속 늘어납니다."""
    cls = _fresh_class()
    model = _model(cls, months=3)
    assert prepare_bodies(cls) == 3
    assert np.array_equal(model.compute(["f"])["f"], [2.0, 4.0, 6.0])
    ir = model_ir(cls)
    bodies = [weakref.ref(pyfunction.body_function(definition, ir.returns)) for definition in ir.definitions()]
    assert all(body() is not None for body in bodies)
    alive = weakref.ref(cls)
    del model, cls, ir
    gc.collect()
    assert alive() is None
    assert all(body() is None for body in bodies)


def test_a_subclass_does_not_take_its_parents_ir() -> None:
    parent = _fresh_class()

    assert "g" not in model_ir(parent).groups  # 부모의 IR 을 먼저 만듭니다.

    class Child(parent):
        def g(self, t: int) -> float:
            return self.f(t) * 10.0

    assert "g" in model_ir(Child).groups
    assert np.array_equal(_model(Child, months=3).compute(["g"])["g"], [20.0, 40.0, 60.0])


def test_a_changed_input_drops_the_kept_values() -> None:
    """실행 입력이 바뀌면 해석기와 계산한 값을 버립니다."""
    model = _model(_Counting)
    session = ComputeSession(model)
    session.compute(["one"])
    evaluator = session.evaluator
    session.compute(["two"])
    assert session.evaluator is evaluator  # 입력이 그대로면 이어서 씁니다.
    model.scenario_id = 2
    out = session.compute(["two"])
    assert session.evaluator is not evaluator
    assert session.done == {"base", "two"}  # 이전 입력으로 계산한 one 은 버렸습니다.
    assert out.tobytes() == _model(_Counting).compute(["two"]).tobytes()
