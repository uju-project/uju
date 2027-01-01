"""모델을 빌드할 수 있는지 확인하는 검사입니다. `uju build`, `uju publish`, `uju check` 가 함께 씁니다.

상품을 선언한 모델은 상품마다 따로 분석합니다. 모든 상품의 정의를 합친 그래프에는 어느 상품에도 없는 경로가 있어, 그
그래프로는 빌드와 다른 결과가 나올 수 있습니다. 빌드는 만들 상품만, 발행과 점검은 모델이 선언한 상품을 모두 봅니다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.staticgates import require_static_gates
from uju.spec import model_spec
from uju.timeaxis import validate_axis_point


# =============================================================================
# 상품마다의 분석기
# =============================================================================
def analyzers(model_cls: type, products: Sequence[object]) -> list[ModelAnalyzer]:
    """상품마다 모델을 분석합니다. 상품이 없는 모델이면 `products` 는 ``[None]`` 입니다.

    정적 검사를 먼저 하고, 모델이 규칙을 어겼으면 `ValueError` 로 중단합니다. 앞 상품과 소스가 같은 정의는 그 분석
    결과를 다시 씁니다(`uju.analysis.reuse`).
    """
    require_static_gates(model_cls)
    built: list[ModelAnalyzer] = []
    for product in products:
        previous = built[-1] if built else None
        built.append(ModelAnalyzer(model_cls, product=product, reuse=previous, reusable=len(products) > 1))
    return built


def graph_analyzers(
    model_cls: type, products: Sequence[object], reuse: Sequence[ModelAnalyzer] = ()
) -> list[ModelAnalyzer]:
    """모델 검사를 하지 않고 의존 그래프만 분석합니다. 파이썬 경로로 계산하는 보드의 색인이 씁니다.

    `reuse` 는 같은 모델의 앞선 분석기입니다. 같은 상품의 분석기에서, 없으면 바로 앞 상품의 분석기에서 소스가 같은
    정의의 결과를 다시 씁니다. 모델을 다시 임포트하면 상품 열거형의 객체가 달라지므로 상품은 값으로 비교합니다.
    """

    def value_of(product: object) -> object:
        return getattr(product, "value", product)

    previous = {value_of(analyzer.product): analyzer for analyzer in reuse}
    built: list[ModelAnalyzer] = []
    for product in products:
        source = previous.get(value_of(product)) or (built[-1] if built else next(iter(previous.values()), None))
        built.append(ModelAnalyzer(model_cls, product=product, gates=False, reuse=source))
    return built


def declared_views(analyzer: ModelAnalyzer) -> list[ModelAnalyzer]:
    """모델이 선언한 상품마다의 분석기입니다. 상품이 없으면 받은 분석기 하나입니다."""
    return [analyzer.for_product(product) for product in analyzer.products] or [analyzer]


# =============================================================================
# 계산 구간
# =============================================================================
@dataclass(frozen=True)
class SpanProblem:
    """계산 구간(`ModelSpec.calc_origin`, `calc_end`)의 문제 하나입니다."""

    #: ``calc_origin`` 또는 ``calc_end`` 입니다.
    spec_field: str
    message: str
    #: `--json` 문서의 항목에 더할 값입니다.
    fields: dict[str, object] = field(default_factory=dict)


def span_problems(model_cls: type, views: Sequence[ModelAnalyzer]) -> list[SpanProblem]:
    """계산 구간의 문제를 모두 찾습니다.

    구간에 적은 이름은 모든 상품에 프로퍼티로 있어야 합니다. 끝을 숫자로 적었으면 시간 축의 길이(`calc_end_max`)를
    넘지 않아야 합니다. 이름으로 적은 끝은 계약마다 값이 달라 실행할 때 확인합니다.
    """
    spec = model_spec(model_cls)
    end, cap = spec.end_point, spec.calc_end_max
    problems: list[SpanProblem] = []
    for point, spec_field in ((spec.origin_point, "calc_origin"), (end, "calc_end")):
        if point is None:
            continue
        for view in views:
            product = "" if view.product is None else f" (product {view.product})"
            try:
                validate_axis_point(point, view.attributes, context=f"Model.uju_spec.{spec_field}{product}")
            except ValueError as error:
                problems.append(SpanProblem(spec_field, str(error)))
    if cap and end is not None and end.is_constant and end.offset > cap:
        problems.append(
            SpanProblem(
                "calc_end",
                f"ModelSpec.calc_end = {end} exceeds calc_end_max = {cap}. The kernel loop is cut at "
                f"min(calc_end, array length), and the cells after it are uncomputed zeros. "
                f"Raise calc_end_max to {end.offset} or more.",
                {"calc_end": end.offset, "calc_end_max": cap},
            )
        )
    return problems


def validate_span(model_cls: type, views: Sequence[ModelAnalyzer]) -> None:
    """계산 구간에 문제가 있으면 첫 문제로 중단합니다."""
    if problems := span_problems(model_cls, views):
        raise ValueError(problems[0].message)
