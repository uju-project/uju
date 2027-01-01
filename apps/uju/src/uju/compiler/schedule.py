"""커널이 정의를 계산하는 순서를 정합니다.

계산을 층으로 나누는 규칙은 분석기의 :func:`uju.analysis.computation.computation_phases` 와 같습니다. 다만 IR 에서는
시점 식의 구간을 어림하므로 `if t >= 12:` 처럼 조건으로 좁힌 범위를 모릅니다. 그래서 층이 분석기보다 많을 수 있습니다.
층이 늘어도 값은 같습니다.

층을 나누면 순환이 되는 읽기는 한 루프에 둡니다. 그 루프가 아직 계산하지 않은 시점을 읽을 수 있으므로, 실행할 때
확인하고 읽으면 실패합니다(:attr:`Schedule.order_checks`).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Collection, Iterable, Mapping

from ..graphs import layer_numbers, reaches, topological_order
from ..ir import nodes as ir
from ..ir.graph import Dependencies
from ..spec import ModelSpec
from ..timeaxis import Direction
from .failures import CompileError
from .timereads import TimeRead

#: 계약마다 한 번 계산하는 프로그램과, 시나리오 묶음마다 계산하는 프로그램입니다.
CONST = "const"
LANE = "lane"


@dataclasses.dataclass(frozen=True, eq=False)
class Loop:
    """시간 루프 하나입니다."""

    #: 한 시점에서 계산하는 순서로 둔 시간 메서드입니다.
    names: tuple[str, ...]
    #: 앞 시점부터 계산하는지입니다.
    forward: bool
    #: 계산 구간의 끝(`full_end`)까지 도는지입니다. 아니면 투영 지평선에서 더 일찍 끝날 수 있습니다(`loop_end`).
    full_span: bool

    @property
    def end(self) -> str:
        """루프가 끝나는 인덱스의 이름입니다(:class:`uju.timeaxis.Span`)."""
        return "full_end" if self.full_span else "loop_end"


@dataclasses.dataclass(frozen=True)
class Phase:
    """층 하나입니다. 프로퍼티를 계산한 다음 루프를 차례로 돕니다."""

    layer: int
    properties: tuple[str, ...]
    loops: tuple[Loop, ...]


@dataclasses.dataclass(frozen=True)
class Schedule:
    """커널의 계산 순서입니다."""

    #: 프로그램(:data:`CONST`, :data:`LANE`)마다의 층입니다.
    phases: dict[str, list[Phase]]
    #: 시간 메서드마다 그것을 계산하는 루프입니다.
    home: dict[str, Loop]
    #: 계산하지 않은 시점을 읽을 수 있어 실행할 때 확인하는 읽기(노드의 `id`)입니다.
    order_checks: frozenset[int]


def build_schedule(
    kernel: list[str],
    lane: Collection[str],
    graph: Mapping[str, Dependencies],
    reads: Mapping[str, list[TimeRead]],
    spec: ModelSpec,
) -> Schedule:
    """`kernel` 의 정의를 계산하는 순서입니다.

    `lane` 은 그 가운데 레인 정의이고, `reads` 는 정의마다의 시점 읽기입니다.
    """
    directions = {
        name: Direction.BACKWARD if graph[name].direction is Direction.BACKWARD else Direction.FORWARD
        for name in kernel
        if graph[name].is_time_method
    }
    layers = _layers(kernel, graph, reads, directions)
    full_span = _full_span_layers(kernel, reads, layers, spec)
    phases: dict[str, list[Phase]] = {CONST: [], LANE: []}
    home: dict[str, Loop] = {}
    for program, steps in phases.items():
        names = [name for name in kernel if (name in lane) == (program == LANE)]
        for layer in sorted({layers[name] for name in names}):
            members = [name for name in names if layers[name] == layer]
            loops = []
            for direction in (Direction.FORWARD, Direction.BACKWARD):
                own = [name for name in members if directions.get(name) is direction]
                if own:
                    loop = Loop(_step_order(own, reads), direction is Direction.FORWARD, layer in full_span)
                    loops.append(loop)
                    home.update(dict.fromkeys(own, loop))
            steps.append(Phase(layer, tuple(name for name in members if name not in directions), tuple(loops)))
    return Schedule(phases, home, _order_checks(reads, home))


def _layers(
    kernel: list[str],
    graph: Mapping[str, Dependencies],
    reads: Mapping[str, list[TimeRead]],
    directions: Mapping[str, Direction],
) -> dict[str, int]:
    """정의마다의 층입니다."""
    members = set(kernel)
    edges = {name: graph[name].reads & members for name in kernel}
    #: 읽는 메서드의 루프가 아직 지나지 않은 시점을 읽을 수 있는 (읽는 메서드, 읽히는 메서드)입니다.
    ahead = {
        (read.reader, read.target)
        for name in directions
        for read in reads[name]
        if read.target in members and read.target != name and _reads_ahead(read, directions[name])
    }

    def distance(reader: str, target: str) -> int:
        if reader not in directions:
            return int(target in directions)
        turns = directions[reader] is Direction.FORWARD and directions.get(target) is Direction.BACKWARD
        return int(turns or (reader, target) in ahead)

    while True:
        waits = {name: [(target, distance(name, target)) for target in targets] for name, targets in edges.items()}
        layers = layer_numbers(waits)
        if layers is not None:
            return layers
        # 읽히는 메서드도 읽는 메서드를 기다리면 층으로 나눌 수 없습니다. 한 루프에 두고 실행할 때 확인합니다.
        circular = {(reader, target) for reader, target in ahead if reaches(edges, target, reader)}
        if not circular:
            reader, target = next(
                (name, target)
                for name, targets in waits.items()
                for target, distance_to in targets
                if distance_to and reaches(edges, target, name)
            )
            raise CompileError(
                f"Cannot order the computation: {reader} needs every value of {target}, "
                f"but {target} depends on {reader}."
            )
        ahead -= circular


def _reads_ahead(read: TimeRead, direction: Direction) -> bool:
    """이 방향의 루프가 아직 지나지 않은 시점을 읽을 수 있는지입니다."""
    return read.low < 0 if direction is Direction.BACKWARD else read.high > 0


def _full_span_layers(
    kernel: list[str], reads: Mapping[str, list[TimeRead]], layers: Mapping[str, int], spec: ModelSpec
) -> set[int]:
    """투영 지평선 뒤까지 계산해야 하는 층입니다.

    뒤의 층이 그 층의 시간 메서드를 지평선 뒤일 수 있는 시점에서 읽습니다.
    """
    if not spec.calc_end_max:
        return set()
    origin = "" if spec.origin_point is None else spec.origin_point.name
    return {
        layers[read.target]
        for name in kernel
        for read in reads[name]
        if layers.get(read.target, layers[name]) < layers[name]
        and not read.uses_t
        and not _within_horizon(read.node.index, origin)
    }


def _within_horizon(index: ir.Node | None, origin: str) -> bool:
    """언제나 투영 지평선 앞인 시점인지입니다. 정수, 평가 시점의 프로퍼티 `origin`, 이 둘에서 정수를 뺀 식입니다."""
    match index:
        case ir.Binary(op="-", left=left, right=right):
            return _is_integer(right) and _within_horizon(left, origin)
        case ir.ModelRead(name=name, called=False):
            return name == origin
    return _is_integer(index)


def _is_integer(node: ir.Node | None) -> bool:
    return isinstance(node, ir.Const | ir.Global) and isinstance(node.value, int) and not isinstance(node.value, bool)


def _step_order(names: Iterable[str], reads: Mapping[str, list[TimeRead]]) -> tuple[str, ...]:
    """한 시점에서 계산하는 순서입니다. 같은 시점의 값을 읽힐 수 있는 메서드가 앞에 옵니다."""
    rank = {name: position for position, name in enumerate(names)}
    same_step = {
        name: {read.target for read in reads[name] if read.target in rank and read.target != name and read.same_step}
        for name in rank
    }
    try:
        return tuple(topological_order(same_step, rank.__getitem__))
    except ValueError as error:
        raise CompileError(f"Time methods read each other at the same time t. {error}") from None


def _order_checks(reads: Mapping[str, list[TimeRead]], home: Mapping[str, Loop]) -> frozenset[int]:
    found = set()
    for name, loop in home.items():
        position = {other: index for index, other in enumerate(loop.names)}
        direction = Direction.FORWARD if loop.forward else Direction.BACKWARD
        for read in reads[name]:
            if home.get(read.target) is loop and (
                _reads_ahead(read, direction) or (read.same_step and position[read.target] >= position[name])
            ):
                found.add(id(read.node))
    return frozenset(found)
