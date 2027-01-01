"""커널을 빌드해 해석기와 값을 비교합니다.

커널 정의마다, 시점마다 비교합니다. 해석기(`uju.ir.interpret.Evaluator`)의 값은 모델을 파이썬으로 실행한 값과 같음을
`test_ir_values.py` 가 확인하므로, 여기서 같으면 커널도 파이썬으로 실행한 값과 같습니다.

- 비교하는 시점은 그 정의의 루프가 계산하는 `[0, 루프 끝)` 입니다. 커널은 그 밖의 시점을 계산하지 않습니다.
- 커널이 계산에 실패하면, 실패한 정의와 시점에서 해석기도 같은 종류의 예외를 내야 합니다.
- 검사 모드로 빌드한 커널은 플랫폼의 수학 함수를 쓰고, 정의를 부를 때마다 반환값과 스크래치를 0 이 아닌 값으로 덮습니다.
  그래서 필요한 채움을 컴파일러가 빼면 값이 달라집니다.
- 검사 모드가 아닌 커널은 실수를 상대 허용오차 `RUN_RTOL` 로 비교합니다.
"""

from __future__ import annotations

import functools
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import numpy as np
from irmodels import Contract

from uju import Uju
from uju.build.engine import prep_program
from uju.compiler.failures import CompileError
from uju.compiler.kernel.artifact import Artifact, KernelError
from uju.compiler.kernel.host import Host
from uju.compiler.kernel.layout import Layout
from uju.compiler.kernel.program import Program
from uju.compiler.layout import ValueShape
from uju.compiler.plan import Plan, build_plan
from uju.compiler.prep.runner import PrepRunner
from uju.compiler.toolchain import build_library
from uju.ir.graph import closure, model_dependencies
from uju.ir.interpret import Evaluator
from uju.ir.model import build_model_ir
from uju.spec import model_spec

#: 검사 모드가 아닌 커널의 상대 허용오차입니다. 그 커널은 직접 만든 `pow`, `exp`, `log` 를 씁니다(`runtime/uju_pow.h`).
RUN_RTOL = 1e-12


class Compiled:
    """모델 하나를 컴파일한 커널입니다.

    `outputs` 를 주면 `uju run` 처럼 그 출력에 필요한 시점만 남기고, 출력의 값만 비교합니다. 주지 않으면 컴파일할 수
    있는 모든 시간 메서드의 모든 시점을 남깁니다.
    """

    def __init__(
        self,
        model_cls: type,
        build_dir: Path,
        *,
        lanes: int,
        skip: frozenset[str] = frozenset(),
        check: bool = True,
        profile: bool = False,
        outputs: list[str] | None = None,
    ) -> None:
        self.model_ir = build_model_ir(model_cls)
        self.windowed = outputs is not None
        #: 컴파일할 수 없어 뺀 정의입니다.
        self.excluded: set[str] = set()
        self._spec = model_spec(model_cls)
        self._build_dir = build_dir
        self.plan = self._plan(outputs, skip)
        program = Program(self.plan, lanes=lanes, check=check, profile=profile)
        source = program.source()
        self.layout: Layout = program.layout
        self.artifact = Artifact(build_library(source, build_dir), self.layout)

    def _plan(self, outputs: list[str] | None, skip: frozenset[str]) -> Plan:
        """컴파일할 수 없는 정의가 나오면, 그것에 의존하는 출력을 빼고 다시 계획합니다."""
        view = self.model_ir.view(None)
        graph = model_dependencies(view)
        if outputs is None:
            outputs = [
                name
                for name, definition in view.definitions.items()
                if definition.is_time_method
                and name not in skip
                and not any(view.definitions[dep].rejections for dep in closure(graph, [name]))
            ]
        while True:
            try:
                return build_plan(view, self._spec, outputs, full_arrays=not self.windowed)
            except CompileError as error:
                if not error.names:
                    raise
                self.excluded |= error.names
                outputs = [name for name in outputs if error.names.isdisjoint(closure(graph, [name]))]

    @functools.cached_property
    def prep(self) -> PrepRunner:
        """`uju build` 가 만드는 준비 프로그램입니다. 검사 모드로 빌드합니다."""
        program = prep_program(self.plan, self.layout, self._spec, check=True)
        library = build_library(program.source(), self._build_dir, name="prep")
        return PrepRunner(library, program.layout, self.plan.view)


def _leaf_kinds(shape: ValueShape) -> list[str]:
    """값을 이루는 스칼라의 종류(`f`, `i`, `b`, `s`)입니다."""
    if shape.kind == "record":
        assert shape.record is not None
        return [field.kind for field in shape.record.fields for _ in range(field.leaves)]
    return [shape.item if shape.kind == "array" else shape.kind] * shape.leaves


def _python_leaves(value: Any, shape: ValueShape) -> list[Any]:
    """해석기의 값을 스칼라로 폅니다. 실수는 바이트로 바꿉니다."""
    if shape.kind == "record":
        assert shape.record is not None
        data = value.to_numpy()
        items = [item for field in shape.record.fields for item in np.asarray(data[field.name]).ravel()]
    else:
        items = list(np.asarray(value).ravel())
    convert = {"f": lambda item: np.float64(item).tobytes(), "s": str, "b": int, "i": int}
    return [convert[kind](item) for kind, item in zip(_leaf_kinds(shape), items, strict=True)]


def _kernel_leaves(words: np.ndarray, shape: ValueShape, texts: Mapping[int, str]) -> list[Any]:
    """커널의 값을 스칼라로 폅니다. 실수는 바이트로, 문자열 코드는 문자열로 바꿉니다."""
    convert = {
        "f": lambda word: np.int64(word).tobytes(),
        "s": lambda word: texts.get(word, f"<코드 {word}>"),
        "b": int,
        "i": int,
    }
    words = np.ascontiguousarray(words).view(np.int64).tolist()
    return [convert[kind](word) for kind, word in zip(_leaf_kinds(shape), words, strict=True)]


def _same(want: Any, got: Any, rtol: float | None) -> bool:
    """실수는 `|커널 - 해석기| <= rtol × |해석기|` 면 같습니다. `rtol` 이 없으면 바이트까지 같아야 합니다."""
    if want == got or rtol is None or not isinstance(want, bytes):
        return want == got
    a, b = np.frombuffer(want + got, np.float64)
    return bool(a == b or (np.isnan(a) and np.isnan(b)) or abs(b - a) <= rtol * abs(a))


def differences(
    compiled: Compiled, contract: Contract, *, rtol: float | None = None, prepared: bool = False
) -> tuple[list[str], int]:
    """계약 하나를 커널과 해석기로 계산해, 다른 값의 설명과 비교한 값의 수를 반환합니다.

    `prepared` 면 호스트가 `uju run` 처럼 준비 프로그램의 값을 받습니다. 해석기는 받지 않습니다.
    """
    plan, layout, artifact = compiled.plan, compiled.layout, compiled.artifact
    scenarios = sorted(contract)
    evaluators = {scenario: Evaluator(compiled.model_ir, make()) for scenario, make in contract.items()}

    def interpret(name: str, scenario: int, t: int) -> tuple[Any, Exception | None]:
        evaluator = evaluators[scenario]
        try:
            if plan.view.definitions[name].is_time_method:
                return evaluator.read_at(name, t), None
            return evaluator.read(name), None
        except Exception as error:
            return None, error

    frame = Host(compiled.model_ir, layout).frame(contract[scenarios[0]](), compiled.prep if prepared else None)
    texts = {code: text for text, code in frame.codes.items()}
    names = [name for name in plan.kernel if name in plan.outputs or not compiled.windowed]
    computed: dict[tuple[str, int], np.ndarray] = {}
    try:
        for batch in artifact.run(frame, scenarios):
            for name in names:
                values = artifact.values(name, getattr(frame.span, layout.ends[name]) if name in layout.ends else 1)
                for lane, scenario in enumerate(batch if name in plan.lane else scenarios[:1]):
                    computed[name, scenario] = values[:, :, lane]
    except KernelError as failure:
        value, error = interpret(failure.definition, max(failure.scenario, scenarios[0]), failure.t)
        if error is None:
            return [f"커널만 실패합니다: {failure} / 해석기 {value!r:.60}"], 1
        if not (isinstance(error, failure.error_type) or issubclass(failure.error_type, type(error))):
            return [f"실패한 이유가 다릅니다: 커널 {failure} / 해석기 {error!r}"], 1
        return [], 1

    lines: list[str] = []
    compared = 0
    for (name, scenario), values in computed.items():
        shape = layout.shapes[name]
        for t, words in enumerate(values):
            compared += 1
            where = f"{name}({t}) 시나리오 {scenario}"
            value, error = interpret(name, scenario, t)
            if error is not None:
                lines.append(f"{where}: 해석기만 실패합니다 {error!r}")
                continue
            want, got = _python_leaves(value, shape), _kernel_leaves(words, shape, texts)
            if not all(_same(a, b, rtol) for a, b in zip(want, got, strict=True)):
                lines.append(f"{where}: 해석기 {value!r:.60} / 커널 {got!r:.60}")
    return lines, compared


def assert_same_values(compiled: Compiled, contracts: list[Contract], **options: Any) -> None:
    total = 0
    for contract in contracts:
        lines, compared = differences(compiled, contract, **options)
        assert not lines, "\n".join(lines[:20])
        total += compared
    assert total > 0


def scenarios(model_cls: type[Uju], count: int, *, months: int = 3) -> Contract:
    """시나리오 번호만 다른 계약입니다."""

    def make(scenario: int) -> Uju:
        instance = model_cls(projection_months=months)
        instance.scenario_id = scenario
        return instance

    return {scenario: functools.partial(make, scenario) for scenario in range(count)}
