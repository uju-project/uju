"""`uju check` 의 `return_types` 점검입니다. 반환 타입 주석이 없거나 지원하지 않는 타입인 정의를 찾습니다."""

from __future__ import annotations

from enum import IntEnum, StrEnum
from typing import Annotated

from modelsource import marked_line

from uju import Array, ModelSpec, Record, Shape, Uju, case, return_value
from uju.analysis.staticgates import RETURN_TYPES
from uju.cli import output as cli_output
from uju.cli.check import shape
from uju.cli.check.model import check_model


def _line(marker: str) -> int:
    return marked_line(__file__, marker)


def _found(model_cls: type) -> list[tuple[str, int, str]]:
    findings = [item.fields for item in RETURN_TYPES.findings(model_cls)]
    return [(item["attribute"], item["line"], item["form"]) for item in findings]


class Benefit(Record):
    AMOUNT: float


class _NoAnnotation(Uju):
    def loaded(self, t):  # 주석-없음
        return 2.0 * t


class _NoAnnotationProperty(Uju):
    @property
    def rate(self):  # 프로퍼티-주석-없음
        return 0.5


class _ListAnnotation(Uju):
    @property
    def loaded(self) -> list:  # list
        return [1.0, 2.0]


class _UnresolvedAnnotation(Uju):
    @property
    def loaded(self) -> NoSuchType:  # noqa: F821  # 풀리지-않는-이름
        return 1.0


class _Supported(Uju):
    @property
    def a(self) -> float:
        return 1.0

    @property
    def b(self) -> int:
        return 1

    @property
    def c(self) -> str:
        return "X"

    @property
    def d(self) -> bool:
        return True

    def e(self, t: int) -> Annotated[Array[float], Shape(3)]:
        out = return_value()
        out[0] = float(t)
        return out

    def f(self, t: int) -> Benefit:
        rec = return_value(Benefit)
        rec.AMOUNT = float(t)
        return rec

    def scaled(self, value: float):
        """시간 메서드도 프로퍼티도 아니므로 모델 속성이 아닙니다."""
        return value * 2.0


def test_a_missing_annotation_is_found_in_time_methods_and_properties() -> None:
    assert _found(_NoAnnotation) == [("loaded", _line("주석-없음"), "no return type annotation")]
    assert _found(_NoAnnotationProperty) == [("rate", _line("프로퍼티-주석-없음"), "no return type annotation")]


def test_an_unsupported_annotation_names_the_written_type() -> None:
    assert _found(_ListAnnotation) == [("loaded", _line("list"), "unsupported return type `list`")]
    assert _found(_UnresolvedAnnotation) == [
        ("loaded", _line("풀리지-않는-이름"), "unsupported return type `NoSuchType`")
    ]


def test_every_supported_form_passes_and_plain_methods_are_not_definitions() -> None:
    assert _found(_Supported) == []


class _Product(StrEnum):
    TL = "TL"
    UL = "UL"


class _CaseModel(Uju):
    uju_spec = ModelSpec(products=_Product)

    @case(_Product.TL)
    def out(self, t: int) -> float:
        return float(t)

    @case(_Product.UL)
    def out(self, t):  # 상품-UL
        return float(t)


def test_case_definitions_are_checked_one_by_one() -> None:
    assert _found(_CaseModel) == [("out", _line("상품-UL"), "no return type annotation")]


# =============================================================================
# uju check
# =============================================================================
MODEL_INIT = '''"""시간 메서드에 반환 타입 주석이 없는 모델입니다."""
from uju import Uju


class Model(Uju):
    @property
    def rate(self) -> float:
        return 0.5

    def cash(self, t):
        return self.rate + t
'''

#: `MODEL_INIT` 에서 `def cash` 의 줄.
CASH_LINE = 10


def test_the_sample_line_matches_the_source() -> None:
    assert MODEL_INIT.splitlines()[CASH_LINE - 1].strip() == "def cash(self, t):"


def test_check_reports_the_site_before_the_analyzer_and_exits_non_zero(load_package, capsys) -> None:
    module, model_cls = load_package("returntypemodel", MODEL_INIT)

    with cli_output.json_output(True) as report:
        status = check_model(module, model_cls)

    err = capsys.readouterr().err
    assert status == 1
    assert f"[error] cash:{CASH_LINE}: no return type annotation" in err
    assert RETURN_TYPES.hint in err
    assert "Model attributes:" not in err
    errors = [item for item in report.items if item["status"] == "error"]
    assert [(item["name"], item["attribute"], item["line"]) for item in errors] == [("return_types", "cash", CASH_LINE)]


def test_check_says_ok_when_every_definition_is_annotated(capsys) -> None:
    assert shape.report_static_gate(RETURN_TYPES, _Supported)
    assert capsys.readouterr().out == "  [ok] every definition has a supported return type annotation\n"


class _Kind(IntEnum):
    LOW = 1
    HIGH = 2


class _IntEnumReturn(Uju):
    @property
    def kind(self) -> _Kind:
        return _Kind.HIGH

    def out(self, t: int) -> float:
        return float(self.kind) + t


def test_an_int_enum_return_is_supported() -> None:
    assert _found(_IntEnumReturn) == []


class _Family(StrEnum):
    TERM = "TERM"
    SAVINGS = "SAVINGS"


class _StrEnumReturn(Uju):
    @property
    def family(self) -> _Family:
        return _Family.SAVINGS

    def out(self, t: int) -> float:
        return (1.0 if self.family == _Family.SAVINGS else 0.0) + t


def test_a_str_enum_return_is_supported() -> None:
    assert _found(_StrEnumReturn) == []
