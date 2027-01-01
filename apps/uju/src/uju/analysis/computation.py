"""속성을 계산하는 순서를 정합니다.

프로퍼티는 한 번 계산하고 시간 메서드는 시점마다 계산합니다. 프로퍼티가 `self.X(1)` 처럼 시간 메서드를 읽으면 `X` 를
모든 시점에서 먼저 계산해야 합니다. 그래서 계산을 층으로 나누고, 층마다 프로퍼티를 계산한 다음 시간 메서드를 계산합니다.
보통 층은 하나입니다.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping

from uju.plural import listed

from ..definitions import DefinitionKind
from ..graphs import Graph, layer_numbers, reaches
from ..timeaxis import Direction
from .info import AttributeInfo, SameStepRead


def _is_time_method(info: AttributeInfo) -> bool:
    return info.kind is DefinitionKind.TIME_METHOD


def _is_backward(info: AttributeInfo) -> bool:
    return info.time_direction is Direction.BACKWARD


def _reads_ahead_of_loop(info: AttributeInfo) -> list[str]:
    """시간 메서드가 아직 계산하지 않은 시점일 수 있는 시점에서 읽는 다른 속성입니다."""
    found = info.past_dependencies if _is_backward(info) else info.future_dependencies
    return [name for name in found if name != info.name]


# =============================================================================
# 층
# =============================================================================


def computation_phases(
    attributes: Mapping[str, AttributeInfo], graph: Graph, required: Collection[str]
) -> dict[str, int]:
    """계산할 속성마다 층의 번호를 정합니다. 번호는 0 부터입니다.

    속성은 자기가 읽는 것과 같은 층이거나 뒤의 층입니다. 다음은 반드시 뒤의 층입니다.

    - 시간 메서드를 읽는 프로퍼티입니다.
    - 아직 계산하지 않은 시점을 읽는 시간 메서드입니다. 앞 시점부터 계산하면서 `Y(t + 1)` 을 읽으면 `Y` 는 앞의
      층입니다.
    - 거꾸로 계산하는 메서드를 읽는, 앞 시점부터 계산하는 메서드입니다. 한 층에서는 앞 시점부터 계산하는 메서드를 먼저
      계산합니다.

    `graph` 에는 다른 시점에서 읽는 의존도 있어야 합니다. 층을 정할 수 없으면 `ValueError` 입니다.
    """

    def distance(reader: AttributeInfo, target: AttributeInfo) -> int:
        if not _is_time_method(reader):
            return int(_is_time_method(target))
        return int(target.name in _reads_ahead_of_loop(reader) or (_is_backward(target) and not _is_backward(reader)))

    names = dict.fromkeys(required)
    phases = layer_numbers(
        {
            name: [
                (target, distance(attributes[name], attributes[target])) for target in graph[name] if target in names
            ]
            for name in names
        }
    )
    if phases is None:
        raise ValueError(_phase_cycle_message(attributes, graph, names))
    return phases


def _phase_cycle_message(attributes: Mapping[str, AttributeInfo], graph: Graph, required: Collection[str]) -> str:
    """앞의 층에 있어야 하는 속성이 자기를 읽는 메서드를 기다리는 쌍을 적습니다."""
    pairs = [
        f"{name} ← {target}"
        for name in sorted(required)
        if _is_time_method(attributes[name])
        for target in _reads_ahead_of_loop(attributes[name])
        if target in required and reaches(graph, target, name)
    ]
    if not pairs:
        return "Cannot order the computation layers: a property and a time method wait for each other."
    return (
        "Cannot order the computation layers: a time method reads a time the loop may not have passed yet, so the "
        f"target that must be filled in an earlier layer waits for that time method: {listed(pairs, limit=5)}. "
        "Write the index in a form that shows its direction, such as `t - 1`, or guard the read with a t range "
        "such as `if t >= 12:`."
    )


# =============================================================================
# 같은 시점을 읽을 수 있는 읽기
# =============================================================================


def same_step_reads(attributes: Mapping[str, AttributeInfo], readers: Graph) -> list[SameStepRead]:
    """`X(int(self.K))` 처럼 `t` 와 같을 수 있는 시점에서 읽는 호출마다, 읽는 속성을 먼저 계산하도록 순서를 정합니다.

    `readers` 는 같은 시점에서 읽는 의존을 뒤집은 그래프입니다. 순환이 생기는 읽기에는 순서를 정할 수
    없습니다(`ordered=False`). 이름 순서로 처리하므로 결과는 언제나 같습니다. 계산하는 방향이 다른 두 메서드는 루프가
    다르므로 순서가 필요 없습니다.
    """
    later = {name: set(found) for name, found in readers.items()}
    reads: list[SameStepRead] = []
    for name, info in sorted(attributes.items()):
        for read in info.same_step_reads:
            target = attributes[read.target]
            if not _is_time_method(target) or _is_backward(target) != _is_backward(info):
                continue
            ordered = not reaches(later, name, read.target)
            if ordered:
                later[read.target].add(name)
            reads.append(SameStepRead(name, *read, ordered))
    return reads
