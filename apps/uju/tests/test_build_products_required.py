"""상품을 선언한 모델은 `[build] products` 를 정해야 빌드할 수 있습니다.

정하지 않으면 `uju build`, 하위 빌드, `uju check` 가 모두 분석하기 전에 `Choose [build] products (candidates: …)` 로
중단합니다.
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import pytest

from uju import Uju
from uju import config as uju_config
from uju.analysis.analyzer import ModelAnalyzer
from uju.build import builder
from uju.build import target as buildtarget
from uju.build import vars as build_vars
from uju.build.vars import OutputSpec
from uju.cli import _bake, build_cmd, gate, index_cmd
from uju.cli import output as cli_output
from uju.cli.check import closure
from uju.cli.check.model import check_model

PACKAGE = "productsrequired"
MODEL = '''"""상품마다 정의가 다른 모델입니다."""
from enum import StrEnum

from uju import ModelSpec, Uju, case


class Product(StrEnum):
    A = "A"
    B = "B"


class Model(Uju):
    uju_spec = ModelSpec(calc_end_max=300, products=Product)

    @case(Product.A)
    def rate(self, t: int) -> float:
        return 1.0

    @case(Product.B)
    def rate(self, t: int) -> float:
        return 2.0

    def reserve(self, t: int) -> float:
        return self.rate(t) * float(t)
'''
HINT = "Choose [build] products (candidates: A, B)"


class PlainModel(Uju):
    """상품을 선언하지 않은 모델입니다."""

    def out(self, t: int) -> float:
        return float(t)


@pytest.fixture()
def work(tmp_path):
    """작업 폴더를 만드는 함수입니다. `products` 를 주면 `[build] products` 에 적습니다."""

    def configure(products: list[str] | None = None) -> Path:
        text = '[[run.vars]]\nname = "reserve"\ntime = 0\n'
        if products is not None:
            text = f"[build]\nproducts = {json.dumps(products)}\n\n" + text
        (tmp_path / "uju.toml").write_text(text, encoding="utf-8")
        uju_config.set_app_root(tmp_path)
        uju_config.reload()
        return tmp_path

    return configure


@pytest.fixture()
def no_builder(monkeypatch):
    """빌드하지 않고 부른 것만 기록합니다."""
    calls: list[dict] = []
    monkeypatch.setattr(builder, "run", lambda module, model_cls, build_dir, **kwargs: calls.append(kwargs))
    return calls


def test_the_hint_names_the_candidates_only_when_a_product_model_chose_none(load_package) -> None:
    _module, model_cls = load_package(PACKAGE, MODEL)

    problem = gate.unselected_products(model_cls, [])
    assert problem is not None and problem.splitlines()[0].startswith(HINT)
    assert 'products = ["A"]' in problem
    assert gate.unselected_products(model_cls, [" "]) == problem
    assert gate.unselected_products(model_cls, ["a"]) is None
    assert gate.unselected_products(PlainModel, []) is None


def test_build_stops_before_the_analysis_without_products(load_package, work, no_builder, tmp_path) -> None:
    """`uju build` 는 분석하기 전에 중단합니다."""
    module, model_cls = load_package(PACKAGE, MODEL)
    work()
    args = argparse.Namespace(path=str(tmp_path / "build"), products=None, vars=None)

    with pytest.raises(ValueError, match=re.escape(HINT)):
        build_cmd.build(module, model_cls, args)
    assert no_builder == []

    # `--products` 나 `[build] products` 로 정하면 빌드합니다.
    assert build_cmd.build(module, model_cls, argparse.Namespace(**{**vars(args), "products": "a"})) == 0
    work(["b"])
    assert build_cmd.build(module, model_cls, args) == 0
    assert [call["products"] for call in no_builder] == [("a",), ("b",)]


def test_the_bake_of_a_cache_miss_stops_before_the_analysis(load_package, work, no_builder) -> None:
    """`uju run` 이 시작한 하위 빌드도 같은 문구로 중단합니다."""
    module, _model_cls = load_package(PACKAGE, MODEL)
    model_root = Path(module.__file__).parent.parent
    work()
    key = buildtarget.build_key(model_root, ["reserve"])
    document = buildtarget.bake_document(model_root, model_root / "staging", key)

    with pytest.raises(ValueError, match=re.escape(HINT)):
        _bake.bake(document)
    assert no_builder == []


def _with_vars(monkeypatch) -> None:
    """설정 파일 대신 `[[run.vars]]` 와 `[run] projection_months` 를 정합니다."""
    from uju.run import job as runjob

    monkeypatch.setattr(runjob, "root_job", lambda: {"projection_months": 12})
    monkeypatch.setattr(build_vars, "configured_vars", lambda override=None: [OutputSpec("reserve", 0)])


@pytest.mark.parametrize(("products", "status"), [(None, "error"), (["a"], "ok")])
def test_check_fails_the_gate_when_no_product_is_chosen(load_package, work, monkeypatch, capsys, products, status):
    """상품을 정하지 않으면 `uju check` 의 `build_products` 가 `[error]` 이고 종료 코드 1 입니다."""
    module, model_cls = load_package(PACKAGE, MODEL)
    work(products)
    _with_vars(monkeypatch)

    with cli_output.json_output(True) as report:
        code = check_model(module, model_cls)
    capsys.readouterr()

    items = [item for item in report.items if item["name"] == "build_products"]
    assert [item["status"] for item in items] == [status]
    if status == "error":
        assert code == 1 and items[0]["message"].startswith(HINT)
        # 다른 점검에는 같은 문구가 없습니다.
        assert [item for item in report.items if HINT in item["message"]] == items
    else:
        assert code == 0 and items[0]["products"] == ["A"]


def test_the_closure_does_not_view_every_product_when_none_is_chosen(load_package, monkeypatch) -> None:
    """상품을 정하지 않으면 모델의 모든 상품을 빌드한다고 보지 않습니다."""
    from uju.run import job as runjob

    _module, model_cls = load_package(PACKAGE, MODEL)
    monkeypatch.setattr(uju_config, "get_settings", lambda: type("S", (), {"build_products": ()})())
    monkeypatch.setattr(runjob, "root_job", dict)

    prepared = closure.Closure.build(ModelAnalyzer(model_cls), recorded=["reserve"])

    assert prepared.views == ()
    assert prepared.views_problem.startswith(HINT)


# =============================================================================
# 상품을 선언하지 않은 모델
# =============================================================================
PLAIN_PACKAGE = "productsundeclared"
PLAIN_MODEL = '''"""상품을 선언하지 않은 모델입니다."""
from uju import Uju


class Model(Uju):
    def reserve(self, t: int) -> float:
        return float(t)
'''
DROP_HINT = "Remove [build] products"


def test_the_hint_asks_to_drop_products_only_when_a_plain_model_got_some() -> None:
    problem = gate.undeclared_products(PlainModel, ["endowment"])
    assert problem is not None and problem.startswith(DROP_HINT)
    assert "endowment" in problem.splitlines()[0]
    assert gate.undeclared_products(PlainModel, []) is None
    assert gate.undeclared_products(PlainModel, [" "]) is None


def test_build_stops_with_the_drop_hint_for_a_plain_model(load_package, work, no_builder, tmp_path) -> None:
    """상품을 선언하지 않은 모델이면, 상품을 선언하라는 안내 대신 설정에서 상품을 지우라고 안내합니다."""
    module, model_cls = load_package(PLAIN_PACKAGE, PLAIN_MODEL)
    work(["endowment"])
    args = argparse.Namespace(path=str(tmp_path / "build"), products=None, vars=None)

    with pytest.raises(ValueError, match=re.escape(DROP_HINT)):
        build_cmd.build(module, model_cls, args)
    assert no_builder == []


def test_index_stops_with_the_drop_hint_for_a_plain_model(load_package, work, monkeypatch, tmp_path) -> None:
    """`uju index` 도 상품 없는 모델에 적은 상품을 같은 문구로 거절합니다. 상품을 고르지 않은 색인은 그대로 둡니다."""
    _module, model_cls = load_package(PLAIN_PACKAGE, PLAIN_MODEL)
    calls: list[dict] = []
    monkeypatch.setattr(builder, "index", lambda model_cls, build_dir, **kwargs: calls.append(kwargs))
    work(["endowment"])
    args = argparse.Namespace(path=str(tmp_path / "build"), products=None)

    with pytest.raises(ValueError, match=re.escape(DROP_HINT)):
        index_cmd.index(model_cls, args)
    assert calls == []


def test_the_bake_of_a_plain_model_with_products_stops_with_the_drop_hint(load_package, work, no_builder) -> None:
    module, _model_cls = load_package(PLAIN_PACKAGE, PLAIN_MODEL)
    model_root = Path(module.__file__).parent.parent
    work(["endowment"])
    key = buildtarget.build_key(model_root, ["reserve"])
    document = buildtarget.bake_document(model_root, model_root / "staging", key)

    with pytest.raises(ValueError, match=re.escape(DROP_HINT)):
        _bake.bake(document)
    assert no_builder == []


@pytest.mark.parametrize(("products", "code"), [(["endowment"], 1), (None, 0)])
def test_check_fails_the_gate_for_products_on_a_plain_model(load_package, work, monkeypatch, capsys, products, code):
    """상품을 선언하지 않은 모델에 `[build] products` 를 적으면 `uju check` 도 종료 코드 1 입니다."""
    module, model_cls = load_package(PLAIN_PACKAGE, PLAIN_MODEL)
    work(products)
    _with_vars(monkeypatch)

    with cli_output.json_output(True) as report:
        assert check_model(module, model_cls) == code
    capsys.readouterr()

    items = [item for item in report.items if item["name"] == "build_products"]
    if products:
        assert [item["status"] for item in items] == ["error"]
        assert items[0]["message"].startswith(DROP_HINT)
    else:
        assert items == []
