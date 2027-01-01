"""`uju check` 가 모델을 분석한 뒤에 하는 점검들입니다.

기록 변수와, 기록 변수를 계산하는 데 필요한 정의들(폐포)을 봅니다.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from uju import config, timeaxis
from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.info import PolicyFields, TableReads
from uju.build import contract
from uju.plural import counted
from uju.run.job import job_policy_files
from uju.spec import ModelSpec, model_spec, resolve_product

from .. import gate
from .. import output as cli_output
from .inputs import RunInputs
from .lines import emit


@dataclass(frozen=True)
class Closure:
    """점검들이 함께 쓰는 모델과 실행 입력입니다."""

    analyzer: ModelAnalyzer
    inputs: RunInputs
    spec: ModelSpec
    #: 기록 변수의 이름들.
    recorded: tuple[str, ...]
    #: 계산 구간(`calc_origin`, `calc_end`)이 읽는 이름들. 기록 변수와 함께 폐포의 시작점입니다.
    axis_names: tuple[str, ...]
    #: 빌드할 상품마다의 분석기. `[build] products` 가 틀려 만들지 못했으면 비어 있습니다.
    views: tuple[ModelAnalyzer, ...]
    #: ``views`` 를 만들지 못한 이유.
    views_problem: str | None

    @classmethod
    def build(
        cls, analyzer: ModelAnalyzer, *, inputs: RunInputs | None = None, recorded: Iterable[str] | None = None
    ) -> Closure:
        """``recorded`` 를 주지 않으면 설정의 기록 변수를 봅니다."""
        inputs = inputs or RunInputs.read()
        spec = model_spec(analyzer.model_cls)
        views: tuple[ModelAnalyzer, ...] = ()
        problem = None
        try:
            views = tuple(_product_views(analyzer))
        except (TypeError, ValueError) as error:
            problem = str(error).splitlines()[0]
        return cls(
            analyzer=analyzer,
            inputs=inputs,
            spec=spec,
            recorded=inputs.names if recorded is None else tuple(recorded),
            axis_names=tuple(timeaxis.names_read(spec.origin_point, spec.end_point)),
            views=views,
            views_problem=problem,
        )

    def recorded_in(self, view: ModelAnalyzer) -> list[str]:
        """이 상품에 정의가 있는 기록 변수들입니다."""
        return [name for name in self.recorded if name in view.attributes]

    def roots(self, view: ModelAnalyzer) -> list[str]:
        """이 상품에서 폐포의 시작점입니다."""
        return [name for name in (*self.recorded, *self.axis_names) if name in view.attributes]


def _product_views(analyzer: ModelAnalyzer) -> list[ModelAnalyzer]:
    """빌드할 상품마다의 분석기입니다. 상품을 선언하지 않은 모델은 분석기 하나를 그대로 씁니다."""
    names = config.get_settings().build_products
    gate.require_products(analyzer.model_cls, names)
    if not analyzer.products:
        return [analyzer]
    return [analyzer.for_product(resolve_product(analyzer.model_cls, name)) for name in names]


def _product_name(view: ModelAnalyzer) -> str:
    return "" if view.product is None else str(view.product)


def report_build_products(closure: Closure) -> bool:
    """빌드할 상품(`[build] products`)을 모델의 상품 선언과 비교합니다."""
    if closure.views_problem is not None:
        emit("error", closure.views_problem)
        return False
    products = [_product_name(view) for view in closure.views if view.product is not None]
    if products:
        emit("ok", f"Products to build: {', '.join(products)} ([build] products)", products=products)
    return True


def report_run_axes(closure: Closure) -> bool:
    """`[run.axes]` 를 모델이 선언한 실행 축과 비교합니다."""
    return _report_run_table(lambda: gate.report_axes(config.run_axes(), closure.analyzer.axis_defaults))


def report_run_params(closure: Closure) -> bool:
    """`[run.params]` 를 모델이 선언한 실행 매개변수와 비교합니다."""
    return _report_run_table(lambda: gate.report_params(config.run_params(), closure.analyzer.param_defaults))


def _report_run_table(report: Callable[[], bool]) -> bool:
    """설정이나 모델의 선언을 읽지 못하면 그 오류를 보고합니다."""
    try:
        return report()
    except ValueError as error:
        cli_output.error(str(error))
        return False


def report_axis_contract(closure: Closure) -> None:
    """모델이 선언한 계산 구간을 보여 주고, 구간이 읽는 이름이 상품마다 모델에 있는지 봅니다."""
    spec = closure.spec
    if spec.origin_point is None and spec.end_point is None:
        return
    span = timeaxis.describe_span(spec.origin_point, spec.end_point)
    cli_output.narrate(f"  Computation range: {span}")
    cli_output.narrate(f"  Time axis length: {spec.calc_end_max or 'projection_months'} (uju_spec.calc_end_max)")
    cli_output.record_fact("calc_span", span)
    cli_output.record_fact("calc_origin", spec.calc_origin)
    cli_output.record_fact("calc_end", spec.calc_end)
    cli_output.record_fact("calc_end_max", spec.calc_end_max)
    for problem in contract.span_problems(closure.analyzer.model_cls, contract.declared_views(closure.analyzer)):
        emit("error", problem.message, spec_field=problem.spec_field, **problem.fields)


def report_output_times(closure: Closure) -> bool:
    """저장 시점이 `[run] projection_months` 와 시간 축의 길이 안인지 봅니다."""
    inputs = closure.inputs
    return gate.report_output_times(inputs.outputs, inputs.job.get("projection_months"), closure.spec.calc_end_max)


def report_product_files(closure: Closure) -> bool:
    """계약 파일 이름으로 정한 상품이 빌드할 상품에 있는지 봅니다."""
    if not closure.views:
        return True
    product_files = {stem: str(product) for stem, product in closure.spec.product_files.items()}
    products = [_product_name(view) for view in closure.views]
    return gate.report_product_files(job_policy_files(closure.inputs.job), product_files, products, report_unused=True)


def report_policy_fields(closure: Closure) -> None:
    """기록 변수를 계산할 때 읽는 계약 필드가 계약 파일에 있는지 검사합니다."""
    reads = {_product_name(view): view.policy_field_reads(closure.roots(view)) for view in closure.views}
    fields = PolicyFields.of(reads, closure.spec.optional_policy_fields)
    names = sorted({name for product in fields.reads.values() for name in product})
    if not names and not fields.unknown:
        return
    files = job_policy_files(closure.inputs.job)
    if files:
        gate.report_policy_fields(files, fields)
    else:
        cli_output.info(
            f"There is no policy file to compare {counted(len(names), 'policy field')} with. The parquet files of "
            "[run] policy_dir are checked again before `uju run` starts.",
            fields=names,
        )


def report_table_reads(closure: Closure) -> bool:
    """기록 변수를 계산할 때 리터럴 이름으로 읽는 표가 표 폴더에 있고 키 수와 컬럼이 맞는지 봅니다."""
    reads = TableReads.merge([view.table_reads(closure.roots(view)) for view in closure.views])
    dirs = closure.inputs.job.get("table_dirs", [])
    if reads.tables and not dirs:
        cli_output.info(
            f"There is no [run] table_dirs to compare {counted(len(reads.tables), 'table')} read by literal name with. "
            "They are checked again before `uju run` starts.",
            tables=sorted(reads.tables),
        )
        return True
    return gate.report_table_reads(dirs, reads, closure.inputs.job.get("num_scenarios"))
