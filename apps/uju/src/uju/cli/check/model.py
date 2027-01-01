"""`uju check` 가 모델을 임포트한 뒤에 하는 점검의 차례입니다.

점검은 여덟 절로 나누어 출력합니다. 1절은 모델과 기록 변수를 보고(:mod:`.shape`, :mod:`.closure`, :mod:`.times`),
3절부터는 표준 파일 `records.py`, `enums.py`, `sizes.py` 를 봅니다(:mod:`.standardfiles`).
"""

from __future__ import annotations

import inspect
from pathlib import Path
from types import ModuleType

from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.modelclasses import own_classes
from uju.plural import counted

from .. import output as cli_output
from . import closure, shape, standardfiles, times
from .closure import Closure
from .inputs import RunInputs
from .lines import emit, section

#: 기록 변수와 그 폐포를 보는 점검들입니다. `--json` 에 적는 점검 이름과 함수를 출력하는 순서로 적습니다.
_CLOSURE_CHECKS = (
    ("build_products", closure.report_build_products),
    ("calc_span", closure.report_axis_contract),
    ("output_times", closure.report_output_times),
    ("run_axes", closure.report_run_axes),
    ("run_params", closure.report_run_params),
    ("horizon_dependency", times.report_horizon),
    ("time_indices", times.report_time_indices),
    ("policy_fields", closure.report_policy_fields),
    ("product_files", closure.report_product_files),
    ("table_reads", closure.report_table_reads),
)


def check_model(module: ModuleType, model_cls: type, inputs: RunInputs | None = None) -> int:
    """모델을 점검하고 종료 코드를 반환합니다. 모델의 소스는 바꾸지 않습니다.

    `[error]` 가 하나라도 있으면 1 입니다. 점검마다 결과를 모으지 않고 출력한 `[error]` 를 세므로, 점검을 추가할 때 종료
    코드에 반영하는 것을 빠뜨리지 않습니다. `inputs` 를 주지 않으면 작업 폴더의 설정을 읽습니다.
    """
    with cli_output.tally() as counts:
        cli_output.narrate("=" * 60)
        cli_output.narrate("uju model checker")
        cli_output.narrate("=" * 60)
        cli_output.narrate("")
        _report_model(module, model_cls, inputs or RunInputs.read())
    return 1 if counts["error"] else 0


def _report_model(module: ModuleType, model_cls: type, inputs: RunInputs) -> None:
    section(1, "Analyzing the model")
    analyzer = shape.analyze(model_cls)
    if analyzer is None:
        return
    cli_output.narrate(f"  Model attributes: {len(analyzer.attributes)} found")
    cli_output.record_fact("attributes", len(analyzer.attributes))
    prepared = Closure.build(analyzer, inputs=inputs)
    for name, report in _CLOSURE_CHECKS:
        with cli_output.check_section(name):
            report(prepared)
    _report_same_step_reads(prepared)
    _report_mixins(analyzer)

    section(2, "Checking duplicate model attributes")
    # 같은 공개 속성을 두 믹스인이 정의한 모델은 분석기를 만들지 못하므로 여기까지 오지 않습니다.
    emit("ok", "no duplicates", check="attribute_duplicates")
    cli_output.narrate("")

    standardfiles.report_sections(analyzer, Path(inspect.getfile(module)).parent)


def _report_same_step_reads(prepared: Closure) -> None:
    """같은 층을 읽는 첨자를 상품마다 봅니다. 순서는 상품의 그래프에서 정해집니다."""
    analyzer = prepared.analyzer
    if not analyzer.is_union:
        with cli_output.check_section("same_step_reads"):
            times.report_same_step_reads(analyzer, prepared.recorded)
        return
    cli_output.narrate(f"  {counted(len(analyzer.products), 'product')}; each is checked separately")
    products: list[dict[str, object]] = []
    for product in analyzer.products:
        view = analyzer.for_product(product)
        attributes, absent = len(view.attributes), len(view.absent_names)
        missing = f", {counted(absent, 'name')} without a definition for this product" if absent else ""
        cli_output.narrate(f"    {product}: {counted(attributes, 'attribute')}{missing}")
        products.append({"name": str(product), "attributes": attributes, "absent_names": absent})
        with cli_output.check_section("same_step_reads"):
            times.report_same_step_reads(view, prepared.recorded, str(product))
    cli_output.record_fact("products", products)


def _report_mixins(analyzer: ModelAnalyzer) -> None:
    count = len(own_classes(analyzer.model_cls))
    cli_output.narrate(f"  Mixin modules: {count} found (excluding Uju)")
    cli_output.record_fact("mixins", count)
    cli_output.narrate("")
