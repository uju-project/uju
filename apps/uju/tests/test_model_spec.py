"""모델의 선언 `ModelSpec` 입니다. 모델 클래스의 `uju_spec` 에 있습니다.

계산 구간처럼 모델만 아는 것을 모델의 소스에 적습니다. `uju.toml` 은 git 에 올리지 않으므로 모델과 함께 전달되지
않습니다. 선언의 자료형은 만들 때 확인하므로, 틀린 선언은 모델을 import 할 때 중단합니다.
"""

from __future__ import annotations

import dataclasses
from enum import StrEnum

import pytest

from uju import ModelSpec, Uju
from uju.spec import model_spec


class Product(StrEnum):
    TL = "TL"
    UL = "UL"


def test_an_empty_spec_declares_no_contract() -> None:
    """계산 구간은 평가 시점부터이고, 상품, 선택 필드, 계약 사이의 이어 쓰기가 없습니다."""
    spec = ModelSpec()

    assert (spec.calc_origin, spec.calc_end, spec.calc_end_max) == ("", "", None)
    assert spec.origin_point is None and spec.end_point is None
    assert spec.products == () and spec.optional_policy_fields == () and spec.carry_across_policies == ()


def test_a_class_without_a_spec_reads_the_empty_one() -> None:
    assert model_spec(Uju) == ModelSpec()
    assert model_spec(type("Plain", (), {})) == ModelSpec()


def test_the_declared_names_come_through_and_are_parsed() -> None:
    """축을 정하는 이름은 앞뒤 공백을 지웁니다. 해석한 점은 `origin_point` 와 `end_point` 로 읽습니다."""
    spec = ModelSpec(calc_origin="  MONTHS_SINCE_ISSUE  ", calc_end="LAST_MONTH + 1")

    assert (spec.calc_origin, spec.calc_end) == ("MONTHS_SINCE_ISSUE", "LAST_MONTH + 1")
    assert spec.origin_point is not None and spec.origin_point.name == "MONTHS_SINCE_ISSUE"
    assert spec.end_point is not None and (spec.end_point.name, spec.end_point.offset) == ("LAST_MONTH", 1)


@pytest.mark.parametrize("value", [0, 12, None, ["MONTHS_SINCE_ISSUE"], object()])
def test_a_non_string_axis_point_is_refused_with_the_reason(value: object) -> None:
    """숫자를 적으면 값이 아니라 이름을 적으라고 안내합니다."""
    with pytest.raises(TypeError, match="not a value"):
        ModelSpec(calc_origin=value)  # type: ignore[arg-type]


def test_the_axis_grammar_and_span_are_checked_when_the_spec_is_made() -> None:
    with pytest.raises(ValueError, match=r"ModelSpec\.calc_end"):
        ModelSpec(calc_end="LAST_MONTH * 2")
    with pytest.raises(ValueError, match="must be before"):
        ModelSpec(calc_origin="12", calc_end="6")


@pytest.mark.parametrize("value", ["300", 0, -1, True, 12.0])
def test_the_cap_is_a_positive_integer(value: object) -> None:
    with pytest.raises(TypeError, match="calc_end_max"):
        ModelSpec(calc_end_max=value)  # type: ignore[arg-type]


def test_products_take_an_enum_class_and_freeze_to_a_tuple() -> None:
    assert ModelSpec(products=Product).products == (Product.TL, Product.UL)
    assert ModelSpec(products=["A", "B"]).products == ("A", "B")
    with pytest.raises(TypeError):
        ModelSpec(products="TL")
    with pytest.raises(TypeError, match="hashable"):
        ModelSpec(products=[["TL"]])
    with pytest.raises(ValueError, match="twice"):
        ModelSpec(products=("TL", "TL"))


@pytest.mark.parametrize("field", ["optional_policy_fields", "carry_across_policies"])
def test_name_collections_are_tuples_of_names(field: str) -> None:
    """이름 하나를 문자열로 적으면 거절합니다. 같은 이름은 한 번만 남기고 순서는 적은 대로입니다."""
    assert getattr(ModelSpec(**{field: ["B", "A", "B"]}), field) == ("B", "A")
    with pytest.raises(TypeError, match="tuple"):
        ModelSpec(**{field: "X"})
    with pytest.raises(TypeError, match="non-empty names"):
        ModelSpec(**{field: ("X", "")})


def test_the_run_column_defaults_to_run_id_and_takes_a_pattern() -> None:
    """전역 표에서 이 실행의 값이 있는 열의 이름입니다. `{id}` 가 `run_id` 로 바뀝니다. 앞뒤 공백은 지웁니다."""
    assert ModelSpec().run_column == "run_{id}"
    assert ModelSpec(run_column="  scenario_{id}  ").run_column == "scenario_{id}"
    assert ModelSpec(run_column="{id}").run_column == "{id}"


@pytest.mark.parametrize("value", [7, None, ("run_{id}",), b"run_{id}"])
def test_a_non_string_run_column_is_refused_with_the_reason(value: object) -> None:
    with pytest.raises(TypeError, match=r"ModelSpec\.run_column must be a string") as caught:
        ModelSpec(run_column=value)  # type: ignore[arg-type]
    assert 'run_column="run_{id}"' in str(caught.value)


@pytest.mark.parametrize("value", ["run", "run_{ID}", "run_{id}_{id}", "", "run_{}"])
def test_the_run_column_contains_id_exactly_once(value: str) -> None:
    with pytest.raises(ValueError, match=r"ModelSpec\.run_column must contain \{id\} exactly once"):
        ModelSpec(run_column=value)


@pytest.mark.parametrize(
    "value", ["run_{id}_{x}", "{run}_{id}", "run_{id}}", "run_{{id}", "run\t_{id}", "run_{id}\n_x"]
)
def test_the_run_column_is_a_plain_column_name(value: str) -> None:
    """`{id}` 가 아닌 중괄호와 제어 문자는 쓸 수 없습니다."""
    with pytest.raises(ValueError, match=r"ModelSpec\.run_column must be a plain column name around \{id\}"):
        ModelSpec(run_column=value)


def test_the_spec_is_immutable_and_keyword_only() -> None:
    spec = ModelSpec(calc_end_max=12)

    with pytest.raises(dataclasses.FrozenInstanceError):
        spec.calc_end_max = 13  # type: ignore[misc]
    with pytest.raises(TypeError):
        ModelSpec("MONTHS_SINCE_ISSUE")  # type: ignore[misc]


def test_a_wrong_spec_on_a_plain_class_is_refused_where_it_is_read() -> None:
    """`Uju` 를 상속하지 않은 클래스는 만들 때 검사하지 않습니다. 선언을 읽을 때 확인합니다."""
    with pytest.raises(TypeError, match="ModelSpec instance"):
        model_spec(type("Plain", (), {"uju_spec": {"calc_origin": "X"}}))
