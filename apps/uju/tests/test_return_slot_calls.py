"""정의가 반환값을 만드는 방법을 확인합니다.

파이썬으로 실행하면 `return_value(…)` 는 부를 때마다 0 인 새 값을 만들지만, C 엔진에는 정의마다 반환값이 하나뿐입니다.
그래서 정의 하나가 두 번 부르거나 반환 타입과 다르게 부르면, 또는 Record 를 생성자로 만들면 분석을 중단합니다.
받은 반환값에 쓰고 돌려주지 않는 길이 있어도 중단합니다. C 엔진에는 쓴 값이 남고 파이썬은 0 을 돌려줍니다.
"""

from __future__ import annotations

import ast
from enum import StrEnum
from typing import Annotated

import numpy as np
import pytest
from modelsource import marked_line

from uju import Array, ModelSpec, Record, Shape, Uju, case, return_value
from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.findings import GateError
from uju.build import builder
from uju.build import vars as build_vars
from uju.callforms import RETURN_VALUE_CALL, RETURN_VALUE_OTHER, record_construction, return_slot_call
from uju.cli.check import shape
from uju.cli.check.model import check_model


def _line(marker: str) -> int:
    return marked_line(__file__, marker)


def _repeat(second: str, first_marker: str, first: str) -> str:
    return f"second return slot creation {second} in one definition (first: line {_line(first_marker)} {first})"


def _found(model_cls: type) -> list[tuple[str, int, str]]:
    """분석이 찾은 문제의 `(속성, 줄, 설명)` 입니다."""
    with pytest.raises(GateError) as caught:
        ModelAnalyzer(model_cls)
    assert caught.value.check == "return_slot_calls"
    fields = [found.fields for found in caught.value.findings]
    return [(item["attribute"], item["line"], item["form"]) for item in fields]


class _Pair(Record):
    A: Annotated[Array[float], Shape(2)]
    B: Annotated[Array[float], Shape(2)]


class _Other(Record):
    C: Annotated[Array[float], Shape(2)]


# =============================================================================
# 두 번 부르는 정의
# =============================================================================


class _TwiceInTimeMethod(Uju):
    def out(self, t: int) -> Annotated[Array[float], Shape(3)]:
        first = return_value()  # 시간-첫째
        second = return_value()  # 시간-둘째
        second[0] = first[0] + t
        return second


class _TwiceInProperty(Uju):
    @property
    def out(self) -> Annotated[Array[float], Shape(3)]:
        first = return_value()  # 프로퍼티-첫째
        second = return_value()  # 프로퍼티-둘째
        second[0] = first[0] + 1.0
        return second


class _RecordTwice(Uju):
    def pair(self, t: int) -> _Pair:
        rec = return_value(_Pair)  # 레코드-첫째
        again = return_value(_Pair)  # 레코드-둘째
        again.A[0] = rec.A[0] + t
        return again


def test_return_value_twice_in_a_time_method_is_a_second_slot() -> None:
    assert _found(_TwiceInTimeMethod) == [
        ("out", _line("시간-둘째"), _repeat("return_value()", "시간-첫째", "return_value()")),
    ]


def test_return_value_twice_in_a_property_is_a_second_slot() -> None:
    assert _found(_TwiceInProperty) == [
        ("out", _line("프로퍼티-둘째"), _repeat("return_value()", "프로퍼티-첫째", "return_value()")),
    ]


def test_a_record_slot_taken_twice_is_a_second_slot() -> None:
    assert _found(_RecordTwice) == [
        ("pair", _line("레코드-둘째"), _repeat("return_value(_Pair)", "레코드-첫째", "return_value(_Pair)")),
    ]


# =============================================================================
# 반환 타입과 다르게 부르는 정의
# =============================================================================


class _ArrayThenRecord(Uju):
    def out(self, t: int) -> Annotated[Array[float], Shape(3)]:
        out = return_value()  # 섞임-첫째
        rec = return_value(_Pair)  # 섞임-둘째
        out[0] = rec.A[0]
        return out


class _ClassInArray(Uju):
    def out(self, t: int) -> Annotated[Array[float], Shape(3)]:
        out = return_value(_Pair)  # 배열-반환-클래스
        return out


class _OtherRecord(Uju):
    def pair(self, t: int) -> _Pair:
        rec = return_value(_Other)  # 다른-레코드
        return rec


class _NoClassInRecordAndScalar(Uju):
    def pair(self, t: int) -> _Pair:
        rec = return_value()  # 레코드-반환-인자없음
        return rec

    @property
    def rate(self) -> float:
        value = return_value()  # 스칼라-반환
        return value


class _NotAClassArgument(Uju):
    def out(self, t: int) -> Annotated[Array[float], Shape(3)]:
        out = return_value(3)  # 인자-수
        return out


def test_the_array_slot_and_a_record_slot_are_counted_together() -> None:
    line = _line("섞임-둘째")

    assert _found(_ArrayThenRecord) == sorted(
        [
            ("out", line, _repeat("return_value(_Pair)", "섞임-첫째", "return_value()")),
            (
                "out",
                line,
                "return_value(_Pair) taking a Record for an array return (return type array); return_value()",
            ),
        ]
    )


def test_a_class_in_an_array_definition_is_found() -> None:
    assert _found(_ClassInArray) == [
        (
            "out",
            _line("배열-반환-클래스"),
            "return_value(_Pair) taking a Record for an array return (return type array); return_value()",
        ),
    ]


def test_a_record_other_than_the_return_type_is_found() -> None:
    assert _found(_OtherRecord) == [
        (
            "pair",
            _line("다른-레코드"),
            "return_value(_Other) taking a Record that is not the return type (return type _Pair); return_value(_Pair)",
        ),
    ]


def test_no_class_in_a_record_or_scalar_definition_is_found() -> None:
    assert _found(_NoClassInRecordAndScalar) == [
        (
            "pair",
            _line("레코드-반환-인자없음"),
            "return_value() without an argument for a Record return (return type _Pair); return_value(_Pair)",
        ),
        (
            "rate",
            _line("스칼라-반환"),
            "return_value() for a non-array return (return type float); return the value as is",
        ),
    ]


def test_an_argument_that_is_not_a_record_class_is_found() -> None:
    assert _found(_NotAClassArgument) == [
        (
            "out",
            _line("인자-수"),
            "return_value(3) whose argument is not a single package Record class (return type array); return_value()",
        ),
    ]


# =============================================================================
# Record 를 생성자로 만드는 정의
# =============================================================================


class _RecordConstructed(Uju):
    def pair(self, t: int) -> _Pair:
        rec = _Pair()  # 생성자-레코드-반환
        return rec

    def out(self, t: int) -> Annotated[Array[float], Shape(3)]:
        out = return_value()

        def inner() -> float:
            return _Other().C[0]  # 생성자-안쪽-함수

        out[0] = inner()
        return out


def test_a_record_constructed_inside_a_definition_is_found() -> None:
    assert _found(_RecordConstructed) == [
        (
            "out",
            _line("생성자-안쪽-함수"),
            "Record creation _Other() inside a definition; the C engine cannot create this new value: return_value(_Other)",
        ),
        (
            "pair",
            _line("생성자-레코드-반환"),
            "Record creation _Pair() inside a definition; the C engine cannot create this new value: return_value(_Pair)",
        ),
    ]


def test_the_error_message_says_attribute_line_and_form() -> None:
    with pytest.raises(ValueError) as caught:
        ModelAnalyzer(_TwiceInTimeMethod)

    message = str(caught.value)
    assert f"out:{_line('시간-둘째')}: second return slot creation return_value() in one definition" in message
    assert "np.zeros(shape)" in message
    assert "return_value(records.X)" in message


# =============================================================================
# 올바른 정의
# =============================================================================


#: 정의 밖에서는 Record 를 생성자로 만들어도 됩니다.
_TEMPLATE = _Pair()


class _OncePerDefinition(Uju):
    def vec(self, t: int) -> Annotated[Array[float], Shape(3)]:
        out = return_value()
        scratch = np.zeros(3)
        out[0] = scratch[0] + t
        return out

    @property
    def totals(self) -> Annotated[Array[float], Shape(3)]:
        out = return_value()
        out[1] = 1.0
        return out

    def pair(self, t: int) -> _Pair:
        rec = return_value(_Pair)
        rec.A[0] = self.vec(t)[0]
        return rec

    @property
    def fixed(self) -> _Pair:
        rec = return_value(_Pair)
        rec.B[1] = _TEMPLATE.B[1] + 2.0
        return rec


def test_one_call_per_definition_in_the_return_shape_passes() -> None:
    analyzer = ModelAnalyzer(_OncePerDefinition)

    assert {name: info.return_slot_calls for name, info in analyzer.attributes.items()} == {
        "vec": [],
        "totals": [],
        "pair": [],
        "fixed": [],
    }


def test_the_python_path_gives_the_zero_value_of_the_annotation() -> None:
    model = _OncePerDefinition(valuation_year=2025, valuation_month=1, projection_months=2)

    assert model.totals.tolist() == [0.0, 1.0, 0.0]
    assert type(model.fixed) is _Pair
    assert model.fixed.B.tolist() == [0.0, 2.0]


# =============================================================================
# 값을 돌려주지 않는 길
# =============================================================================


def _valueless(call: str) -> str:
    return (
        f"a path that returns no value after {call}; the C engine keeps what was written to the return slot and the "
        "Python path returns zeros: return the value on every path"
    )


class _WithoutValue(Uju):
    @property
    def rate(self) -> float:
        return 0.5

    @property
    def to_the_end(self) -> Annotated[Array[float], Shape(3)]:
        out = return_value()
        out[0] = self.rate  # 끝까지

    @property
    def bare(self) -> Annotated[Array[float], Shape(3)]:
        out = return_value()
        out[0] = self.rate
        return  # 값-없음

    def none(self, t: int) -> Annotated[Array[float], Shape(3)]:
        out = return_value()
        out[0] = self.rate + t
        return None  # None-반환

    @property
    def in_one_branch(self) -> Annotated[Array[float], Shape(3)]:
        out = return_value()
        out[0] = self.rate
        if self.rate > 1.0:
            return out
        out[1] = 2.0  # 한-갈래

    def pair(self, t: int) -> _Pair:
        rec = return_value(_Pair)
        if t == 0:
            return  # 첫-시점
        rec.A[0] = self.rate
        try:
            rec.B[0] = self.table_cell("RATES", t, "RATE")
        except KeyError:
            return rec
        while self.rate > 0.0:
            return rec
        rec.B[1] = 1.0  # 반복문-뒤

    @property
    def ends_in_a_block(self) -> Annotated[Array[float], Shape(3)]:
        out = return_value()
        if self.rate > 1.0:  # 마지막-블록
            out[0] = 1.0
            return out

    def in_a_loop(self, t: int) -> Annotated[Array[float], Shape(3)]:
        for step in range(3):
            if step == t:
                return  # 반복문-안
            out = return_value()
            out[step] = self.rate
        return out

    @property
    def last_is_bare(self) -> _Pair:
        rec = return_value(_Pair)
        if self.rate > 1.0:
            return rec
        else:
            return  # 마지막-값-없음


class _EveryPathWithValue(Uju):
    @property
    def rate(self) -> float:
        return 0.5

    @property
    def no_slot(self) -> Annotated[Array[float], Shape(3)]:
        if self.rate > 1.0:
            return np.ones(3)

    def before_the_slot(self, t: int) -> _Pair:
        if t < 0:
            return
        rec = return_value(_Pair)
        rec.A[0] = self.rate
        return rec

    @property
    def slot_in_one_branch(self) -> Annotated[Array[float], Shape(3)]:
        if self.rate > 1.0:
            out = return_value()
            out[0] = self.rate
            return out

    @property
    def branches(self) -> Annotated[Array[float], Shape(3)]:
        out = return_value()
        if self.rate > 1.0:
            out[0] = 1.0
            return out
        elif self.rate > 0.0:
            return out
        else:
            raise RuntimeError("no rate")

    def looked_up(self, t: int) -> Annotated[Array[float], Shape(3)]:
        out = return_value()
        with np.errstate(divide="ignore"):
            try:
                out[0] = self.table_cell("RATES", t, "RATE")
                return out
            except KeyError:
                return out

    def searched(self, t: int) -> _Pair:
        rec = return_value(_Pair)
        while True:
            rec.A[0] += self.rate
            for step in range(3):
                if step == t:
                    break
            if rec.A[0] > 2.0:
                return rec


def test_a_path_without_a_value_after_the_slot_is_named_by_its_line() -> None:
    assert _found(_WithoutValue) == [
        ("bare", _line("값-없음"), _valueless("return_value()")),
        ("ends_in_a_block", _line("마지막-블록"), _valueless("return_value()")),
        ("in_a_loop", _line("반복문-안"), _valueless("return_value()")),
        ("in_one_branch", _line("한-갈래"), _valueless("return_value()")),
        ("last_is_bare", _line("마지막-값-없음"), _valueless("return_value(_Pair)")),
        ("none", _line("None-반환"), _valueless("return_value()")),
        ("pair", _line("첫-시점"), _valueless("return_value(_Pair)")),
        ("pair", _line("반복문-뒤"), _valueless("return_value(_Pair)")),
        ("to_the_end", _line("끝까지"), _valueless("return_value()")),
    ]


def test_definitions_that_return_a_value_on_every_path_after_the_slot_pass() -> None:
    """반환값을 받기 전에 값 없이 끝나는 길은 두 경로가 모두 0 을 돌려주므로 통과합니다."""
    analyzer = ModelAnalyzer(_EveryPathWithValue)

    assert {name: info.return_slot_calls for name, info in analyzer.attributes.items()} == {
        "rate": [],
        "no_slot": [],
        "before_the_slot": [],
        "slot_in_one_branch": [],
        "branches": [],
        "looked_up": [],
        "searched": [],
    }


class _Product(StrEnum):
    TL = "TL"
    UL = "UL"


class _CaseOnceEach(Uju):
    uju_spec = ModelSpec(products=_Product)

    @case(_Product.TL)
    def out(self, t: int) -> Annotated[Array[float], Shape(3)]:
        out = return_value()
        out[0] = 1.0
        return out

    @case(_Product.UL)
    def out(self, t: int) -> Annotated[Array[float], Shape(3)]:
        out = return_value()
        out[1] = 2.0
        return out


class _CaseTwiceInOne(Uju):
    uju_spec = ModelSpec(products=_Product)

    @case(_Product.TL)
    def out(self, t: int) -> Annotated[Array[float], Shape(3)]:
        out = return_value()
        out[0] = 1.0
        return out

    @case(_Product.UL)
    def out(self, t: int) -> Annotated[Array[float], Shape(3)]:
        first = return_value()  # 상품-UL-첫째
        second = return_value()  # 상품-UL-둘째
        second[1] = first[1]
        return second


def test_case_definitions_are_counted_one_by_one() -> None:
    union = ModelAnalyzer(_CaseOnceEach)

    assert union.attributes["out"].return_slot_calls == []
    assert union.for_product(_Product.TL).attributes["out"].return_slot_calls == []
    assert union.for_product(_Product.UL).attributes["out"].return_slot_calls == []


def test_a_second_slot_in_one_case_definition_names_that_definition() -> None:
    assert _found(_CaseTwiceInOne) == [
        ("out", _line("상품-UL-둘째"), _repeat("return_value()", "상품-UL-첫째", "return_value()")),
    ]
    assert ModelAnalyzer(_CaseTwiceInOne, product=_Product.TL).attributes["out"].return_slot_calls == []


def test_a_models_own_return_value_is_not_a_return_slot() -> None:
    def return_value() -> np.ndarray:
        return np.zeros(3)

    class Own(Uju):
        def out(self, t: int) -> Annotated[Array[float], Shape(3)]:
            first = return_value()
            second = return_value()
            second[0] = first[0] + t
            return second

    assert ModelAnalyzer(Own).attributes["out"].return_slot_calls == []


def test_a_models_own_function_named_like_a_record_is_not_a_construction() -> None:
    def _Other() -> float:
        return 1.0

    class Own(Uju):
        @property
        def rate(self) -> float:
            return _Other()

    assert ModelAnalyzer(Own).attributes["rate"].return_slot_calls == []


# =============================================================================
# 호출을 알아보는 함수
# =============================================================================


@pytest.mark.parametrize(
    ("source", "namespace", "expected"),
    [
        ("return_value()", {"return_value": return_value}, RETURN_VALUE_CALL),
        ("return_value()", {}, None),
        ("return_value(_Pair)", {"return_value": return_value}, "_Pair"),
        ("return_value(records._Pair)", {"return_value": return_value}, "_Pair"),
        ("return_value(self._Pair)", {"return_value": return_value}, RETURN_VALUE_OTHER),
        ("return_value(_Missing)", {"return_value": return_value}, RETURN_VALUE_OTHER),
        ("return_value(_Pair, _Other)", {"return_value": return_value}, RETURN_VALUE_OTHER),
        ("return_value(3)", {"return_value": return_value}, RETURN_VALUE_OTHER),
        ("np.zeros(3)", {"return_value": return_value}, None),
        ("_Pair()", {}, None),
        ("records._Pair()", {}, None),
    ],
)
def test_return_slot_call(source: str, namespace: dict, expected: str | None) -> None:
    call = ast.parse(source, mode="eval").body

    assert return_slot_call(call, {"_Pair", "_Other"}, namespace) == expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("_Pair()", "_Pair"),
        ("records._Pair()", "_Pair"),
        ("_Pair(1)", "_Pair"),
        ("self._Pair()", None),
        ("_Missing()", None),
        ("return_value(_Pair)", None),
    ],
)
def test_record_construction(source: str, expected: str | None) -> None:
    call = ast.parse(source, mode="eval").body

    assert record_construction(call, {"_Pair", "_Other"}) == expected


# =============================================================================
# uju build, uju index, uju check
# =============================================================================

PACKAGE = "slotmodel"

MODEL_INIT = '''"""`return_value()` 를 두 번 부르는 정의와 Record 를 생성자로 만드는 정의가 있는 모델입니다."""
from typing import Annotated

from uju import Uju, Array, Shape, return_value

from . import records


class Model(Uju):
    @property
    def rate(self) -> float:
        return 0.03

    def cash(self, t: int) -> Annotated[Array[float], Shape(2)]:
        first = return_value()
        second = return_value()
        second[0] = first[0] + self.rate
        return second

    def pair_out(self, t: int) -> records.pair:
        rec = records.pair()
        rec.A = self.rate
        return rec
'''

RECORDS = """from uju import Record


class pair(Record):
    A: float
"""

#: `MODEL_INIT` 에서 두 `return_value()` 와 Record 생성자의 줄.
FIRST_LINE, SECOND_LINE, CONSTRUCTION_LINE = 15, 16, 21


@pytest.fixture()
def model(load_package):
    return load_package(PACKAGE, {"__init__.py": MODEL_INIT, "records.py": RECORDS})


def test_the_sample_lines_match_the_source() -> None:
    lines = MODEL_INIT.splitlines()

    assert lines[FIRST_LINE - 1].strip() == "first = return_value()"
    assert lines[SECOND_LINE - 1].strip() == "second = return_value()"
    assert lines[CONSTRUCTION_LINE - 1].strip() == "rec = records.pair()"


def test_build_and_index_stop_before_writing_anything(model, tmp_path) -> None:
    module, model_cls = model
    index_dir = tmp_path / "index-out"
    build_dir = tmp_path / "build-out"
    pattern = rf"cash:{SECOND_LINE}: second return slot creation return_value\(\) in one definition"

    with pytest.raises(ValueError, match=pattern):
        builder.index(model_cls, str(index_dir))
    with pytest.raises(ValueError, match=pattern):
        builder.run(module, model_cls, str(build_dir), outputs=build_vars.configured_vars("cash"))

    assert not [path for path in index_dir.rglob("*") if path.is_file()]
    assert not build_dir.exists() or not [path for path in build_dir.rglob("*") if path.is_file()]


def test_check_reports_each_site_and_exits_non_zero(model, capsys) -> None:
    module, model_cls = model

    status = check_model(module, model_cls)

    err = capsys.readouterr().err
    assert status == 1
    assert (
        f"[error] cash:{SECOND_LINE}: second return slot creation return_value() in one definition "
        f"(first: line {FIRST_LINE} return_value())" in err
    )
    assert (
        f"[error] pair_out:{CONSTRUCTION_LINE}: Record creation records.pair() inside a definition; "
        "the C engine cannot create this new value: return_value(records.pair)" in err
    )
    assert "np.zeros(shape)" in err


def test_check_says_ok_when_every_definition_makes_its_slot_once(capsys) -> None:
    assert shape.report_analyzer_gates(_OncePerDefinition) is not None
    assert (
        "[ok] each definition creates its return slot once, in the form of the return annotation, and returns a value "
        "on every path" in capsys.readouterr().out
    )
