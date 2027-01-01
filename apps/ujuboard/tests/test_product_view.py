"""색인에서 화면의 그래프, 변수 목록, 의존 관계, 소스를 만듭니다."""

from __future__ import annotations

import pytest
from boards import PRODUCT_MODEL, WorkFolder

from ujuboard.artifacts import paths
from ujuboard.artifacts.index import index_names, read_index
from ujuboard.errors import BoardError
from ujuboard.graph.view import ProductView
from ujuboard.runtime import snapshot

MODEL = """\
from uju import Uju

from .records import Flow


class Model(Uju):
    @property
    def rate(self) -> float:
        \"\"\"연 이율.\"\"\"
        return 0.04

    def balance(self, t: int) -> float:
        if t == 0:
            return 100.0
        return self.balance(t - 1) * (1 + self.rate)

    @property
    def flow(self) -> Flow:
        flow = Flow()
        flow.amount = self.balance(1)
        return flow
"""

RECORDS = """\
from typing import Annotated

from uju import Array, Record, Shape


class Flow(Record):
    amount: float
    parts: Annotated[Array[float], Shape(3)]
"""


@pytest.fixture
def view(work: WorkFolder) -> ProductView:
    work.write_model(MODEL)
    (work.model_file.parent / "records.py").write_text(RECORDS, encoding="utf-8")
    return ProductView(read_index(snapshot.prepare(work.model_dir).folder))


@pytest.fixture
def products(work: WorkFolder):
    """상품 `tl` 과 `ul` 의 색인이 있는 모델 사본입니다."""
    work.write_model(PRODUCT_MODEL)
    work.write_config('[build]\nproducts = ["TL", "UL"]\n')
    return snapshot.prepare(work.model_dir).folder


def test_the_graph_has_a_place_for_every_variable(view) -> None:
    assert {node["id"]: node["degree"] for node in view.graph["nodes"]} == {"balance": 4, "flow": 1, "rate": 1}
    assert all(isinstance(node[axis], float) for node in view.graph["nodes"] for axis in "xy")


def test_edges_go_from_the_user_to_the_used(view) -> None:
    edges = {(edge["source"], edge["target"], edge["kind"]) for edge in view.graph["edges"]}
    assert edges == {("balance", "rate", "strong"), ("balance", "balance", "weak"), ("flow", "balance", "weak")}


def test_dependencies_are_split_by_direction_and_kind(view) -> None:
    assert view.dependencies("balance") == {
        "uses": {"strong": ["rate"], "weak": ["balance"]},
        "used_by": {"strong": [], "weak": ["balance", "flow"]},
    }


def test_the_variable_list_describes_each_value(view) -> None:
    by_name = {variable["name"]: variable for variable in view.variables}

    assert list(by_name) == ["balance", "flow", "rate"]
    assert by_name["balance"]["time_dependent"] and not by_name["rate"]["time_dependent"]
    assert by_name["rate"]["dtype"] == "float" and by_name["rate"]["description"] == "연 이율."
    assert by_name["flow"]["data_kind"] == "record"
    assert (by_name["flow"]["scalar_fields"], by_name["flow"]["array_fields"]) == (1, 1)


def test_a_definition_has_its_source_and_place(view) -> None:
    rate = view.definition("rate")

    assert rate["source"].startswith("@property\ndef rate(self) -> float:")
    assert rate["module"].endswith("boardmodel") and rate["class_name"] == "Model"
    assert MODEL.splitlines()[rate["start_line"] - 1].strip() == "@property"


def test_an_unknown_variable_is_not_in_the_view(view) -> None:
    assert "rate" in view and "missing" not in view
    with pytest.raises(KeyError):
        view.dependencies("missing")


def test_each_product_has_its_own_graph(products) -> None:
    first, second = read_index(products), read_index(products, "ul")

    assert first.products == ["tl", "ul"] and first.product == "tl"
    assert "only_ul" not in first.graph and "only_ul" in second.graph


def test_index_names_cover_every_product(products) -> None:
    assert index_names(products) == {"width", "bonus", "only_ul"}


def test_an_unknown_product_is_refused(products) -> None:
    with pytest.raises(BoardError, match=r"Product NOPE is not on this board \(products on this board: tl, ul\)"):
        read_index(products, "NOPE")


def test_a_broken_index_is_a_board_error(products) -> None:
    paths.manifest(products).write_text("{", encoding="utf-8")
    with pytest.raises(BoardError, match="Cannot read the build index"):
        read_index(products)
