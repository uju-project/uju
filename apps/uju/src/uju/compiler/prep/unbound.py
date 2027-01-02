"""값을 대입하지 않은 채 읽을 수 있는 지역 이름을 찾습니다.

파이썬은 그런 이름을 읽으면 `UnboundLocalError` 를 냅니다. C 는 오류 없이 처음 값을 읽으므로, 준비 프로그램은 이
이름들만 대입했는지 기록하고 읽을 때 확인합니다.
"""

from __future__ import annotations

from collections.abc import Iterable

from ...ir import nodes as ir

#: 반드시 대입한 이름입니다. `None` 은 실행이 거기에 이르지 않는다는 뜻입니다.
Bound = frozenset[str] | None


def possibly_unbound(code: ir.Code) -> frozenset[str]:
    """대입하지 않은 채 읽을 수 있는 지역 이름입니다."""
    given = code.parameters if isinstance(code, ir.Function) else ("t",) if code.is_time_method else ()
    scan = _Scan()
    scan.block(code.body, frozenset(given))
    return frozenset(scan.risky)


def assigned_in_try(code: ir.Code) -> frozenset[str]:
    """`try` 의 본문이 대입하는 지역 이름입니다. C 에서는 `volatile` 이어야 실패하고 돌아온 뒤에도 값이 남습니다."""
    tries = [node for node in ir.walk(code.body) if isinstance(node, ir.Try)]
    return frozenset(name for node in tries for name in ir.assigned_names(node.body))


class _Scan:
    """본문을 실행 순서대로 훑으며 반드시 대입한 이름을 좇습니다."""

    def __init__(self) -> None:
        self.risky: set[str] = set()

    def block(self, body: Iterable[ir.Node], bound: Bound) -> Bound:
        for statement in body:
            if bound is None:
                return None
            bound = self._statement(statement, bound)
        return bound

    def _statement(self, node: ir.Node, bound: frozenset[str]) -> Bound:
        match node:
            case ir.Assign(target=target, value=value):
                self._read(value, bound)
                return self._assign(target, bound)
            case ir.AugAssign(target=target, value=value):
                self._read(target, bound)
                self._read(value, bound)
                return self._assign(target, bound)
            case ir.If(test=test, body=body, orelse=orelse):
                self._read(test, bound)
                return _either(self.block(body, bound), self.block(orelse, bound))
            case ir.Try(body=body, handler=handler):
                return _either(self.block(body, bound), self.block(handler, bound))
            case ir.Guarded(body=body):
                return self.block(body, bound)
            case ir.ForRange(var=name, start=start, stop=stop, step=step, body=body):
                for part in (start, stop, step):
                    self._read(part, bound)
                self.block(body, bound | {name})
            case ir.While(test=test, body=body):
                self._read(test, bound)
                self.block(body, bound)
            case ir.Return():
                self._read(node, bound)
                return None
            case ir.Fail() | ir.Break():
                return None
            case _:
                self._read(node, bound)
        # 루프의 본문은 한 번도 실행하지 않을 수 있습니다.
        return bound

    def _assign(self, target: ir.Node, bound: frozenset[str]) -> frozenset[str]:
        if isinstance(target, ir.Local):
            return bound | {target.name}
        self._read(target, bound)
        return bound

    def _read(self, node: ir.Node, bound: frozenset[str]) -> None:
        parts = ir.walk(node)
        bound |= {part.var for part in parts if isinstance(part, ir.Gather)}
        self.risky.update(part.name for part in parts if isinstance(part, ir.Local) and part.name not in bound)


def _either(left: Bound, right: Bound) -> Bound:
    """두 갈래 가운데 하나를 실행한 뒤입니다."""
    if left is None or right is None:
        return right if left is None else left
    return left & right
