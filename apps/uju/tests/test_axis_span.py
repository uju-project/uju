"""모델이 선언하는 계산 구간(`ModelSpec` 의 `calc_origin` 과 `calc_end`)의 문법과 검사입니다."""

from types import SimpleNamespace

import pytest

from uju.definitions import DefinitionKind
from uju.timeaxis import AxisPoint, describe_span, parse_axis_point, validate_axis_point, validate_axis_span


def _attribute(kind: DefinitionKind, *, is_scenario_dependent: bool = False) -> SimpleNamespace:
    """검사가 읽는 것만 있는 `AttributeInfo` 입니다."""
    return SimpleNamespace(kind=kind, is_scenario_dependent=is_scenario_dependent)


ATTRIBUTES = {
    "months_since_issue": _attribute(DefinitionKind.PROPERTY),
    "months_in_force": _attribute(DefinitionKind.TIME_METHOD),
    "scenario_start": _attribute(DefinitionKind.PROPERTY, is_scenario_dependent=True),
}


@pytest.mark.parametrize(
    ("text", "name", "offset"),
    [
        ("last_month", "last_month", 0),
        ("last_month + 6", "last_month", 6),
        ("last_month - 2", "last_month", -2),
        ("last_month+6", "last_month", 6),
        ("  last_month  ", "last_month", 0),
        ("0", "", 0),
        ("120", "", 120),
    ],
)
def test_a_point_is_a_name_and_one_integer(text, name, offset) -> None:
    assert parse_axis_point(text, context="calc_end") == AxisPoint(text=text.strip(), name=name, offset=offset)


@pytest.mark.parametrize("text", ["a + b", "1 + x", "x(3)", "-5", "x * 2", "x + 1.5"])
def test_any_other_expression_is_an_error(text) -> None:
    """더 복잡한 식은 모델의 프로퍼티로 만듭니다. 그래야 틀린 식의 위치를 모델 소스에서 가리킬 수 있습니다."""
    with pytest.raises(ValueError, match="the grammar is"):
        parse_axis_point(text, context="calc_end")


@pytest.mark.parametrize("text", ["", None])
def test_an_empty_text_declares_nothing(text) -> None:
    assert parse_axis_point(text, context="calc_origin") is None


@pytest.mark.parametrize("text", ["months_since_issue + 6", "0"])
def test_a_property_or_an_integer_is_accepted(text) -> None:
    validate_axis_point(parse_axis_point(text, context="calc_end"), ATTRIBUTES, context="calc_end")


@pytest.mark.parametrize(
    ("name", "message"),
    [
        # 시간 루프를 시작하기 전에 값이 있어야 합니다.
        ("months_in_force", "is a time method"),
        # 계산 구간은 모든 시나리오에서 같습니다.
        ("scenario_start", "depends on the scenario"),
        ("unknown", "names a variable the model does not have"),
    ],
)
def test_a_name_that_cannot_give_the_point_is_an_error(name, message) -> None:
    point = parse_axis_point(name, context="calc_origin")
    with pytest.raises(ValueError, match=message):
        validate_axis_point(point, ATTRIBUTES, context="calc_origin")


def _span(origin: str, end: str) -> tuple[AxisPoint | None, AxisPoint | None]:
    return parse_axis_point(origin, context="calc_origin"), parse_axis_point(end, context="calc_end")


def test_an_empty_span_is_an_error() -> None:
    with pytest.raises(ValueError, match="must be before"):
        validate_axis_span(*_span("12", "12"))


def test_a_span_with_a_name_is_not_compared() -> None:
    """이름의 값은 계약마다 다르므로 실행할 때 비교합니다."""
    validate_axis_span(*_span("last_month", "0"))


def test_the_span_is_described_as_written() -> None:
    assert describe_span(*_span("months_since_issue", "last_month + 6")) == "[months_since_issue, last_month + 6)"
    assert describe_span(None, None) == "[0, projection_months)"
