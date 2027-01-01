"""정의가 서로 읽는 관계, 시간 메서드를 계산하는 방향, 계약과 시나리오에 따라 값이 다른 정의를 구합니다.

상품 하나의 정의(:class:`uju.ir.model.ProductView`)에서 모델 읽기(:class:`uju.ir.nodes.ModelRead`)를 두 가지로 나눕니다.
강한 의존은 같은 시점에 먼저 계산해야 하는 것이고, 약한 의존은 다른 시점에서 읽거나 시점을 알 수 없는 것입니다.

| 읽기 | 프로퍼티 안 | 시간 메서드 안 |
| :--- | :--- | :--- |
| `self.X` | 강한 의존 | 강한 의존 |
| `self.X()` | 강한 의존 | 약한 의존 |
| `self.X(t)` | 없음 | 강한 의존 |
| `self.X(시점)` | 약한 의존 | 약한 의존 |

분석기(`uju.analysis`)도 모델 소스의 AST 에서 같은 것을 구합니다. 컴파일러는 분석기를 쓰지 않으며, 두 결과가 같은지는
테스트로 확인합니다.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Mapping

from ..graphs import collect_closure, dependencies_first, reverse_graph
from ..timeaxis import Direction
from . import nodes as ir
from .model import ProductView
from .timeoffsets import TimeOffsets
from .vocabulary import INPUT_METHODS, POLICY, RUN_SCALARS, SCENARIO


@dataclasses.dataclass
class Dependencies:
    """정의 하나가 읽는 정의와 계산하는 방향입니다."""

    is_time_method: bool
    strong: set[str] = dataclasses.field(default_factory=set)
    weak: set[str] = dataclasses.field(default_factory=set)
    direction: Direction = Direction.NONE
    #: 자기 앞 시점을 읽습니다. 앞 시점부터 계산해야 합니다.
    reads_own_past: bool = False
    #: 본문이 직접 읽는 입력이 무엇에 따라 다른지입니다(:data:`uju.ir.vocabulary.POLICY`,
    #: :data:`~uju.ir.vocabulary.SCENARIO`).
    varies_by: set[str] = dataclasses.field(default_factory=set)
    policy_dependent: bool = False
    scenario_dependent: bool = False

    @property
    def reads(self) -> set[str]:
        return self.strong | self.weak


def model_dependencies(view: ProductView) -> dict[str, Dependencies]:
    """상품 하나의 정의마다 :class:`Dependencies` 를 구합니다."""
    graph = {name: _definition_dependencies(definition, view) for name, definition in view.definitions.items()}
    # 거꾸로 계산하는 정의를 같은 시점에서 읽으면 함께 거꾸로 계산합니다. 자기 앞 시점을 읽는 정의는 그럴 수 없습니다.
    same_step = {
        name: info.strong if info.is_time_method and not info.reads_own_past else () for name, info in graph.items()
    }
    backward = [name for name, info in graph.items() if info.direction is Direction.BACKWARD]
    for name in collect_closure(reverse_graph(same_step), backward):
        graph[name].direction = Direction.BACKWARD

    readers = reverse_graph({name: info.reads for name, info in graph.items()})
    for name in collect_closure(readers, [name for name, info in graph.items() if POLICY in info.varies_by]):
        graph[name].policy_dependent = True
    for name in collect_closure(readers, [name for name, info in graph.items() if SCENARIO in info.varies_by]):
        graph[name].scenario_dependent = True
    return graph


def closure(graph: Mapping[str, Dependencies], names: Iterable[str]) -> list[str]:
    """`names` 와, 그것을 계산하는 데 필요한 정의입니다. 읽히는 정의가 앞에 옵니다."""
    names = list(names)
    for name in names:
        if name not in graph:
            raise KeyError(f"Attribute to analyze not found: {name}")
    return dependencies_first({name: info.reads for name, info in graph.items()}, names)


def _definition_dependencies(definition: ir.Definition, view: ProductView) -> Dependencies:
    """정의 하나의 본문만 보고 구합니다. 계약과 시나리오에 따라 다른지는 부르는 쪽이 그래프를 따라 정합니다."""
    found = Dependencies(definition.is_time_method)
    offsets = TimeOffsets(definition)
    reads_time = reads_ahead = False
    for node in ir.walk(definition.body):
        match node:
            case ir.InputRead():
                found.varies_by |= INPUT_METHODS[node.method].varies_by
                continue
            case ir.RunScalar():
                found.varies_by |= RUN_SCALARS[node.name].varies_by
                continue
            case ir.ModelRead() if node.name in view.definitions:
                pass
            case _:
                continue
        if not node.called:
            found.strong.add(node.name)
        elif not definition.is_time_method:
            (found.strong if node.index is None else found.weak).add(node.name)
        elif node.form is ir.IndexForm.T:
            found.strong.add(node.name)
            reads_time = True
        else:
            found.weak.add(node.name)
            if node.form is ir.IndexForm.FIXED:
                continue
            reads_time = True
            if node.index is None:
                continue
            reads_ahead = reads_ahead or _adds_to_t(node.index)
            if node.name == definition.name:
                low, _ = offsets.relation(node.index)
                found.reads_own_past = found.reads_own_past or low <= 0
                reads_ahead = reads_ahead or low >= 1
    if reads_time:
        # 자기 앞 시점을 읽으면 앞 시점부터 계산해야 합니다. 그때 다른 정의의 뒤 시점은 그 정의를 먼저 계산해서
        # 읽습니다.
        backward = reads_ahead and not found.reads_own_past
        found.direction = Direction.BACKWARD if backward else Direction.FORWARD
    return found


def _adds_to_t(index: ir.Node) -> bool:
    """`t + …` 를 적은 식인지 봅니다. `int(t + 1)` 처럼 다른 식 안에 있어도 됩니다."""
    return any(
        isinstance(node, ir.Binary) and node.op == "+" and (_is_t(node.left) or _is_t(node.right))
        for node in ir.walk(index)
    )


def _is_t(node: ir.Node) -> bool:
    return isinstance(node, ir.Local) and node.name == "t"
