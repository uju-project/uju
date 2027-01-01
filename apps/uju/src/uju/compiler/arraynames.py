"""지역 배열의 이름마다 저장소를 따로 둘지 정합니다.

파이썬의 대입은 배열을 복사하지 않습니다. `prev = cur` 뒤에는 두 이름이 한 배열을 가리킵니다. 커널은 이름을 포인터로
옮기고, `np.zeros` 하나가 만드는 배열의 저장소를 하나만 둡니다. 그래서 파이썬과 달라지는 곳이 생깁니다. 루프에서
`cur = np.zeros(3)` 을 다시 실행하면 `prev` 가 가리키는 배열까지 지워집니다.

이 모듈은 본문을 실행 순서대로 따라가며 그런 이름을 찾습니다. 찾은 이름은 저장소를 따로 두고, 대입할 때마다 배열을
복사합니다. 복사하면 다른 문제가 생깁니다. 두 이름이 한 배열을 가리킬 때 한쪽의 원소를 바꾸면 파이썬에서는 다른 쪽도
바뀌지만, 복사한 배열은 그대로입니다. 그런 코드는 옮기지 않습니다.

다른 정의의 배열을 가리키는 이름으로 원소를 바꾸는 코드도 옮기지 않습니다. 그 정의를 읽는 다른 정의의 값이 계산 순서에
따라 달라집니다.
"""

from __future__ import annotations

import dataclasses
import functools
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping

from ..ir import nodes as ir
from .lanefacts import LaneFacts

#: 반환값을 쓰는 곳과, 다른 정의나 입력의 배열을 나타내는 이름입니다.
_RETURN = "<return>"
_MODEL = "<model>"
#: 첫 인자의 원소를 그대로 가리키는 배열을 만드는 함수입니다.
_VIEW_FUNCTIONS = frozenset({"numpy.transpose", "numpy.reshape"})


class SharedArrayError(Exception):
    """다른 이름이나 다른 정의가 읽는 배열을 바꾸어, 포인터로도 복사로도 옮길 수 없습니다."""

    def __init__(self, names: Collection[str]) -> None:
        super().__init__(names)
        self.names = sorted(names)


def owning_names(
    definition: ir.Code,
    arrays: Collection[str],
    computed: Collection[str],
    facts: LaneFacts,
    given: Collection[str] = (),
) -> tuple[frozenset[str], Mapping[str, frozenset[object]]]:
    """저장소를 따로 두는 이름과, 이름마다 가리킬 수 있는 저장소입니다. 저장소가 겹치지 않는 이름은 적지 않을 수 있습니다.

    `arrays` 는 배열이나 Record 를 담는 지역 이름입니다. `computed` 는 식으로 계산한 배열을 담는 이름이고, 언제나
    저장소를 따로 둡니다. `given` 은 함수가 인자로 받는 배열의 이름입니다.
    """
    if not computed and not given and not _can_share(definition, arrays, facts):
        return frozenset(), {}
    owners = set(computed)
    while True:
        walk = _Walk(arrays, owners, facts)
        walk.body(definition.body, given)
        if walk.broken <= owners:
            break
        owners |= walk.broken
    if walk.broken:
        raise SharedArrayError(walk.broken)
    return frozenset(owners), {name: frozenset(places) for name, places in walk.places.items()}


def _can_share(definition: ir.Code, arrays: Collection[str], facts: LaneFacts) -> bool:
    """이름 둘이 한 배열을 가리키거나, 레인마다 다른 배열을 가리키거나, 다른 정의의 배열을 바꿀 수 있는지입니다. 대부분의
    정의는 아닙니다.
    """
    seen: set[str] = set()
    borrowed: set[str] = set()
    for node in ir.walk(definition.body) if arrays else ():
        match node:
            case ir.Assign(target=ir.Local(name=name), value=value) if name in arrays:
                sources = _sources(value)
                if name in seen or id(node) in facts.divergent or not sources.isdisjoint(arrays):
                    return True
                seen.add(name)
                if _MODEL in sources:
                    borrowed.add(name)
    return bool(borrowed) and not borrowed.isdisjoint(ir.changed_names(definition.body))


def _sources(value: ir.Node) -> frozenset[str]:
    """값이 가리키는 배열의 이름입니다. 새 배열을 만드는 식이면 비어 있습니다."""
    match value:
        case ir.Local(name=name):
            return frozenset((name,))
        case ir.Index(value=inner) | ir.Field(value=inner) | ir.Call(args=(inner, *_)) if _is_view(value):
            return _sources(inner)
        case ir.Choose(body=body, orelse=orelse):
            return _sources(body) | _sources(orelse)
        case ir.FunctionCall(function=function, args=args):
            return frozenset().union(*(_sources(args[position]) for position in _returned_arguments(function)))
        case ir.ReturnSlot():
            return frozenset((_RETURN,))
        case ir.ModelRead() | ir.InputRead() | ir.Global():
            return frozenset((_MODEL,))
    return frozenset()


@functools.lru_cache(maxsize=256)
def _returned_arguments(function: ir.Function) -> tuple[int, ...]:
    """함수가 받은 배열을 그대로 돌려줄 수 있는 매개변수의 위치입니다."""
    names = set().union(*map(_sources, function.returned))
    assigned = [
        (node.target.name, _sources(node.value))
        for node in ir.walk(function.body)
        if isinstance(node, ir.Assign) and isinstance(node.target, ir.Local)
    ]
    while found := {source for name, sources in assigned if name in names for source in sources} - names:
        names |= found
    return tuple(position for position, name in enumerate(function.parameters) if name in names)


def _is_view(value: ir.Node) -> bool:
    return not isinstance(value, ir.Call) or value.function in _VIEW_FUNCTIONS


@dataclasses.dataclass
class _State:
    """본문의 한 지점에서 이름들이 가리킬 수 있는 배열입니다."""

    #: 이름마다, 파이썬에서 같은 배열을 가리킬 수 있는 다른 이름입니다.
    linked: dict[str, frozenset[str]]
    #: 이름마다, 커널의 포인터가 가리킬 수 있는 저장소입니다.
    places: dict[str, frozenset[object]]
    #: 커널의 배열이 파이썬의 배열과 다를 수 있는 이름입니다.
    stale: frozenset[str] = frozenset()

    def copy(self) -> _State:
        return _State(dict(self.linked), dict(self.places), self.stale)

    def spoil(self, names: Iterable[str]) -> None:
        self.stale |= frozenset(names)

    def rebind(self, name: str, links: frozenset[str], places: frozenset[object]) -> None:
        """이름이 다른 배열을 가리키게 합니다."""
        for other in self.linked.get(name, ()):
            self.linked[other] -= {name}
        self.linked[name] = links
        for other in links:
            self.linked[other] = self.linked.get(other, frozenset()) | {name}
        self.places[name] = places
        self.stale -= {name}


def _merged(*states: _State | None) -> _State | None:
    """여러 갈래가 만나는 지점의 상태입니다. 도달하지 않는 갈래는 `None` 입니다."""
    reached = [state for state in states if state is not None]
    if not reached:
        return None
    result = reached[0].copy()
    for state in reached[1:]:
        for mine, other in ((result.linked, state.linked), (result.places, state.places)):
            for name, found in other.items():
                mine[name] = mine.get(name, frozenset()) | found
        result.spoil(state.stale)
    return result


class _Walk:
    """저장소를 따로 두는 이름을 `owners` 로 정했을 때, 파이썬과 다른 배열을 읽는 이름을 찾습니다."""

    def __init__(self, arrays: Collection[str], owners: Collection[str], facts: LaneFacts) -> None:
        self._arrays = arrays
        self._owners = owners
        self._facts = facts
        self.broken: set[str] = set()
        #: 이름마다, 본문의 어디에서든 가리킬 수 있는 저장소입니다.
        self.places: defaultdict[str, set[object]] = defaultdict(set)
        #: 바깥 루프부터, `break` 로 나간 지점의 상태입니다.
        self._exits: list[list[_State]] = []

    def body(self, body: tuple[ir.Node, ...], given: Collection[str]) -> None:
        start = _State({}, {name: frozenset((name,)) for name in (_RETURN, _MODEL)})
        for name in given:
            start.rebind(name, frozenset((_MODEL,)), frozenset((name if name in self._owners else _MODEL,)))
        end = self._block(body, start)
        if end is not None:
            self._use(_RETURN, end)

    def _block(self, body: tuple[ir.Node, ...], state: _State | None) -> _State | None:
        for node in body:
            if state is None:
                break
            state = self._statement(node, state)
        return state

    def _statement(self, node: ir.Node, state: _State) -> _State | None:
        match node:
            case ir.Assign(target=ir.Local(name=name), value=value):
                self._read(state, value)
                if name in self._arrays:
                    self._bind(state, name, value, node)
            case ir.Assign(target=target, value=value) | ir.AugAssign(target=target, value=value):
                self._read(state, target, value)
                self._change(state, target)
            case ir.Effect(call=ir.Call(args=(target, *_)) as call):
                self._read(state, call)
                self._change(state, target)
            case ir.If():
                return self._if(node, state)
            case ir.ForRange() | ir.While():
                return self._loop(node, state)
            case ir.Guarded(body=body):
                return self._block(body, state)
            case ir.Try(body=body, handler=handler):
                done = self._block(body, state.copy())
                return _merged(done, self._block(handler, _merged(state, done)))
            case ir.Return(value=value):
                if value is None or (isinstance(value, ir.Const) and value.value is None):
                    self._use(_RETURN, state)
                else:
                    self._read(state, value)
                return None
            case ir.Break():
                self._exits[-1].append(state)
                return None
            case ir.Fail():
                return None
        return state

    # ---- 읽기와 쓰기 -----------------------------------------------------------------------------

    def _read(self, state: _State, *nodes: ir.Node) -> None:
        for node in ir.walk(nodes):
            if isinstance(node, ir.Local):
                self._use(node.name, state)

    def _use(self, name: str, state: _State) -> None:
        if name in state.stale:
            self.broken.add(name)

    def _bind(self, state: _State, name: str, value: ir.Node, node: ir.Node) -> None:
        """`name = value` 입니다."""
        sources = frozenset(source for source in _sources(value) if source in state.places)
        links = sources.union(*(state.linked.get(source, ()) for source in sources)) - {name}
        if name in self._owners:
            places: frozenset[object] = frozenset((name,))
        elif sources:
            places = frozenset().union(*(state.places[source] for source in sources))
        else:
            places = frozenset((id(node),))
        if name in self._owners or not sources:
            # 저장소에 새 배열을 씁니다. 앞의 배열을 가리키던 포인터는 이제 다른 배열을 읽습니다.
            state.spoil(other for other, held in state.places.items() if other != name and held & places)
        state.rebind(name, links, places)
        self.places[name] |= places

    def _change(self, state: _State, target: ir.Node) -> None:
        """`target` 이 가리키는 배열의 원소를 바꿉니다."""
        base = ir.base_of(target)
        if not isinstance(base, ir.Local) or base.name not in self._arrays:
            return
        name = base.name
        copies = {other for other in state.linked.get(name, ()) if not self._same_memory(state, name, other)}
        state.spoil(copies)
        if _MODEL in copies or _MODEL in state.places.get(name, ()):
            self.broken.add(name)

    def _same_memory(self, state: _State, left: str, right: str) -> bool:
        """한 배열을 가리키는 두 이름이 커널에서도 한 저장소를 가리키는지입니다."""
        if left not in self._owners and right not in self._owners:
            return True
        return state.places[left] == state.places[right]

    # ---- 갈래와 루프 -----------------------------------------------------------------------------

    def _pointers_set(self, body: tuple[ir.Node, ...]) -> set[str]:
        """본문이 포인터를 바꾸는 이름입니다."""
        return {name for name in ir.assigned_names(body) if name in self._arrays and name not in self._owners}

    def _if(self, node: ir.If, state: _State) -> _State | None:
        self._read(state, node.test)
        if not self._facts.lane(node.test):
            return _merged(self._block(node.body, state.copy()), self._block(node.orelse, state.copy()))
        # 두 갈래를 차례로 실행합니다. 포인터는 레인마다 따로 있지 않으므로 앞 갈래가 바꾼 포인터를 뒤 갈래의 레인도
        # 읽습니다.
        first, second = self._pointers_set(node.body), self._pointers_set(node.orelse)
        before = state.copy()
        before.spoil(first & state.places.keys())
        after = _merged(self._block(node.body, state.copy()), self._block(node.orelse, before))
        if after is not None:
            after.spoil(((first | second) & state.places.keys()) | (first & second))
        return after

    def _loop(self, node: ir.ForRange | ir.While, state: _State) -> _State | None:
        """루프입니다. 상태가 더 바뀌지 않을 때까지 본문을 되풀이해 따라갑니다."""
        bounds = (node.test,) if isinstance(node, ir.While) else (node.start, node.stop, node.step)
        while True:
            self._read(state, *bounds)
            self._exits.append([])
            again = _merged(state, self._block(node.body, state.copy()))
            exits = self._exits.pop()
            if again == state:
                break
            state = again
        after = _merged(state, *exits)
        if id(node) in self._facts.masked_loops:
            # 먼저 나간 레인은 나갈 때의 배열을 읽어야 하지만, 포인터는 남은 레인이 계속 바꿉니다.
            after.spoil(self._pointers_set(node.body))
        return after
