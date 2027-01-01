"""`uju inspect var NAME` 을 확인합니다.

변수 하나의 정의 위치, 상품별 정의, 의존 관계, 계산 여부를 보이는 명령입니다.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from modelfolder import json_document, write_config, write_work_folder

from uju.cli.main import main

#: 모델 패키지의 이름입니다. 다른 테스트의 패키지와 겹치지 않습니다.
PACKAGE = "varmodel"

#: 상품이 셋인 모델입니다. 상품마다 정의가 다른 이름, UL 에만 있는 이름, 강한 의존과 약한 의존이 있습니다.
MODEL_SOURCE = '''from enum import StrEnum

from uju import Uju, ModelSpec, case


class Product(StrEnum):
    UL = "UL"
    TL = "TL"
    WL = "WL"


class Helper:
    """모델 클래스가 섞어 받는 도우미."""

    def python_lookup(self, key: str) -> float:
        return 1.0


class Model(Uju, Helper):
    uju_spec = ModelSpec(products=Product)

    @property
    def base(self) -> float:
        """아무것도 읽지 않는 정의입니다."""
        return 1.0

    def leaf(self, t: int) -> float:
        return self.base

    def slow(self, t: int) -> float:
        """도우미를 불러 파이썬에 남는 속성."""
        return self.python_lookup("K")

    @case(Product.UL)
    def rate(self, t: int) -> float:
        """UL 의 요율."""
        return self.leaf(t)

    @case(Product.TL)
    def rate(self, t: int) -> float:
        """TL 의 요율."""
        return self.leaf(t) * 2.0

    @case.default
    def rate(self, t: int) -> float:
        """상품을 적지 않은 기본 요율."""
        return self.leaf(t - 1)

    @case(Product.UL)
    def only_ul(self, t: int) -> float:
        """UL 에만 정의가 있습니다."""
        return self.leaf(t)

    def out(self, t: int) -> float:
        return self.rate(t) + self.leaf(t - 1) + self.slow(t)

    def aside(self, t: int) -> float:
        """아무도 읽지 않는 정의입니다."""
        return self.base
'''


@pytest.fixture
def project(tmp_path):
    """상품 `ul` 과 기록 변수 `out` 을 고른 작업 폴더입니다."""
    return write_work_folder(tmp_path / PACKAGE, MODEL_SOURCE, vars={"out": [0]}, policies={}, products=["ul"]).root


def _var(root: Path, capsys, *argv: str) -> tuple[int, str, str]:
    status = main(["-C", str(root), "inspect", "var", *argv])
    captured = capsys.readouterr()
    return status, captured.out, captured.err


# =============================================================================
# 정의 위치와 성질
# =============================================================================
def test_a_time_method_names_its_definition_and_traits(project, capsys) -> None:
    status, out, _err = _var(project, capsys, "rate")

    assert status == 0
    assert "[ul] rate" in out
    assert "  Defined   " in out and "Model" in out and PACKAGE in out
    assert "  Traits    time method" in out and "forward" in out
    assert "UL 의 요율." in out  # docstring 의 첫 줄입니다


def test_a_property_says_it_is_a_property(project, capsys) -> None:
    status, out, _err = _var(project, capsys, "base")

    assert status == 0
    assert "property" in out
    assert "아무것도 읽지 않는 정의입니다." in out
    # 프로퍼티에는 시간 방향이 없습니다.
    assert "forward" not in out and "backward" not in out


# =============================================================================
# 의존과 역의존
# =============================================================================
def test_strong_and_weak_edges_run_both_ways(project, capsys) -> None:
    """`leaf` 는 `rate` 가 강하게(`t`), `out` 이 약하게(`t - 1`) 읽습니다."""
    status, out, _err = _var(project, capsys, "leaf")

    assert status == 0
    assert "strong: base" in out  # leaf 가 읽는 이름입니다
    assert "Used by (who reads it)" in out

    status, out, _err = _var(project, capsys, "leaf", "--json")
    document = json_document(out)
    assert document["depends_on"] == {"strong": ["base"], "weak": []}
    # `rate` 와 `only_ul` 이 `self.leaf(t)` 로 강하게, `out` 이 `self.leaf(t - 1)` 로 약하게 읽습니다.
    assert document["used_by"]["strong"] == ["only_ul", "rate"]
    assert document["used_by"]["weak"] == ["out"]


def test_the_closure_follows_strong_and_weak_together(project, capsys) -> None:
    """`--closure` 는 약한 의존도 따라가 `out` 에서 `base` 까지 찾습니다."""
    status, out, _err = _var(project, capsys, "out", "--json")

    assert status == 0
    document = json_document(out)
    assert sorted(document["depends_on"]["strong"]) == ["rate", "slow"]
    assert document["depends_on"]["weak"] == ["leaf"]
    # rate, slow, leaf, base 넷입니다.
    assert document["closure"]["depends_on"] == 4
    assert document["closure"]["used_by"] == 0


# =============================================================================
# 상품별 정의
# =============================================================================
def test_case_products_say_which_definition_wins(project, capsys) -> None:
    """`@case` 로 나눈 이름은 상품마다 쓰는 정의가 다릅니다. 정의가 없는 상품은 `@case.default` 를 씁니다."""
    status, out, _err = _var(project, capsys, "rate", "--json")

    assert status == 0
    products = {item["product"]: item for item in json_document(out)["products"]}
    assert set(products) == {"UL", "TL", "WL"}
    # 상품을 적은 정의를 먼저 씁니다.
    assert products["UL"]["line"] != products["TL"]["line"]
    assert not products["UL"]["default"] and not products["TL"]["default"]
    # WL 을 적은 정의가 없으므로 기본 정의를 씁니다.
    assert products["WL"]["default"] is True


def test_a_product_without_a_definition_says_so(project, capsys) -> None:
    """`only_ul` 은 UL 에만 정의가 있습니다. 다른 상품에는 정의가 없다고 적습니다."""
    status, out, _err = _var(project, capsys, "only_ul", "--json")

    assert status == 0
    products = {item["product"]: item for item in json_document(out)["products"]}
    assert products["UL"]["module"] is not None
    assert products["TL"]["module"] is None and products["TL"]["line"] is None


def test_choosing_a_product_without_the_definition_is_an_answer(project, capsys) -> None:
    """고른 상품에 정의가 없으면 그렇게 적고 종료 코드 0 입니다."""
    status, out, _err = _var(project, capsys, "only_ul", "--product", "tl")

    assert status == 0
    assert "Defined   none" in out or "the chosen product has no definition" in out

    status, out, _err = _var(project, capsys, "only_ul", "--product", "tl", "--json")
    document = json_document(out)
    assert status == 0 and document["definition"] is None
    assert document["computed"]["reason"] == "the chosen product has no definition"


# =============================================================================
# 계산 여부
# =============================================================================
def test_a_variable_in_the_closure_is_computed(project, capsys) -> None:
    status, out, _err = _var(project, capsys, "leaf", "--json")

    assert status == 0
    computed = json_document(out)["computed"]
    assert computed == {"status": "computed", "reason": "computed for the current recorded variables"}


def test_a_variable_outside_the_closure_is_not_computed(project, capsys) -> None:
    """`aside` 는 아무도 읽지 않아 이번 기록 변수로는 계산하지 않습니다."""
    status, out, _err = _var(project, capsys, "aside", "--json")

    assert status == 0
    computed = json_document(out)["computed"]
    assert computed["status"] == "not_computed"
    assert "not computed for the current recorded variables" == computed["reason"]


def test_without_recorded_variables_only_the_computed_column_gives_up(project, capsys) -> None:
    """기록 변수가 없으면 계산 여부에 이유를 적고 나머지는 출력합니다."""
    write_config(project, "[build]\nproducts = ['ul']\n")

    status, out, _err = _var(project, capsys, "leaf", "--json")

    assert status == 0
    document = json_document(out)
    assert document["computed"]["status"] == "unknown"
    assert "There are no recorded variables" in document["computed"]["reason"]
    # 나머지 항목은 그대로입니다.
    assert document["definition"]["kind"] == "time_method"
    assert document["depends_on"]["strong"] == ["base"]


# =============================================================================
# 없는 이름
# =============================================================================
def test_an_unknown_name_suggests_a_near_one(project, capsys) -> None:
    status, _out, err = _var(project, capsys, "basee")

    assert status == 1
    assert "'basee' is not a variable of model" in err and "is not a variable" in err
    assert "Did you mean: base" in err


def test_a_framework_name_is_not_a_model_variable(project, capsys) -> None:
    """프레임워크의 이름은 모델이 다시 정의할 수 없으므로 모델의 변수가 아닙니다."""
    status, _out, err = _var(project, capsys, "at")

    assert status == 1
    assert "is a framework name, not a model variable" in err
    assert "uju function" in err

    status, _out, err = _var(project, capsys, "policy_field")
    assert status == 1
    assert "method of Uju" in err


def test_a_failed_query_writes_no_jsonjson_document(project, capsys) -> None:
    """중단하면 stdout 은 비어 있고 오류는 stderr 에 있습니다."""
    status, out, err = _var(project, capsys, "NOPE", "--json")

    assert status == 1
    assert out == ""
    assert "is not a variable" in err


# =============================================================================
# 사용법 오류
# =============================================================================
@pytest.mark.parametrize(
    "argv",
    [
        ["inspect", "var"],  # 이름이 없습니다
        ["inspect", "var", "A,B"],  # 쉼표로 나눈 목록은 `policy` 에만 씁니다
        ["inspect", "var", "base", "--scenario", "1"],  # `policy` 의 옵션입니다
        ["inspect", "var", "base", "--shard", "out"],
        ["inspect", "boundary", "base"],  # 없는 대상입니다
    ],
)
def test_mismatched_arguments_are_a_usage_error(project, argv) -> None:
    with pytest.raises(SystemExit) as caught:
        main(["-C", str(project), *argv])
    assert caught.value.code == 2


# =============================================================================
# --json 문서
# =============================================================================
def test_json_carries_every_column_the_table_shows(project, capsys) -> None:
    human, _out, _err = _var(project, capsys, "rate")
    status, out, _err = _var(project, capsys, "rate", "--json")

    assert status == human == 0
    document = json_document(out)
    assert document["target"] == "var" and document["name"] == "rate"
    assert document["product"] == "ul"
    definition = document["definition"]
    assert definition["class_name"] == "Model" and definition["line"] > 0
    assert definition["kind"] == "time_method" and definition["return_kind"] == "scalar"
    assert definition["record"] is None and definition["time_direction"] == "forward"
    assert definition["description"] == "UL 의 요율."
    assert set(document) >= {"products", "depends_on", "used_by", "closure", "computed", "outputs"}
