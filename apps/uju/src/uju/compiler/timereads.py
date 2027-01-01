"""시간 메서드를 어느 시점에서 읽는지 IR 에서 찾습니다."""

from __future__ import annotations

import dataclasses

from ..ir import nodes as ir
from ..ir.model import ProductView
from ..ir.timeoffsets import TimeOffsets
from ..linear import Bound


@dataclasses.dataclass(frozen=True)
class TimeRead:
    """시간 메서드를 읽는 곳 하나입니다."""

    #: 읽는 정의와 읽히는 정의입니다.
    reader: str
    target: str
    node: ir.ModelRead
    #: `읽는 시점 - t` 의 최솟값과 최댓값입니다.
    low: Bound
    high: Bound
    #: 읽기를 감싼 `if` 가 보장하는 `t` 의 하한입니다.
    min_t: int = 0

    @property
    def same_step(self) -> bool:
        """`t` 시점을 읽을 수 있는지입니다."""
        return self.low <= 0 <= self.high

    @property
    def uses_t(self) -> bool:
        """시점을 `t` 로 정하는지입니다."""
        index = self.node.index
        return index is not None and any(isinstance(node, ir.Local) and node.name == "t" for node in ir.walk(index))


def time_reads(definition: ir.Definition, view: ProductView) -> list[TimeRead]:
    """정의가 시간 메서드를 읽는 곳을 본문의 순서대로 찾습니다. 시점 없이 읽는 곳은 뺍니다."""
    offsets = TimeOffsets(definition)
    found: list[TimeRead] = []
    stack = [(node, 0) for node in reversed(definition.body)]
    while stack:
        node, min_t = stack.pop()
        match node:
            case ir.If(test=test, body=body, orelse=orelse) if definition.is_time_method:
                body_min, orelse_min = _branch_floors(test, min_t)
                inner = [(test, min_t), *((part, body_min) for part in body), *((part, orelse_min) for part in orelse)]
            case _:
                inner = [(part, min_t) for part in ir.children(node)]
        stack.extend(reversed(inner))
        if not isinstance(node, ir.ModelRead) or node.index is None:
            continue
        target = view.definitions.get(node.name)
        if target is not None and target.is_time_method:
            low, high = offsets.relation(node.index)
            found.append(TimeRead(definition.name, node.name, node, low, high, min_t))
    return found


def _branch_floors(test: ir.Node, floor: int) -> tuple[int, int]:
    """`t` 를 정수와 비교하는 조건이 참일 때와 거짓일 때 `t` 의 하한입니다."""
    match test:
        case ir.Compare(op=op, left=ir.Local(name="t"), right=ir.Const(value=int() as value)):
            pass
        case _:
            return floor, floor
    if_true, if_false = {
        "==": (value, 0),
        "!=": (0, value),
        ">": (value + 1, 0),
        ">=": (value, 0),
        "<": (0, value),
        "<=": (0, value + 1),
    }[op]
    return max(floor, if_true), max(floor, if_false)
