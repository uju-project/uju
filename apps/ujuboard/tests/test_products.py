"""보드는 상품 하나의 그래프를 보이고, 계약 파일이 상품을 정하면 그 상품을 봅니다."""

from __future__ import annotations

import pytest
from boards import PRODUCT_MODEL, Board, WorkFolder

_CONFIG = "[build]\nproducts = [{products}]\n\n[run]\nprojection_months = 2\n"


@pytest.fixture
def work(work: WorkFolder) -> WorkFolder:
    work.write_model(PRODUCT_MODEL)
    work.write_config(_CONFIG.format(products='"TL", "UL"'))
    return work


def _variables(board: Board) -> set[str]:
    return {variable["name"] for variable in board.get("/api/variables").json()}


def test_the_first_product_is_shown_at_first(work) -> None:
    board = work.open()
    model = board.compute()
    assert (model["products"], model["product"], model["variable_count"]) == (["tl", "ul"], "tl", 2)
    assert _variables(board) == {"width", "bonus"}
    assert board.value("bonus")["series"][0]["values"] == [4.0, 4.0]


def test_the_policy_file_chooses_the_product(work) -> None:
    policies = work.write_policies("UL_FILE", AGE=[30])
    board = work.open()

    model = board.compute(policy_filepath=str(policies))

    assert model["product"] == "ul"
    assert _variables(board) == {"width", "bonus", "only_ul"}
    assert board.value("bonus")["series"][0]["values"] == [300.0, 300.0]

    # 계약 파일을 비워도 고른 상품을 계속 봅니다.
    assert board.compute(policy_filepath=None)["product"] == "ul"
    assert board.value("bonus")["series"][0]["values"] == [300.0, 300.0]


def test_the_board_starts_with_the_product_of_the_policy_file(work) -> None:
    work.write_policies("UL_FILE", AGE=[30])
    work.write_config(_CONFIG.format(products='"TL", "UL"') + 'policy_dir = "policies"\n')
    assert work.open().model()["product"] == "ul"


def test_a_product_that_is_not_on_the_board_is_not_computed(work) -> None:
    policies = work.write_policies("UL_FILE", AGE=[30])
    work.write_config(_CONFIG.format(products='"TL"'))
    board = work.open()

    refused = board.post("/api/model/compute", json={"policy_filepath": str(policies)})

    assert refused.status_code == 400
    detail = refused.json()["detail"]["detail"]
    assert "not on this board: UL (products on this board: tl)" in detail and "[build] products" in detail
    assert board.model()["product"] == "tl" and board.model()["computed"] is None


def test_only_variables_of_the_shown_product_are_computed(work) -> None:
    board = work.open()
    refused = board.post("/api/model/compute", json={"compute_vars": ["only_ul"]})
    assert refused.status_code == 400
    assert "not in the graph of the current product" in refused.json()["detail"]["title"]
