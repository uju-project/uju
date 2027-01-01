"""시간 메서드의 값을 몇 시점만 남길지 정합니다.

같은 루프에서만, 정해진 달 수 안의 앞 시점만 읽는 시간 메서드는 그만큼의 시점만 남깁니다. 남기는 시점 수를 보존 창이라고
합니다. 그 밖의 시간 메서드와 기록 변수는 시간 축 전체를 남깁니다.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Collection, Mapping

from ..ir import nodes as ir
from .schedule import Loop
from .timereads import TimeRead

#: `if t >= 9999:` 처럼 시간 축이 닿지 않는 `t` 를 요구하는 조건 안의 읽기는 보존 창을 정할 때 세지 않습니다. `t` 의
#: 하한이 이 값 이상이면 그런 읽기로 봅니다. 시간 축이 그 하한보다 길면 커널이 계산하지
#: 않습니다(`uju.compiler.kernel.artifact`).
UNREACHABLE_T = 9000


def retention_windows(
    reads: Mapping[str, list[TimeRead]], home: Mapping[str, Loop], outputs: Collection[str], carries: Mapping[str, int]
) -> dict[str, int]:
    """시간 메서드마다의 보존 창입니다. 시간 축 전체를 남기는 메서드는 없습니다. 창은 2 의 거듭제곱입니다.

    `carries` 는 제자리 이월이 읽는 노드의 `id` 입니다(:func:`inplace_carry`). 이월은 값을 옮기지 않으므로 세지
    않습니다.
    """
    readers: defaultdict[str, list[TimeRead]] = defaultdict(list)
    for name, found in reads.items():
        for read in found:
            if read.min_t < UNREACHABLE_T and id(read.node) != carries.get(name):
                readers[read.target].append(read)
    windows: dict[str, int] = {}
    for name, loop in home.items():
        if name in outputs or any(home.get(read.reader) is not loop for read in readers[name]):
            continue
        # 루프가 지나온 쪽으로 얼마나 떨어진 시점을 읽는지입니다. 음수면 아직 지나지 않은 시점입니다.
        spans = [(-read.high, -read.low) if loop.forward else (read.low, read.high) for read in readers[name]]
        nearest = min((near for near, _ in spans), default=0)
        farthest = max((far for _, far in spans), default=0)
        if nearest >= 0 and math.isfinite(farthest):
            windows[name] = 1 << math.floor(farthest).bit_length()
    return windows


def inplace_carry(definition: ir.Definition) -> ir.ModelRead | None:
    """앞 시점의 Record 를 옮기지 않고 그대로 이어 쓸 수 있으면, 그것을 읽는 식입니다.

    `rec = return_value(…)` 의 바로 다음 문장이 `carry_into(rec, self.<이 정의>(t - 1))` 이면 됩니다. 이 문장은 `rec` 를
    읽지 않는 `if` 안에 혼자 있어도 됩니다. 보존 창이 1 이면 앞 시점의 값과 이번 시점의 값을 같은 곳에 쓰므로, 값을
    옮기지 않아도 이미 그 자리에 있습니다. 창이 1 인지는 다른 읽기가 정합니다.
    """
    body = definition.body
    start = next(
        (
            position
            for position, statement in enumerate(body)
            if isinstance(statement, ir.Assign)
            and isinstance(statement.target, ir.Local)
            and isinstance(statement.value, ir.ReturnSlot)
        ),
        None,
    )
    if start is None or not definition.is_time_method or ir.has_return(body[:start]):
        return None
    record = body[start].target.name
    match body[start + 1 : start + 2]:
        case (ir.If(test=test, body=(statement,), orelse=()),):
            if any(isinstance(node, ir.Local) and node.name == record for node in ir.walk(test)):
                return None
        case (statement,):
            pass
        case _:
            return None
    match statement:
        case ir.Effect(call=ir.Call(function="uju.carry_into", args=(ir.Local(name=target), ir.ModelRead() as read))):
            previous = read.name == definition.name and read.form is ir.IndexForm.SHIFT and read.offset == -1
            if target == record and previous and ir.assigned_names(body).count(record) == 1:
                return read
    return None
