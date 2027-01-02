"""상품마다 C 프로그램을 만들고, 그것을 실행하는 `main.py` 를 씁니다.

    <빌드 폴더>/
      main.py                           빌드의 사실을 적은 리터럴(:class:`uju.build.layout.BuildFacts`)과 실행기 호출
      engine/<상품>-<키>.so             커널(`uju.compiler.kernel`)
      engine/<상품>-prep-<키>.so        준비 프로그램(`uju.compiler.prep`). 계약 상수를 계산합니다
      engine/<상품>.pickle              실행기가 읽는 IR, 저장 배치(`Layout`, `PrepLayout`), 실행 사실
      <package>/                        모델 패키지 사본. C 로 옮기지 못한 정의를 해석기가 여기서 읽습니다

라이브러리의 확장자는 Windows 에서 `.dll`, macOS 에서 `.dylib` 입니다.

실행 전 점검, 워커 메모리 추정, 재시도, 병합은 모델을 임포트하지 않고 `main.py` 의 리터럴만 읽습니다.

실행기가 읽는 배치는 피클입니다. 빌드 폴더는 그 폴더를 만든 uju 로만 실행하므로(:func:`uju.build.layout.rejection`)
버전이 어긋나지 않고, 실행할 때 IR 을 다시 만드는 것보다 몇 배 빠릅니다.
"""

from __future__ import annotations

import hashlib
import json
import pickle
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import Executor, Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from pprint import pformat
from textwrap import wrap

from uju import timeaxis
from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.facts import runtime_facts
from uju.analysis.info import PolicyFields, TableReads
from uju.axes import current_axes
from uju.cacheroot import cache_root
from uju.compiler.failures import CompileError
from uju.compiler.kernel.layout import Layout
from uju.compiler.kernel.program import Program
from uju.compiler.layout import value_shape
from uju.compiler.plan import Plan, build_plan
from uju.compiler.prep.program import PrepProgram, prep_closure
from uju.compiler.toolchain import build_library, host_target
from uju.ir.model import ModelIR, build_model_ir
from uju.lanes import current_lanes
from uju.plural import counted
from uju.spec import ModelSpec, model_spec

from . import layout

#: 벡터 하나로 함께 계산하는 시나리오 수입니다. AVX2 와 AVX-512 모두 8 이 4 보다 빨랐습니다.
LANES = 8
#: 함께 실행하는 C 컴파일의 수입니다.
COMPILERS = 4
#: 계약을 계산하는 실행기입니다. 생성 `main.py` 가 부릅니다.
RUNNER_MODULE = "uju.run.runner"


#: 기록 변수가 호스트 정의가 된 이유(`uju.compiler.plan.Plan.host` 의 값)마다 사용자가 할 일입니다.
_HOST_OUTPUT_HINTS = {
    "input": (
        "The body reads inputs (`policy_field`, `table_lookup` and so on) directly. Move the input reads to a property "
        "and read that property from this time method. A read that depends on `t`, such as `grid_cell`, goes to "
        "another time method instead."
    ),
    "try": (
        "The body has a `try`. Move the computation with the `try` to a property and read its value from this time "
        "method."
    ),
    "text": (
        "The body handles strings or calls `calendar.monthrange`. Move that part to a property and read its value from "
        "this time method."
    ),
    "str": "It returns a string. A recorded variable must be a time method that returns a number.",
}


def _host_output_message(output: str, reason: str | None) -> str:
    """기록 변수가 호스트 정의라서 빌드를 중단할 때의 메시지입니다. 이유와 고칠 방법을 함께 적습니다."""
    message = f"Recorded variable {output} is a definition computed by the host, so the engine cannot aggregate it"
    hint = _HOST_OUTPUT_HINTS.get(reason or "")
    return message if hint is None else f"{message}\n  → {hint}"


def _product_name(analyzer: ModelAnalyzer) -> str:
    """리터럴에 적는 상품 이름입니다. 상품을 쓰지 않는 모델이면 빈 문자열입니다."""
    return "" if analyzer.product is None else str(analyzer.product)


def _closure_roots(analyzer: ModelAnalyzer, output_names: Sequence[str]) -> list[str]:
    """계약 필드와 표 읽기를 셀 때 시작하는 이름입니다. 기록 변수와, 계산 구간을 정하는 프로퍼티입니다."""
    spec = model_spec(analyzer.model_cls)
    return list(dict.fromkeys([*output_names, *timeaxis.names_read(spec.origin_point, spec.end_point)]))


def prep_program(plan: Plan, layout: Layout, spec: ModelSpec, *, check: bool = False) -> PrepProgram:
    """상품 하나의 준비 프로그램입니다. 커널이 읽는 계약 상수와 그 상수가 읽는 정의를 모두 담습니다.

    `check` 를 켜면 정의를 부를 때마다 작업 메모리를 정해진 값으로 덮습니다. 초기화하지 않은 메모리를 읽는 오류가 이때
    드러나므로 테스트가 씁니다.
    """
    traced = [name for trace in layout.traces for name in trace.reads]
    names = [*traced, *timeaxis.names_read(spec.origin_point, spec.end_point)]
    return PrepProgram(plan, prep_closure(plan, names), dict(layout.strings), check=check)


def state_bytes(layouts: Sequence[Layout]) -> dict[str, int]:
    """워커 하나가 계약마다 쓰는 메모리(바이트)입니다. 상품 가운데 가장 큰 값을 반환합니다.

    `fixed` 는 시간 축 길이와 상관없는 크기입니다. 계약 상수, 레인 버퍼, 호스트 값입니다. `per_step` 은 시점 하나가
    더하는 크기입니다. 전체 구간을 저장하는 시간 배열과 호스트가 계산하는 시간 메서드입니다. 레인 버퍼는 시나리오
    :data:`LANES` 개만 담으므로 시나리오 수와 상관없습니다.
    """
    fixed = per_step = 0
    for one in layouts:
        fixed = max(fixed, one.const_size + one.lane_size + one.host_size + one.zero_size + one.scratch_size)
        series = sum(value.size for value in one.series)
        per_step = max(per_step, sum(one.slots[name].size for name in one.full) + series)
    return {"fixed": fixed, "per_step": per_step}


def _literal(name: str, value: object, comment: str, *, sort_dicts: bool = True) -> str:
    """설명 주석과 `이름 = 값` 으로 된 소스입니다."""
    lines = [f"# {line}" for line in wrap(comment, width=108)]
    return "\n".join([*lines, f"{name} = {pformat(value, width=110, sort_dicts=sort_dicts)}"])


def runner_literals(
    info: Mapping[str, object],
    analyzers: Sequence[ModelAnalyzer],
    output_names: Sequence[str],
    programs: Mapping[str, Mapping[str, str]],
    state: Mapping[str, int],
) -> str:
    """생성 `main.py` 의 리터럴 소스입니다.

    :data:`uju.build.layout.LITERAL_NAMES` 를 차례로 적고, 실행기에 넘길 `ENGINE_PROGRAMS` 를 더합니다.

    `BUILD_DIGEST` 는 빌드의 출처(uju 버전, 소스 지문, 모델 지문, 출력 이름)와 C 라이브러리의 파일 이름(C 소스의 지문)을
    해시한 값입니다. 입력이 같으면 어느 컴퓨터에서 빌드해도 같습니다. `uju merge` 는 이 값이 다른 샤드를 합치지
    않습니다(:func:`uju.run.identity.require_same_build`).
    """
    first = analyzers[0]
    spec = model_spec(first.model_cls)
    digest = hashlib.sha256(json.dumps(dict(info), ensure_ascii=False, sort_keys=True, default=str).encode("utf-8"))
    digest.update(json.dumps(programs, sort_keys=True).encode("utf-8"))
    # 상품마다 읽는 필드와 표가 다르므로 상품마다 셉니다.
    roots = [_closure_roots(analyzer, output_names) for analyzer in analyzers]
    field_reads = {
        _product_name(analyzer): analyzer.policy_field_reads(names)
        for analyzer, names in zip(analyzers, roots, strict=True)
    }
    tables = TableReads.merge([analyzer.table_reads(names) for analyzer, names in zip(analyzers, roots, strict=True)])

    literals = [
        _literal(
            "BUILD_INFO",
            dict(info),
            "Where this build came from; written by uju build (a read-only record).",
            sort_dicts=False,
        ),
        _literal(
            "BUILD_DIGEST",
            digest.hexdigest()[:16],
            "The identity of this build; shard records carry it so that `uju merge` does not mix shards of other "
            "builds (uju.run.manifest).",
        ),
        _literal(
            "OUTPUT_NAMES",
            list(output_names),
            "Output names the artifact computes; `vars` in the run inputs chooses which of them to record and at which "
            "times.",
        ),
        _literal(
            "TIME_AXIS",
            spec.calc_end_max,
            "Time axis length: the upper bound of the computation end the model declares "
            "(Model.uju_spec.calc_end_max). None means projection_months.",
        ),
        _literal(
            "AXES_DEFAULTS",
            first.axis_defaults,
            "Named axes the model declares -> defaults (uju.axes). "
            "`axes` in the run inputs overrides only these names.",
        ),
        _literal(
            "PARAMS_DEFAULTS",
            first.param_defaults,
            "Run parameters the model declares with `run_param()` -> defaults (uju.params). `params` in the run inputs "
            "overrides only these names.",
        ),
        _literal(
            "POLICY_FIELDS",
            asdict(PolicyFields.of(field_reads, spec.optional_policy_fields)),
            "Policy fields read by the closure of the output names (uju.analysis.info.PolicyFields). The pre-run check "
            "compares them with the parquet schema of [run] policy_dir: reads lists fields per product, optional lists "
            "fields the model declares as possibly absent, prefixes and unknown are reads whose field name is not "
            "known statically, and defaults holds the default per field.",
        ),
        _literal(
            "TABLE_READS",
            tables.as_literal(),
            "Tables the closure of the output names reads by literal name (uju.analysis.info.TableReads). The pre-run "
            "check compares them with the parquet metadata (files, key levels, columns) of [run] table_dirs.",
        ),
    ]
    if first.product is not None:
        literals += [
            _literal(
                "PRODUCT_FILES",
                {stem: str(product) for stem, product in spec.product_files.items()},
                "Policy file name (uppercase stem) -> product (Model.uju_spec.product_files). The pre-run check "
                "compares them with the file names in [run] policy_dir and stops on a file not in the mapping.",
            ),
            _literal(
                "BUILD_PRODUCTS",
                tuple(_product_name(analyzer) for analyzer in analyzers),
                "The products in this build. The pre-run check stops on a policy file of another product.",
            ),
        ]
    literals += [
        _literal(
            "ENGINE_STATE",
            dict(state),
            "Storage (bytes) one worker holds per policy: fixed + per_step x time axis length. Used to estimate worker "
            "memory.",
        ),
        _literal(
            "ENGINE_PROGRAMS",
            dict(programs),
            "Product (empty string for a model without products) -> artifact and host layout (file names under "
            "`engine/`).",
        ),
    ]
    return "\n".join(literals)


def runner_script(literals: str) -> str:
    """빌드 폴더의 `main.py` 입니다."""
    return f'''"""Model run script.

Generated automatically - do not edit.

`uju run` starts it and feeds the run inputs through stdin. `{RUNNER_MODULE}` walks the policies, aggregates and
writes the shard records. `uju run` parses the literals below without importing this file
(`uju.build.layout.BuildFacts`).
"""
from pathlib import Path

{literals}

if __name__ == "__main__":
    from {RUNNER_MODULE} import main

    raise SystemExit(main(Path(__file__).resolve().parent, ENGINE_PROGRAMS))
'''


@dataclass(frozen=True)
class _Library:
    """컴파일한 C 라이브러리와 컴파일에 걸린 시간(초)입니다. 캐시에 있던 것이면 0 에 가깝습니다."""

    path: Path
    seconds: float

    @property
    def filenames(self) -> tuple[str, str]:
        return self.path.name, self.path.with_suffix(".c").name

    def describe(self) -> str:
        return f"{self.path.name} ({self.path.stat().st_size / 1e6:.1f} MB)"


@dataclass(frozen=True)
class _Compiler:
    """C 소스를 스레드에서 컴파일해 `engine/` 에 둡니다. 전에 컴파일한 소스는 캐시에서 복사합니다."""

    engine_dir: Path
    cache_dir: Path
    threads: Executor

    def submit(self, source: str, name: str) -> Future[_Library]:
        return self.threads.submit(self._build, source, name)

    def _build(self, source: str, name: str) -> _Library:
        started = time.perf_counter()
        path = build_library(source, self.engine_dir, name=name, cache_dir=self.cache_dir)
        return _Library(path, time.perf_counter() - started)


@dataclass(frozen=True)
class _ProductPrograms:
    """상품 하나의 두 C 프로그램입니다. 컴파일은 스레드에서 이어집니다."""

    analyzer: ModelAnalyzer
    name: str
    plan: Plan
    kernel: Program
    prep: PrepProgram
    kernel_library: Future[_Library]
    prep_library: Future[_Library]
    #: 두 C 소스를 만드는 데 걸린 시간(초)입니다. 느린 단계가 소스 생성인지 컴파일인지 로그로 구별합니다.
    source_seconds: float

    @classmethod
    def start(cls, analyzer: ModelAnalyzer, name: str, plan: Plan, compiler: _Compiler) -> _ProductPrograms:
        started = time.perf_counter()
        kernel = Program(plan, lanes=LANES)
        # 준비 프로그램의 소스를 만드는 동안 커널을 컴파일합니다.
        kernel_library = compiler.submit(kernel.source(), name)
        prep = prep_program(plan, kernel.layout, model_spec(analyzer.model_cls))
        prep_library = compiler.submit(prep.source(), f"{name}-prep")
        source_seconds = time.perf_counter() - started
        return cls(analyzer, name, plan, kernel, prep, kernel_library, prep_library, source_seconds)

    def write_host(self, engine_dir: Path, model_ir: ModelIR) -> Path:
        """실행기가 읽는 배치를 피클로 씁니다. 내용이 같으면 파일을 그대로 둡니다."""
        host = engine_dir / f"{self.name}.pickle"
        payload = pickle.dumps(
            {
                "model_ir": model_ir,
                "layout": self.kernel.layout,
                "prep": self.prep.layout,
                # 모델 인스턴스가 캐시를 비울 때 쓰는 사실입니다. 없으면 실행기가 계약 파일마다 모델을 분석합니다.
                "runtime_facts": runtime_facts(self.analyzer),
                # 배치를 만들 때의 축 폭과 시나리오 수입니다. 실행기가 이번 실행의 값과 같은지 확인합니다.
                "axes": current_axes(),
                "num_scenarios": current_lanes(),
            },
            protocol=pickle.HIGHEST_PROTOCOL,
        )
        if not host.is_file() or host.read_bytes() != payload:
            host.write_bytes(payload)
        return host

    def report(self) -> None:
        kernel, prep = self.kernel_library.result(), self.prep_library.result()
        compiled, interpreted = len(self.prep.layout.entries), len(self.prep.layout.interpreted)
        print(
            f"  [{self.name}] kernel {kernel.describe()}, prep program {prep.describe()}, lanes {LANES}, {host_target().cpu}"
        )
        print(
            f"    {len(self.plan.kernel)} kernel definitions, {len(self.plan.host)} host definitions "
            f"({compiled}/{compiled + interpreted} in the prep program)"
        )
        print(
            f"    Source generation {self.source_seconds:.1f}s, C compile (0 on a cache hit): kernel "
            f"{kernel.seconds:.1f}s, prep program {prep.seconds:.1f}s"
        )


def _check_outputs(plan: Plan, output_names: Sequence[str]) -> None:
    """기록 변수가 모두 커널이 계산하는 수치인지 확인합니다. 아니면 :class:`CompileError` 를 냅니다."""
    for output in output_names:
        if output not in plan.kernel:
            raise CompileError(_host_output_message(output, plan.host.get(output)), (output,))
        shape = value_shape(plan.view.definitions[output].returns)
        if (shape.item if shape.kind == "array" else shape.kind) not in ("f", "i", "b"):
            raise CompileError(f"Recorded variable {output} is not numeric", (output,))


def compile_programs(
    output_dir: Path,
    analyzers: Sequence[ModelAnalyzer],
    stems: Sequence[str | None],
    output_names: Sequence[str],
) -> tuple[dict[str, dict[str, str]], list[Layout]]:
    """상품마다 C 라이브러리와 배치를 `engine/` 에 만들고, `ENGINE_PROGRAMS` 의 값과 상품마다의 배치를 반환합니다.

    `stems` 는 `analyzers` 와 같은 순서의 파일 이름입니다. 이번 빌드가 만들지 않은 파일은 `engine/` 에서 지웁니다.
    """
    engine_dir = output_dir / layout.ENGINE_DIRNAME
    engine_dir.mkdir(parents=True, exist_ok=True)
    model_cls = analyzers[0].model_cls
    started = time.perf_counter()
    model_ir = build_model_ir(model_cls)
    print(f"  Model IR: {counted(len(model_ir.groups), 'definition')}, {time.perf_counter() - started:.1f}s")

    products: list[_ProductPrograms] = []
    cache_dir = cache_root().engine
    with ThreadPoolExecutor(COMPILERS) as threads:
        compiler = _Compiler(engine_dir, cache_dir, threads)
        for analyzer, stem in zip(analyzers, stems, strict=True):
            plan = build_plan(model_ir.view(analyzer.product), model_spec(model_cls), list(output_names))
            _check_outputs(plan, output_names)
            products.append(_ProductPrograms.start(analyzer, stem or "model", plan, compiler))

    programs: dict[str, dict[str, str]] = {}
    written: set[str] = set()
    for product in products:
        kernel, prep = product.kernel_library.result(), product.prep_library.result()
        host = product.write_host(engine_dir, model_ir)
        product.report()
        programs[_product_name(product.analyzer)] = {
            "library": kernel.path.name,
            "prep": prep.path.name,
            "host": host.name,
        }
        written.update(kernel.filenames, prep.filenames, [host.name])
    for path in engine_dir.iterdir():
        if path.is_file() and path.name not in written:
            path.unlink()
    return programs, [product.kernel.layout for product in products]
