"""상품 하나의 정의를 호스트, 계약 상수, 레인으로 나눕니다.

- **호스트 정의.** 입력 읽기, `try`, 문자 함수처럼 커널에서 계산할 수 없는 것이 있는
  정의입니다(:mod:`uju.compiler.hostforms`). 준비 프로그램(:mod:`uju.compiler.prep`)이 계약마다 계산하고, 커널이 읽는
  값만 커널에 넘깁니다.
- **계약 상수.** 시나리오와 무관한 나머지 정의입니다. 커널이 계약마다 한 번 계산합니다.
- **레인 정의.** 시나리오에 따라 값이 다른 정의입니다. 커널이 시나리오 `W` 개를 벡터 하나로 묶어 계산합니다. 레인 정의
  안에도 호스트가 계산하는 식이 있을 수 있습니다(:mod:`uju.compiler.hosttrace`).

커널의 계산 순서는 :mod:`uju.compiler.schedule` 이, 값을 남기는 시점 수는 :mod:`uju.compiler.retention` 이 정합니다.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Collection, Sequence

from ..ir import nodes as ir
from ..ir.graph import Dependencies, closure, model_dependencies
from ..ir.infer import TypeInference
from ..ir.model import ProductView
from ..spec import ModelSpec
from .failures import CompileError
from .hostforms import host_reason
from .hosttrace import HostTrace, has_host_expression, host_trace
from .lanefacts import LaneFacts
from .lanetry import try_problems
from .layout import Field, record_layout
from .retention import UNREACHABLE_T, inplace_carry, retention_windows
from .schedule import Loop, Phase, build_schedule
from .timereads import time_reads


@dataclasses.dataclass(frozen=True)
class Plan:
    """상품 하나를 컴파일하는 계획입니다."""

    view: ProductView
    graph: dict[str, Dependencies]
    outputs: tuple[str, ...]
    #: 호스트 정의와, 커널이 계산할 수 없는 이유의 이름(:func:`uju.compiler.hostforms.host_reason`)입니다.
    host: dict[str, str]
    #: 커널이 읽는 호스트 정의입니다. 이름순입니다.
    frontier: list[str]
    #: 커널이 계산하는 정의입니다. 읽히는 정의가 앞에 옵니다.
    kernel: list[str]
    #: 그 가운데 레인 정의입니다.
    lane: frozenset[str]
    #: 커널의 정의마다의 타입 추론입니다.
    inferences: dict[str, TypeInference]
    #: 레인 정의마다, 안에 있는 호스트 식입니다.
    traces: dict[str, HostTrace]
    #: 프로그램(:data:`~uju.compiler.schedule.CONST`, :data:`~uju.compiler.schedule.LANE`)마다의 층입니다.
    phases: dict[str, list[Phase]]
    #: 시간 메서드마다 그것을 계산하는 루프입니다.
    home: dict[str, Loop]
    #: 계산하지 않은 시점을 읽을 수 있어 실행할 때 확인하는 읽기(노드의 `id`)입니다.
    order_checks: frozenset[int]
    #: 시간 메서드마다의 보존 창입니다. 시간 축 전체를 남기는 메서드는 없습니다.
    window: dict[str, int]
    #: 앞 시점의 Record 를 옮기지 않고 이어 쓰는 시간 메서드와, 그것을 읽는 노드의 `id` 입니다.
    carries: dict[str, int]
    #: 커널이 계산할 수 있는 시간 축 길이의 상한입니다. 상한이 없으면 `None`
    #: 입니다(:data:`~uju.compiler.retention.UNREACHABLE_T`).
    unreachable_t: int | None


def build_plan(view: ProductView, spec: ModelSpec, outputs: Sequence[str], *, full_arrays: bool = False) -> Plan:
    """상품 하나의 계획입니다. 컴파일할 수 없으면 :class:`~uju.compiler.failures.CompileError` 입니다.

    `full_arrays` 이면 모든 시간 메서드가 시간 축 전체를 남깁니다. 모든 값을 비교하는 테스트와 개발 도구가 씁니다.
    """
    graph = model_dependencies(view)
    names = closure(graph, outputs)
    inferences = _infer(view, names)
    lane = frozenset(name for name in names if graph[name].scenario_dependent)
    traces = _host_traces(view, [name for name in names if name in lane], inferences, lane)
    reasons = {name: host_reason(view.definitions[name], inferences[name]) for name in names if name not in lane}
    host = {name: reason for name, reason in reasons.items() if reason is not None}
    kernel = [name for name in names if name not in host]
    for name in outputs:
        if not graph[name].is_time_method:
            raise CompileError(f"Output {name} is not a time method.")

    reads = {name: time_reads(view.definitions[name], view) for name in kernel}
    schedule = build_schedule(kernel, lane, graph, reads, spec)
    window: dict[str, int] = {}
    carries: dict[str, int] = {}
    if not full_arrays:
        found = {name: id(read) for name in kernel if (read := inplace_carry(view.definitions[name])) is not None}
        window = retention_windows(reads, schedule.home, outputs, found)
        carries = {name: read for name, read in found.items() if window.get(name) == 1}
    unreachable = [read.min_t for found in reads.values() for read in found if read.min_t >= UNREACHABLE_T]
    return Plan(
        view=view,
        graph=graph,
        outputs=tuple(outputs),
        host=host,
        frontier=sorted({name for reader in kernel for name in graph[reader].reads if name in host}),
        kernel=kernel,
        lane=lane,
        inferences={name: inferences[name] for name in kernel},
        traces=traces,
        phases=schedule.phases,
        home=schedule.home,
        order_checks=schedule.order_checks,
        window=window,
        carries=carries,
        unreachable_t=min(unreachable) if unreachable and window else None,
    )


def _infer(view: ProductView, names: list[str]) -> dict[str, TypeInference]:
    """정의마다 타입을 추론합니다. 모델 문법에 없는 코드가 있으면 :class:`CompileError` 입니다."""
    time_methods = {name for name, definition in view.definitions.items() if definition.is_time_method}
    found: dict[str, TypeInference] = {}
    for name in names:
        definition = view.definitions[name]
        if definition.rejections:
            raise CompileError(f"{name}: a form outside the spec: {definition.rejections[0].describe()}")
        if definition.is_time_method and "t" in ir.assigned_names(definition.body):
            raise CompileError(f"{name}: the time method assigns t again; use another name")
        found[name] = TypeInference(definition, view.returns, time_methods)
    return found


def _host_traces(
    view: ProductView, names: list[str], inferences: dict[str, TypeInference], lane: Collection[str]
) -> dict[str, HostTrace]:
    """레인 정의에서 호스트가 계산하는 식을 찾습니다. C 로 옮길 수 없는 코드가 남으면 :class:`CompileError` 입니다."""
    traces: dict[str, HostTrace] = {}
    problems: dict[str, list[str]] = {}
    for name in names:
        definition, inference = view.definitions[name], inferences[name]
        has_try = any(isinstance(node, ir.Try) for node in ir.walk(definition.body))
        has_site = has_host_expression(definition, inference)
        if not has_try and not has_site:
            continue
        facts = LaneFacts(
            definition, inference, lane=True, reads_lane=lane.__contains__, uniform=_own_fields(definition)
        )
        found = try_problems(definition, facts) if has_try else []
        if has_site:
            trace, unsupported = host_trace(definition, inference, facts)
            found += unsupported
            if trace is not None:
                traces[name] = trace
        if found:
            problems[name] = found
    if problems:
        lines = [f"\n  {name}: {problem}" for name, found in problems.items() for problem in found]
        raise CompileError(f"Lane definitions have forms that cannot be translated to C:{''.join(lines)}", problems)
    return traces


def _own_fields(definition: ir.Definition) -> dict[str, dict[str, Field]]:
    """:class:`LaneFacts` 의 `uniform` 입니다.

    다른 레인 정의의 필드는 모두 레인 값으로 봅니다. 나중에 커널이 균일 필드를 더 찾아도, 여기에서 레인 값이 아닌 식은
    그때도 레인 값이 아닙니다.
    """
    returns = definition.returns
    if returns is None or not returns.is_record:
        return {}
    return {definition.name: {field.name: field for field in record_layout(returns.record_cls).fields}}
