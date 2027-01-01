"""빌드 폴더와 색인을 만듭니다. 빌드 폴더의 구성은 :mod:`uju.build.layout` 에 있습니다.

`[build]` 와 `[[run.vars]]` 의 값은 부르는 쪽이 정해서 넘깁니다. `uju build` 는 명령 옵션과 `uju.toml` 에서, 캐시에 없는
빌드를 만드는 하위 프로세스(:mod:`uju.cli._bake`)는 지문(:class:`uju.build.cache.BuildKey`)에서 얻습니다. 계산 구간과
출력 목록은 모델의 `uju_spec` 에서 읽습니다.
"""

from __future__ import annotations

import contextlib
import inspect
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from types import ModuleType

from uju import __version__ as UJU_VERSION
from uju import config, modelpackage
from uju.analysis.analyzer import ModelAnalyzer
from uju.build.vars import VARS_FROM_EITHER
from uju.definitions import DefinitionKind
from uju.plural import counted
from uju.spec import ModelSpec, model_spec, product_stem, resolve_product
from uju.timeaxis import Direction, describe_span

from . import cache as buildcache
from . import contract, layout
from . import engine as buildengine
from . import index as buildindex
from . import marker as buildmarker
from .files import copy_model_files, write_text_if_changed


# =============================================================================
# 색인과 빌드
# =============================================================================
def index(
    model_cls: type,
    build_dir: str | Path,
    products: Sequence[str] = (),
    *,
    gates: bool = True,
    reuse: Sequence[ModelAnalyzer] = (),
) -> list[ModelAnalyzer]:
    """모델을 분석해 `index/` 만 만들고 분석기를 반환합니다.

    `gates` 가 거짓이면 모델 검사를 하지 않고 의존 그래프만 분석합니다. `reuse` 는 같은 모델의 앞선 분석기이고, 소스가
    같은 정의의 결과를 다시 씁니다(:func:`uju.build.contract.graph_analyzers`). 색인의 내용은 같습니다. 파이썬 경로로
    계산하는 보드가 씁니다.
    """
    selected, stems = _resolve_products(model_cls, products)
    _banner("uju model index")
    _print_products(selected)
    print()
    if gates:
        analyzers = contract.analyzers(model_cls, selected)
    else:
        analyzers = contract.graph_analyzers(model_cls, selected, reuse)
    buildindex.write_index(Path(build_dir), _package_name(model_cls), analyzers, stems)
    return analyzers


def run(
    model_module: ModuleType,
    model_cls: type,
    build_dir: str | Path,
    *,
    outputs: Sequence[str],
    products: Sequence[str] = (),
    usage_hint: bool = True,
    vars_source: str = VARS_FROM_EITHER,
) -> None:
    """빌드 폴더를 만듭니다. `outputs` 는 기록할 변수의 이름이고, 모델이 선언한 출력 목록(`ModelSpec.outputs`)을 더해
    계산합니다.

    `usage_hint` 가 거짓이면 폴더의 경로와 실행 방법을 출력하지 않습니다. `vars_source` 는 `outputs` 를 적은 곳이고 오류
    문구에만 씁니다(:func:`uju.build.vars.vars_source`).
    """
    started = time.perf_counter()
    output_dir = Path(build_dir)
    package_name = _package_name(model_cls)
    spec = model_spec(model_cls)
    selected, stems = _resolve_products(model_cls, products)
    _banner("uju model build")
    _print_span(spec)
    _print_products(selected)

    analyzers = contract.analyzers(model_cls, selected)
    contract.validate_span(model_cls, analyzers)
    _require_time_methods(analyzers, outputs, vars_source)
    output_names = sorted({*spec.outputs, *outputs})
    if not output_names:
        raise ValueError(
            f"There are no recorded variables to build. Choose them with {vars_source}, or write the model's output "
            "list (uju_spec = ModelSpec(outputs=…))."
        )
    _print_computation(analyzers[0], output_names, spec)
    print(f"  Analyzer and contract checks: {time.perf_counter() - started:.1f}s")
    if output_dir.is_dir() and any(output_dir.iterdir()):
        print(f"  The build folder is not empty; existing files are overwritten: {output_dir}")
    print()

    with _stage("[1/3] Writing the index..."):
        output_dir.mkdir(parents=True, exist_ok=True)
        # 도중에 중단하면 표식이 없는 폴더로 남아 `uju run` 이 실행하지 않습니다.
        buildmarker.clear(output_dir)
        buildindex.write_index(output_dir, package_name, analyzers, stems)
    with _stage("[2/3] Copying the model package..."):
        sources = copy_model_files(Path(inspect.getfile(model_module)).parent, output_dir, package_name)
    info = build_info(
        package_name,
        getattr(model_module, modelpackage.VERSION_ATTRIBUTE, ""),
        modelpackage.sources_digest(sources),
        output_names,
        spec,
    )
    with _stage("[3/3] Creating artifacts..."):
        programs, layouts = buildengine.compile_programs(output_dir, analyzers, stems, output_names)
        literals = buildengine.runner_literals(
            info, analyzers, output_names, programs, buildengine.state_bytes(layouts)
        )
        script = buildengine.runner_script(literals)
        write_text_if_changed(output_dir / layout.RUNNER_FILENAME, script, "Run script")

    buildmarker.write(
        output_dir,
        {
            "uju_version": UJU_VERSION,
            "uju_source": info["uju_source"],
            "package": package_name,
            "products": [stem for stem in stems if stem],
            "model_version": info["model_version"],
            "model_digest": info["model_digest"],
        },
    )
    _banner("Done!")
    print(f"  Build time: {time.perf_counter() - started:.1f}s")
    if usage_hint:
        _print_usage(output_dir)
    print()


def build_info(
    package_name: str, model_version: str, model_digest: str, outputs: Sequence[str], spec: ModelSpec
) -> dict[str, object]:
    """생성 `main.py` 에 적는 빌드의 출처(``BUILD_INFO``)입니다.

    `uju run` 은 `uju_version` 과 `uju_source` 가 지금의 uju 와 다르면 그 폴더를 실행하지
    않습니다(:func:`uju.build.layout.rejection`). `model_version` 은 패키지의 ``__version__`` 이고, 적지 않은 패키지면
    빈 문자열입니다. `model_digest` 는 소스 지문입니다. 둘은 발행 명세와 샤드 기록에도 있어, 산출물을 어느 모델로
    계산했는지 알 수 있습니다.
    """
    return {
        "uju_version": UJU_VERSION,
        "uju_source": buildcache.uju_source_digest(),
        "model_package": package_name,
        "model_version": model_version,
        "model_digest": model_digest,
        "outputs": list(outputs),
        "catalog": list(spec.outputs),
        # 산출물의 `time = 0` 이 가리키는 시점은 계산 구간이 정합니다.
        "calc_origin": str(spec.origin_point) if spec.origin_point else None,
        "calc_end": str(spec.end_point) if spec.end_point else None,
        "calc_end_max": spec.calc_end_max,
    }


def _package_name(model_cls: type) -> str:
    return model_cls.__module__.split(".")[0]


def _resolve_products(model_cls: type, names: Sequence[str]) -> tuple[list[object], list[str | None]]:
    """상품 이름을 모델의 상품과 파일 이름으로 바꿉니다.

    이름을 주지 않으면 상품이 없는 빌드이고 ``([None], [None])`` 입니다.
    """
    if not names:
        return [None], [None]
    stems = [product_stem(name) for name in names]
    if duplicated := sorted({stem for stem in stems if stems.count(stem) > 1}):
        raise ValueError(
            f"Product names map to the same file name: {duplicated}\n  → Give them different names in [build] products."
        )
    return [resolve_product(model_cls, name) for name in names], list(stems)


def _require_time_methods(analyzers: Sequence[ModelAnalyzer], names: Sequence[str], vars_source: str) -> None:
    """기록할 이름이 빌드하는 모든 상품의 시간 메서드인지 확인합니다. 산출물의 열은 상품마다 다를 수 없습니다."""
    for name in names:
        info = analyzers[0].attributes.get(name)
        if info is None:
            raise ValueError(f"{vars_source} has a variable name the model does not know: {name}")
        if info.kind is not DefinitionKind.TIME_METHOD:
            raise ValueError(
                f"{vars_source} names '{name}', which is not a time method. Kind: {info.kind.name}\n"
                "  → Only time methods of the form `def X(self, t: int)` can be recorded."
            )
        if absent := [str(other.product) for other in analyzers if name not in other.attributes]:
            raise ValueError(
                f"'{name}' in {vars_source} is not in product {absent}. "
                "An output must exist for every product in the build."
            )


# =============================================================================
# 출력
# =============================================================================
def _banner(title: str) -> None:
    print("=" * 60)
    print(title)
    print("=" * 60)


@contextlib.contextmanager
def _stage(title: str) -> Iterator[None]:
    """단계의 제목과 걸린 시간을 출력합니다."""
    print(title)
    print("-" * 40)
    started = time.perf_counter()
    yield
    print(f"  Stage time: {time.perf_counter() - started:.1f}s")
    print()


def _print_products(products: Sequence[object]) -> None:
    if names := [str(product) for product in products if product is not None]:
        print(f"  Products: {', '.join(names)}")


def _print_span(spec: ModelSpec) -> None:
    if spec.origin_point is None and spec.end_point is None:
        return
    print(f"  Computation range: {describe_span(spec.origin_point, spec.end_point)}")
    print(f"  Time axis length: {spec.calc_end_max or 'projection_months'} (uju_spec.calc_end_max)")
    if spec.origin_point is not None:
        print(f"  Valuation date: {spec.origin_point} (time = 0 is this date)")


def _print_computation(analyzer: ModelAnalyzer, output_names: Sequence[str], spec: ModelSpec) -> None:
    """기록할 변수와 그것을 계산하는 데 필요한 정의의 수를 출력합니다."""
    extra = [name for name in output_names if name not in spec.outputs]
    if spec.outputs:
        print(
            f"  Outputs: {len(output_names)} = {len(spec.outputs)} in the output list + {len(extra)} outside: {extra}"
        )
    else:
        print(f"  Outputs: {', '.join(output_names)}")
    computed = [analyzer.attributes[name] for name in analyzer.computation_order(output_names)]
    properties = [info for info in computed if info.kind is not DefinitionKind.TIME_METHOD]
    reading_scenario = sum("scenario_id" in info.state_reads for info in properties)
    backward = sum(info.time_direction is Direction.BACKWARD for info in computed)
    print(f"  To compute: {counted(len(computed), 'definition')}")
    print(f"    Properties: {len(properties) - reading_scenario}")
    print(f"    Scenario-dependent properties: {reading_scenario}")
    print(f"    Forward methods: {len(computed) - len(properties) - backward}")
    print(f"    Backward methods: {backward}")


def _print_usage(output_dir: Path) -> None:
    print(f"  Build folder: {output_dir}")
    print(f"  Run script: {output_dir / layout.RUNNER_FILENAME}")
    print()
    print("How to run:")
    print(f"  uv run uju -C {config.app_root()} run --build-dir {output_dir}")
    print(f"  (run inputs come from [run] in the root {config.CONFIG_FILENAME})")
