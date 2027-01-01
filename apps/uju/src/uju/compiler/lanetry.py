"""레인 정의의 `try` 를 C 로 옮길 수 있는지 봅니다.

커널에서 `try` 의 본문이 실패하면 모든 레인이 처리 블록으로 갑니다. 그래서 본문은 모든 레인에서 똑같이 성공하거나
실패해야 합니다.
"""

from __future__ import annotations

from collections.abc import Iterator

from ..ir import nodes as ir
from ..ir.vocabulary import FUNCTIONS
from .lanefacts import LaneFacts

#: 피연산자가 레인 값이어도 실패하지 않는 식입니다.
_SAFE = (ir.Local, ir.Const, ir.Global, ir.Field, ir.Compare, ir.Logic, ir.Choose, ir.Unary)
_SAFE_OPERATORS = frozenset("+-*/")
_SAFE_FUNCTIONS = frozenset(
    {
        "uju.stats.random_uniform",
        *("builtins.float", "builtins.abs", "builtins.min", "builtins.max"),
        *("math.fabs", "math.copysign", "math.isnan", "math.isinf", "math.isfinite"),
    }
)
#: 스스로 실패하지 않는 문장입니다. 문장 안의 식은 따로 봅니다.
_SAFE_STATEMENTS = (ir.If, ir.Assign, ir.Return, ir.Effect)


def try_problems(definition: ir.Definition, facts: LaneFacts) -> list[str]:
    """레인 정의의 `try` 가운데 C 로 옮길 수 없는 것과 그 이유입니다."""
    return [
        problem
        for node in ir.walk(definition.body)
        if isinstance(node, ir.Try)
        for problem in _problems(node, definition, facts)
    ]


def _problems(node: ir.Try, definition: ir.Definition, facts: LaneFacts) -> Iterator[str]:
    where = f"the try on line {node.line}"
    if id(node) in facts.divergent:
        yield f"{where} is under a lane condition (or after an exit that differs per lane)"
        return
    inside = ir.walk(node.body)
    # 실패하면 `longjmp` 로 본문을 나갑니다. 그 뒤에 본문이 대입한 이름의 값은 정해져 있지 않습니다.
    read_inside = {id(part) for part in inside}
    read_outside = {
        part.name for part in ir.walk(definition.body) if isinstance(part, ir.Local) and id(part) not in read_inside
    }
    if leaked := sorted(read_outside.intersection(ir.assigned_names(node.body))):
        yield f"a name assigned in the body of {where} is read outside the body: {', '.join(leaked)}"
    for part in inside:
        if isinstance(part, ir.ForRange | ir.While | ir.Break | ir.Try | ir.Fail):
            yield f"the body of {where} has a {type(part).__name__}"
            return
        if facts.lane(part) and not _never_fails(part, facts):
            yield f"the {type(part).__name__} on line {part.line} in the body of {where} can fail per lane"
            return


def _never_fails(node: ir.Node, facts: LaneFacts) -> bool:
    """레인 값인 식이 어느 레인에서도 실패하지 않는지입니다."""
    match node:
        case ir.ModelRead(index=index):
            return not facts.lane(index)
        case ir.Index(items=items):
            return not facts.any_lane(items)
        case ir.Binary(op=op) | ir.AugAssign(op=op):
            return op in _SAFE_OPERATORS
        case ir.Call(function="uju.at", args=(_, *items)):
            return not facts.any_lane(items)
        case ir.Call(function=function):
            return function in _SAFE_FUNCTIONS or FUNCTIONS[function].each
    return isinstance(node, _SAFE + _SAFE_STATEMENTS)
