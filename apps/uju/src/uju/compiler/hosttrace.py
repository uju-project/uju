"""레인 정의 안에서 호스트가 계산하는 식입니다.

레인 정의에도 모든 시나리오에서 값이 같은 식이 있습니다. 문자로 표 이름을 만드는 식, 루프 변수나 시점으로 표를 읽는 식이
그렇습니다. 이런 식은 C 로 옮길 수 없으므로 호스트가 계약마다 값을 계산해 넘깁니다.

호스트가 값을 넘기는 식을 호스트 식이라고 합니다. C 로 옮길 수 없는 식(:func:`~uju.compiler.hostforms.needs_host`)이고,
그것이 조건식이나 `and`, `or` 안에 있으면 그 전체입니다. 호스트 식은 레인 값을 읽지 않아야 하고, 실행 여부도 레인마다
같아야 합니다. 그러면 호스트 식을 실행하는 횟수와 순서, 그때의 값이 모든 시나리오에서 같습니다.

호스트는 본문에서 호스트 식의 값과 실행 횟수를 정하는 문장만 남긴 코드(:attr:`HostTrace.body`)를 해석기로 실행하고, 값을
실행한 순서대로 적습니다. 시간 메서드는 시점마다 실행합니다. C 함수는 호스트 식을 만날 때마다 적힌 값을 차례로 읽습니다.
"""

from __future__ import annotations

import contextlib
import dataclasses
from collections.abc import Iterable, Iterator
from typing import Any

from ..ir import nodes as ir
from ..ir.infer import TypeInference
from .hostforms import needs_host, without_messages
from .lanefacts import LaneFacts
from .layout import INFERRED_KINDS

_STATEMENTS = (
    ir.Assign,
    ir.AugAssign,
    ir.If,
    ir.ForRange,
    ir.While,
    ir.Break,
    ir.Return,
    ir.Effect,
    ir.Try,
    ir.Fail,
    ir.Guarded,
)


@dataclasses.dataclass(frozen=True)
class HostTrace:
    """레인 정의 하나의 호스트 식과, 호스트가 실행할 코드입니다."""

    name: str
    is_time_method: bool
    #: 호스트 식마다, 본문을 `ir.walk` 로 훑는 순서에서의 위치입니다.
    sites: tuple[int, ...]
    #: 호스트 식마다의 값의 종류(`f`, `i`, `b`, `s`)입니다.
    kinds: tuple[str, ...]
    #: 호스트가 실행할 본문입니다. 호스트 식이 있던 곳에서 :func:`record` 를 부릅니다.
    body: tuple[ir.Node, ...]
    #: `body` 가 읽는 정의의 이름입니다. 준비 프로그램이 이 순서로 정의를 담으므로 이름순으로 둡니다.
    reads: tuple[str, ...]

    def definition(self, original: ir.Definition) -> ir.Definition:
        """본문을 `body` 로 바꾼 정의입니다."""
        return dataclasses.replace(original, name=f"{original.name}·trace", body=self.body)


# =============================================================================
# 값 적기
# =============================================================================

#: 지금 실행하는 코드가 (호스트 식의 번호, 값)을 적는 목록입니다.
_recorded: list[tuple[int, Any]] | None = None


def record(site: int, value: Any) -> Any:
    """호스트 식의 값을 적고 그대로 반환합니다."""
    if _recorded is not None:
        _recorded.append((site, value))
    return value


@contextlib.contextmanager
def recording() -> Iterator[list[tuple[int, Any]]]:
    """안에서 :func:`record` 가 적은 (호스트 식의 번호, 값)을 모읍니다."""
    global _recorded
    outer, _recorded = _recorded, []
    try:
        yield _recorded
    finally:
        _recorded = outer


# =============================================================================
# 호스트 식 찾기
# =============================================================================


def has_host_expression(definition: ir.Definition, inference: TypeInference) -> bool:
    return any(needs_host(node, inference) for node in without_messages(definition.body))


def host_trace(
    definition: ir.Definition, inference: TypeInference, facts: LaneFacts
) -> tuple[HostTrace | None, list[str]]:
    """레인 정의의 :class:`HostTrace` 와, 호스트가 계산할 수 없는 이유입니다. 이유가 있으면 앞의 것은 `None` 입니다."""
    parents = {id(child): node for node in ir.walk(definition.body) for child in ir.children(node)}
    order = {id(node): position for position, node in enumerate(ir.walk(definition.body))}
    found = {
        id(site): site
        for node in without_messages(definition.body)
        if needs_host(node, inference)
        for site in [_outermost(node, parents, inference)]
    }
    sites = sorted(found.values(), key=lambda site: order[id(site)])
    kinds = [INFERRED_KINDS.get(inference.type_of(site).kind) for site in sites]
    problems = []
    for site, kind in zip(sites, kinds, strict=True):
        problem = _site_problem(site, parents, facts)
        if problem is None and kind is None:
            problem = f"has a value that is not a scalar ({inference.type_of(site).kind})"
        if problem is not None:
            problems.append(f"the host expression on line {site.line} {problem}")
    if problems:
        return None, problems
    slicer = _Slicer({id(site): number for number, site in enumerate(sites)}, facts)
    try:
        body = slicer.run(definition.body)
    except _NotSliceableError as error:
        return None, [str(error)]
    trace = HostTrace(
        name=definition.name,
        is_time_method=definition.is_time_method,
        sites=tuple(order[id(site)] for site in sites),
        kinds=tuple(kind for kind in kinds if kind is not None),
        body=body,
        reads=tuple(sorted(slicer.reads)),
    )
    return trace, []


def _outermost(node: ir.Node, parents: dict[int, ir.Node], inference: TypeInference) -> ir.Node:
    """`node` 를 담은 호스트 식입니다. 안의 식을 건너뛸 수 있는 가장 바깥의 식이나 C 로 옮길 수 없는 식입니다."""
    site = node
    outer = parents.get(id(node))
    while outer is not None and not isinstance(outer, _STATEMENTS):
        if _skips(outer) or needs_host(outer, inference):
            site = outer
        outer = parents.get(id(outer))
    return site


def _skips(node: ir.Node) -> bool:
    """안의 식을 계산하지 않고 넘어갈 수 있는 식인지 확인합니다. `any` 와 `all` 은 답이 나오면 멈춥니다."""
    if isinstance(node, ir.Gather):
        return node.function in ("builtins.any", "builtins.all")
    return isinstance(node, ir.Choose | ir.Logic)


def _site_problem(site: ir.Node, parents: dict[int, ir.Node], facts: LaneFacts) -> str | None:
    """호스트가 이 식의 값을 넘길 수 없는 이유입니다."""
    if facts.lane(site):
        return "reads a lane value"
    around = []
    outer = parents.get(id(site))
    while outer is not None:
        around.append(outer)
        outer = parents.get(id(outer))
    statement = next(node for node in around if isinstance(node, _STATEMENTS))
    if id(statement) in facts.divergent:
        return "is under a lane condition (or after an exit that differs per lane)"
    if any(isinstance(node, ir.Try) for node in around):
        return "is inside a try"
    gathers = [node for node in around if isinstance(node, ir.Gather)]
    if any(id(node) in facts.masked_loops or facts.lane(node.test) for node in gathers):
        return "is inside a sum(…) that covers a different range per lane"
    if isinstance(statement, ir.Effect) and statement.call is site:
        return "is a call whose value is discarded, and the host cannot stand in for its effect"
    if isinstance(statement, ir.While) and id(statement) in facts.masked_loops:
        return "is in the condition of a while that ends per lane"
    return None


# =============================================================================
# 호스트가 실행할 코드
# =============================================================================


class _NotSliceableError(Exception):
    """본문에서 필요한 문장만 남길 수 없습니다."""


class _Slicer:
    """본문에서 호스트 식의 값과 실행 횟수를 정하는 문장만 남깁니다.

    남기는 것은 네 가지입니다. 호스트 식이 있는 문장(대입하는 이름이 필요 없으면 호스트 식만 남깁니다), 필요한 지역
    이름에 쓰는 문장, 이것들을 감싼 `if`, `for`, `while`, 그리고 모든 레인이 함께 실행하는 `return`, `raise`, `break`
    입니다. 필요한 지역 이름은 남긴 문장이 읽는 이름입니다. 남긴 문장이 늘면 필요한 이름도 늘므로 더 늘지 않을 때까지
    본문을 다시 봅니다.

    남긴 문장은 원래 본문에서와 같은 순서와 같은 값으로 실행됩니다. 그래서 예외도 같은 곳에서 납니다. 반환값은 쓰지
    않습니다.
    """

    def __init__(self, sites: dict[int, int], facts: LaneFacts) -> None:
        #: 호스트 식(노드의 `id`)의 번호입니다.
        self._sites = sites
        self._facts = facts
        self._needed: set[str] = set()
        #: 남긴 문장이 읽는 정의입니다.
        self.reads: set[str] = set()

    def run(self, body: tuple[ir.Node, ...]) -> tuple[ir.Node, ...]:
        while True:
            before = len(self._needed)
            kept = self._block(body, keep_breaks=False)
            if len(self._needed) == before:
                return kept

    def _block(self, body: Iterable[ir.Node], *, keep_breaks: bool) -> tuple[ir.Node, ...]:
        return tuple(kept for statement in body for kept in self._statement(statement, keep_breaks))

    def _statement(self, node: ir.Node, keep_breaks: bool) -> list[ir.Node]:
        """문장에서 남기는 것입니다. `keep_breaks` 는 문장을 감싼 루프를 남기는지입니다."""
        if id(node) in self._facts.divergent:
            return []
        match node:
            case ir.Assign(target=target) | ir.AugAssign(target=target):
                return self._write(node, target, (target, node.value), node.value)
            case ir.Effect(call=ir.Call(args=(target, *values)) as call):
                return self._write(node, target, (call,), *values)
            case ir.Effect(call=call):
                return self._sites_only(call)
            case ir.Return(line=line, value=value):
                return [*self._sites_only(value), ir.Return(line, None)]
            case ir.Fail(line=line, error=error):
                return [ir.Fail(line, error, None)]
            case ir.Break():
                return [node] if keep_breaks else []
            case ir.If(test=test):
                body = self._block(node.body, keep_breaks=keep_breaks)
                orelse = self._block(node.orelse, keep_breaks=keep_breaks)
                if not body and not orelse:
                    return self._sites_only(test)
                self._need(test)
                return [ir.If(node.line, self._recorded(test), body, orelse)]
            case ir.ForRange(start=start, stop=stop, step=step):
                if not self._block(node.body, keep_breaks=False) and node.var not in self._needed:
                    return self._sites_only(start, stop, step)
                self._need(start, stop, step)
                bounds = (self._recorded(part) for part in (start, stop, step))
                return [ir.ForRange(node.line, node.var, *bounds, self._block(node.body, keep_breaks=True))]
            case ir.While(test=test):
                if not self._block(node.body, keep_breaks=False) and not self._sites_in(test):
                    return []
                self._need(test)
                return [ir.While(node.line, self._recorded(test), self._block(node.body, keep_breaks=True))]
            case ir.Guarded(line=line, context=context):
                body = self._block(node.body, keep_breaks=keep_breaks)
                return [ir.Guarded(line, context, body)] if body else []
            case ir.Try():
                if self._block((*node.body, *node.handler), keep_breaks=keep_breaks):
                    raise _NotSliceableError(
                        f"a host expression depends on a value set inside the try on line {node.line}"
                    )
                return []
        raise _NotSliceableError(
            f"the host cannot run the statement on line {node.line} ({type(node).__name__}) for a host expression"
        )

    def _write(self, node: ir.Node, target: ir.Node, parts: tuple[ir.Node, ...], *values: ir.Node) -> list[ir.Node]:
        """값을 쓰는 문장입니다. 레인 값을 쓰는 문장은 호스트 식의 값을 바꾸지 않으므로 남기지 않습니다."""
        base = ir.base_of(target)
        items = target.items if isinstance(target, ir.Index) else ()
        needed = isinstance(base, ir.Local) and base.name in self._needed
        if not needed or self._facts.any_lane((*items, *values)):
            return self._sites_only(*parts)
        self._need(*parts)
        return [self._recorded(node)]

    def _need(self, *nodes: ir.Node) -> None:
        """식이 읽는 지역 이름과 정의를 적습니다."""
        for part in ir.walk(nodes):
            if isinstance(part, ir.Local):
                self._needed.add(part.name)
            elif isinstance(part, ir.ModelRead):
                self.reads.add(part.name)

    def _sites_only(self, *nodes: ir.Node | None) -> list[ir.Node]:
        """식에서 호스트 식만 계산하는 문장입니다."""
        kept: list[ir.Node] = []
        for site in self._sites_in(*nodes, gathers=True):
            if id(site) in self._sites:
                self._need(site)
                kept.append(ir.Effect(site.line, self._record_call(site)))
            else:
                assert isinstance(site, ir.Gather)
                kept += self._sites_of_each(site)
        return kept

    def _sites_of_each(self, node: ir.Gather) -> list[ir.Node]:
        """범위를 돌며 모은 값에서 호스트 식만 계산하는 루프입니다. `default` 는 파이썬처럼 루프보다 먼저 한 번 계산합니다."""
        default = self._sites_only(node.default)
        body = self._sites_only(node.value)
        if node.test is not None and body:
            self._need(node.test)
            body = [ir.If(node.line, self._recorded(node.test), tuple(body), ())]
        elif node.test is not None:
            body = self._sites_only(node.test)
        self._need(node.start, node.stop, node.step)
        bounds = (self._recorded(part) for part in (node.start, node.stop, node.step))
        return [*default, ir.ForRange(node.line, node.var, *bounds, tuple(body))]

    def _sites_in(self, *nodes: ir.Node | None, gathers: bool = False) -> list[ir.Node]:
        """식 안의 호스트 식입니다. `gathers` 이면, 호스트 식을 되풀이해 계산하는 :class:`~uju.ir.nodes.Gather` 는 그것을 통째로
        넣습니다.
        """
        found: list[ir.Node] = []
        stack = [node for node in reversed(nodes) if node is not None]
        while stack:
            node = stack.pop()
            repeats = gathers and isinstance(node, ir.Gather) and bool(self._sites_in(node.test, node.value))
            if repeats or id(node) in self._sites:
                found.append(node)
            else:
                stack.extend(reversed(ir.children(node)))
        return found

    def _record_call(self, site: ir.Node) -> ir.Call:
        number = ir.Const(site.line, self._sites[id(site)])
        return ir.Call(site.line, "uju.trace", (number, site), (), record)

    def _recorded(self, node: Any) -> Any:
        """호스트 식을 :func:`record` 호출로 바꾼 노드입니다. 호스트 식이 없으면 노드를 그대로 반환합니다."""
        if isinstance(node, tuple):
            items = tuple(self._recorded(item) for item in node)
            return node if all(new is old for new, old in zip(items, node, strict=True)) else items
        if not isinstance(node, ir.Node):
            return node
        if id(node) in self._sites:
            return self._record_call(node)
        fields = {field.name: getattr(node, field.name) for field in dataclasses.fields(node)}
        changed = {name: new for name, old in fields.items() if (new := self._recorded(old)) is not old}
        return dataclasses.replace(node, **changed) if changed else node
