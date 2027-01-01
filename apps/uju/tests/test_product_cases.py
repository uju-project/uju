"""상품마다 다른 정의를 쓰는 `@case` 를 확인합니다."""

from enum import StrEnum
from typing import Annotated

import pytest

from uju import Array, ModelSpec, Shape, Uju, case, return_value
from uju.analysis.analyzer import ModelAnalyzer
from uju.spec import resolve_product


class Product(StrEnum):
    TL = "TL"
    UL = "UL"


class ProductModel(Uju):
    uju_spec = ModelSpec(products=Product)

    def base(self, t: int) -> float:
        return 1.0

    def only_tl(self, t: int) -> float:
        return 5.0

    @case(Product.TL)
    def rate(self, t: int) -> float:
        return self.base(t) + self.only_tl(t)

    @case(Product.UL)
    def rate(self, t: int) -> float:
        return self.base(t) * 100

    @case.default
    def common(self, t: int) -> float:
        return 7.0

    @case(Product.UL)
    @property
    def fee(self) -> float:
        return 2.0

    @case.default
    @property
    def fee(self) -> float:
        return 1.0

    def out(self, t: int) -> float:
        return self.rate(t)


def test_same_name_may_be_defined_once_per_product() -> None:
    """`@case` 가 붙으면 같은 public 이름을 여러 번 정의할 수 있습니다."""
    assert set(ProductModel._cases) == {"rate", "common", "fee"}
    assert [case_def.products for case_def in ProductModel._cases["rate"].defs] == [(Product.TL,), (Product.UL,)]
    # `@case.default` 는 상품을 적지 않은 정의이므로 `products` 가 비어 있습니다.
    assert [case_def.products for case_def in ProductModel._cases["common"].defs] == [()]
    assert [case_def.products for case_def in ProductModel._cases["fee"].defs] == [(Product.UL,), ()]


def test_select_case_prefers_the_named_product_over_the_default() -> None:
    """`uju.cases.select_case` 는 상품을 적은 정의, 기본 정의의 순서로 고르고, 둘 다 없으면 `None` 을 반환합니다."""
    from uju.cases import CaseDef, CaseGroup, select_case

    defs = [(None, "공통"), (["UL"], "UL 전용"), ((), "나중 공통")]
    assert select_case(defs, "UL") == "UL 전용"
    assert select_case(defs, "TL") == "나중 공통"
    assert select_case([(["UL"], "UL 전용")], "TL") is None

    def only_ul(self, t: int) -> float:
        return 1.0

    group = CaseGroup("only_ul")
    group.defs.append(CaseDef(("UL",), only_ul))
    assert group.select("UL") is only_ul
    with pytest.raises(KeyError, match="has no definition for product 'TL'"):
        group.select("TL")


def test_case_without_products_points_to_the_default_form() -> None:
    """`case()` 는 어느 상품의 정의인지 알 수 없으므로 거절하고 `@case.default` 를 안내합니다."""
    with pytest.raises(TypeError, match=r"@case\.default"):
        case()


def test_the_default_definition_yields_to_a_product_definition() -> None:
    """상품을 적은 정의가 있는 상품은 그 정의를, 나머지 상품은 `@case.default` 를 씁니다. 분석기와 실행이 같습니다."""
    tl = ModelAnalyzer(ProductModel, product=Product.TL)
    ul = ModelAnalyzer(ProductModel, product=Product.UL)

    assert tl.attributes["fee"].products is None
    assert ul.attributes["fee"].products == (Product.UL,)
    assert ProductModel(valuation_year=2026, valuation_month=2, projection_months=12).fee == 1.0


def test_dependency_graph_differs_by_product() -> None:
    """상품마다 쓰는 정의가 다르므로 의존 그래프도 다릅니다."""
    tl = ModelAnalyzer(ProductModel, product=Product.TL)
    ul = ModelAnalyzer(ProductModel, product=Product.UL)

    assert set(tl.attributes["rate"].dependencies) == {"base", "only_tl"}
    assert set(ul.attributes["rate"].dependencies) == {"base"}

    # TL 만 읽는 변수는 UL 의 폐포에 없습니다.
    assert "only_tl" in tl.upstream("out", include_weak=True)
    assert "only_tl" not in ul.upstream("out", include_weak=True)


def test_analysis_without_a_product_is_the_union_view() -> None:
    """상품을 고르지 않으면 모든 상품의 정의를 합쳐 분석합니다."""
    union = ModelAnalyzer(ProductModel)

    assert union.is_union
    assert union.products == tuple(Product)
    # 모든 정의의 의존을 합칩니다.
    assert set(union.attributes["rate"].dependencies) == {"base", "only_tl"}
    # 정의가 있는 상품은 `products` 에 남습니다. `@case.default` 가 있으면 모든 상품이므로 `None` 입니다.
    assert union.attributes["rate"].products == (Product.TL, Product.UL)
    assert union.attributes["common"].products is None
    assert union.attributes["out"].products is None


def test_for_product_is_the_same_analysis_and_is_cached() -> None:
    """`for_product` 는 상품을 정해 분석한 결과와 같고, 두 번째부터는 저장한 결과를 반환합니다."""
    union = ModelAnalyzer(ProductModel)
    tl = union.for_product(Product.TL)

    assert tl is union.for_product(Product.TL)
    assert tl.for_product(Product.TL) is tl
    assert tl.for_product(None) is union  # 상품을 정한 분석기에서도 다른 분석을 얻습니다
    assert tl.for_product(Product.UL) is union.for_product(Product.UL)

    direct = ModelAnalyzer(ProductModel, product=Product.TL)
    assert set(tl.attributes) == set(direct.attributes)
    assert tl.attributes["rate"].dependencies == direct.attributes["rate"].dependencies


def test_a_cycle_that_exists_in_no_product_is_not_reported() -> None:
    """모든 정의를 합쳤을 때만 있는 순환은 오류가 아닙니다. 상품마다 따로 봅니다."""

    class Crossed(Uju):
        uju_spec = ModelSpec(products=Product)

        @case(Product.TL)
        def a(self, t: int) -> float:
            return self.b(t)

        @case(Product.UL)
        def a(self, t: int) -> float:
            return 1.0

        @case(Product.TL)
        def b(self, t: int) -> float:
            return 2.0

        @case(Product.UL)
        def b(self, t: int) -> float:
            return self.a(t)

    union = ModelAnalyzer(Crossed)
    # 모든 정의를 합치면 a 와 b 가 서로를 읽습니다.
    assert "b" in union.attributes["a"].dependencies
    assert "a" in union.attributes["b"].dependencies
    # 상품마다 보면 순환이 없습니다.
    assert union.for_product(Product.TL).attributes["b"].dependencies == []
    assert union.for_product(Product.UL).attributes["a"].dependencies == []


def test_a_cycle_inside_one_product_is_still_an_error() -> None:
    """한 상품의 정의끼리 순환하면 그 상품을 분석할 때 오류입니다."""

    class Circular(Uju):
        uju_spec = ModelSpec(products=Product)

        @case(Product.TL)
        def a(self, t: int) -> float:
            return self.b(t)

        @case(Product.UL)
        def a(self, t: int) -> float:
            return 1.0

        def b(self, t: int) -> float:
            return self.a(t)

    ModelAnalyzer(Circular, product=Product.UL)  # UL 에는 순환이 없습니다
    with pytest.raises(ValueError, match="[Cc]ircular"):
        ModelAnalyzer(Circular, product=Product.TL)


def test_a_name_without_this_products_definition_drops_out() -> None:
    """이 상품에 정의가 없는 이름은 그래프에 없습니다. 오류가 아닙니다."""

    class Partial(Uju):
        uju_spec = ModelSpec(products=Product)

        @case(Product.TL)
        def only_in_tl(self, t: int) -> float:
            return 1.0

    assert "only_in_tl" in ModelAnalyzer(Partial, product=Product.TL).attributes
    ul = ModelAnalyzer(Partial, product=Product.UL)
    assert "only_in_tl" not in ul.attributes
    # 이 상품에 정의가 없는 이름을 기록합니다.
    assert ul.absent_names == {"only_in_tl"}
    assert ModelAnalyzer(Partial, product=Product.TL).absent_names == set()


def test_reading_a_name_this_product_lacks_is_reported() -> None:
    """이 상품에 정의가 없는 이름을 읽으면 오류입니다. 읽은 정의의 이름을 적습니다."""

    class Reads(Uju):
        uju_spec = ModelSpec(products=Product)

        @case(Product.TL)
        def only_in_tl(self, t: int) -> float:
            return 1.0

        def uses_it(self, t: int) -> float:
            return self.only_in_tl(t)

    with pytest.raises(ValueError, match="uses_it"):
        ModelAnalyzer(Reads, product=Product.UL)


def test_each_definition_keeps_its_own_return_shape() -> None:
    """상품마다 `Shape` 이 다르면 실행한 정의의 `Shape` 을 씁니다."""

    class Shaped(Uju):
        uju_spec = ModelSpec(products=Product)

        @case(Product.TL)
        def vec(self, t: int) -> Annotated[Array[float], Shape(4)]:
            out = return_value()
            out[0] = 1.0
            return out

        @case(Product.UL)
        def vec(self, t: int) -> Annotated[Array[float], Shape(9)]:
            out = return_value()
            out[0] = 2.0
            return out

    assert _with_product(Shaped, Product.TL).vec(0).shape == (4,)
    assert _with_product(Shaped, Product.UL).vec(0).shape == (9,)


def _with_product(model_cls: type, product: Product):
    """계약 파일 없이 `Uju.product` 를 정한 인스턴스입니다."""
    model = model_cls(valuation_year=2026, valuation_month=2, projection_months=12)
    model.product = product
    return model


def test_model_picks_the_definition_at_runtime_too() -> None:
    """빌드 없이 파이썬으로 실행할 때는 `Uju.product` 로 정의를 고릅니다."""
    assert _with_product(ProductModel, Product.TL).rate(3) == 6.0
    assert _with_product(ProductModel, Product.UL).rate(3) == 100.0


def test_changing_the_product_clears_the_cached_values() -> None:
    """상품을 바꾸면 앞 상품으로 계산한 값을 지웁니다."""
    model = _with_product(ProductModel, Product.TL)
    assert model.rate(3) == 6.0
    model.product = "ul"  # 문자열로도 정합니다(`resolve_product`)
    assert model.product is Product.UL
    assert model.rate(3) == 100.0


def test_an_undecided_product_says_how_to_decide_it() -> None:
    """상품마다 정의가 다른데 상품을 정하지 않았으면, 정하는 방법을 적고 중단합니다."""
    model = ProductModel(valuation_year=2026, valuation_month=2, projection_months=12)
    assert model.product is None
    with pytest.raises(KeyError, match="product_files"):
        model.rate(3)


class FileModel(ProductModel):
    """계약 파일의 이름이 상품을 정하는 모델입니다."""

    uju_spec = ModelSpec(products=Product, product_files={"Tl_File": Product.TL, "UL_FILE": Product.UL})


def _policy_file(folder, stem: str):
    import pandas as pd

    path = folder / f"{stem}.parquet"
    pd.DataFrame({"SEED": [1.0]}).to_parquet(path, index=False)
    return path


def test_the_policy_file_decides_the_product(tmp_path) -> None:
    """계약 파일을 바꾸면 `uju_spec.product_files` 에서 새 파일의 상품을 찾습니다. 대소문자는 구별하지 않습니다."""
    model = FileModel(
        valuation_year=2026,
        valuation_month=2,
        projection_months=12,
        policy_filepath=_policy_file(tmp_path, "tl_file"),
    )
    assert model.product is Product.TL
    assert model.rate(3) == 6.0
    model._set_policy_filepath(_policy_file(tmp_path, "ul_file"))
    assert model.product is Product.UL
    assert model.rate(3) == 100.0


def test_a_policy_file_outside_the_map_stops(tmp_path) -> None:
    """`product_files` 에 없는 파일 이름이면 중단합니다."""
    with pytest.raises(ValueError, match="product_files"):
        FileModel(policy_filepath=_policy_file(tmp_path, "OTHER"))


def test_a_typed_product_name_resolves_to_the_declared_value() -> None:
    """CLI 가 받은 문자열을 모델이 선언한 상품으로 바꿉니다."""
    assert resolve_product(ProductModel, "TL") is Product.TL
    assert resolve_product(ProductModel, "ul") is Product.UL  # 대소문자는 구별하지 않습니다

    with pytest.raises(ValueError, match="Available products"):
        resolve_product(ProductModel, "NOPE")

    class NoProducts(Uju):
        def a(self, t: int) -> float:
            return 1.0

    with pytest.raises(ValueError, match="products"):
        resolve_product(NoProducts, "TL")


def test_redefinition_without_case_is_still_an_error() -> None:
    class Duplicated(Uju):
        def a(self, t: int) -> float:
            return 1.0

        def a(self, t: int) -> float:
            return 2.0

    with pytest.raises(ValueError, match="Duplicate definitions"):
        ModelAnalyzer(Duplicated)
