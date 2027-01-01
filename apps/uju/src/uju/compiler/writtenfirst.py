"""지역 배열의 원소를 읽기 전에 반드시 쓰는지 IR 에서 증명합니다.

읽는 원소를 모두 같은 호출에서 먼저 쓰면 `np.zeros` 의 0 은 아무도 읽지 않으므로 채우지 않습니다. 증명하지 못하면
채웁니다.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from typing import Any

from ..ir import nodes as ir

type Block = tuple[ir.Node, ...]
#: 문장의 위치입니다. 바깥 블록부터 (블록, 그 안에서 문장의 위치, 문장 안에서 들어간 블록의 필드 이름)입니다.
type Path = tuple[tuple[Block, int, str], ...]

#: 문장에서 블록을 담는 필드입니다.
_BLOCK_FIELDS = ("body", "orelse", "handler")


def written_first(body: Block, name: str) -> bool:
    """지역 배열 `name` 에서 읽는 원소를 모두 먼저 쓰는지입니다.

    원소를 읽을 때마다, 같은 블록이나 바깥 블록의 앞 문장이 인덱스 식이 같은 원소를 반드시 써야 합니다. 그 사이의 문장이
    인덱스 식의 값을 바꾸거나 배열을 다시 채우면 안 됩니다. 레인 조건 안에서 쓴 값도 인정합니다. 쓰지 않은 레인은 그
    원소를 읽어도 결과에 쓰지 않기 때문입니다. `name` 을 함수에 넘기거나 반환하거나 다른 이름에 대입하면 증명하지
    못합니다.
    """
    occurrences = sum(isinstance(node, ir.Local) and node.name == name for node in ir.walk(body))
    understood = 0
    for path in _statements(body, ()):
        block, position, _ = path[-1]
        count, reads = _uses(block[position], name)
        understood += count
        if not all(_covered(path, _Element(name, items)) for items in reads):
            return False
    return understood == occurrences


def _statements(body: Block, outer: Path) -> Iterator[Path]:
    """본문에 있는 모든 문장의 위치입니다."""
    for position, statement in enumerate(body):
        yield (*outer, (body, position, ""))
        for field, inner in _inner_blocks(statement):
            yield from _statements(inner, (*outer, (body, position, field)))


def _inner_blocks(statement: ir.Node) -> list[tuple[str, Block]]:
    return [(field, block) for field in _BLOCK_FIELDS if (block := getattr(statement, field, ()))]


def _own_nodes(statement: ir.Node) -> list[ir.Node]:
    """문장이 직접 계산하는 식입니다. 문장 안의 블록은 뺍니다."""
    inside = {id(node) for _, block in _inner_blocks(statement) for node in block}
    return [node for node in ir.children(statement) if id(node) not in inside]


def _uses(statement: ir.Node, name: str) -> tuple[int, list[Block]]:
    """문장이 `name` 을 쓰는 곳 가운데 뜻을 아는 것의 수와, 읽는 원소의 인덱스입니다."""
    count = 0
    reads: list[Block] = []
    stack = _own_nodes(statement)
    match statement:
        case ir.Assign(target=ir.Local(name=found), value=ir.Call(function="numpy.zeros") as made) if found == name:
            count = 1
            stack = list(ir.children(made))
        case ir.Assign(target=ir.Index(value=ir.Local(name=found), items=items), value=value) if found == name:
            count = 1
            stack = [*items, value]
        case ir.AugAssign(target=ir.Index(value=ir.Local(name=found), items=items), value=value) if found == name:
            count = 1
            stack = [*items, value]
            if ir.selects_element(items):
                reads.append(items)
        case ir.Effect(call=ir.Call(function="uju.put", args=(ir.Local(name=found), *rest))) if found == name:
            count = 1
            stack = rest
    while stack:
        node = stack.pop()
        match node:
            case ir.Index(value=ir.Local(name=found), items=items) if found == name:
                pass
            case ir.Call(function="uju.at", args=(ir.Local(name=found), *rest)) if found == name:
                items = tuple(rest)
            case ir.Local(name=found) if found == name:
                continue  # 뜻을 모르는 곳입니다.
            case _:
                stack.extend(ir.children(node))
                continue
        stack.extend(items)
        if ir.selects_element(items):
            count += 1
            reads.append(items)
    return count, reads


def _covered(path: Path, element: _Element) -> bool:
    """`path` 의 문장이 원소를 읽기 전에 그 원소를 반드시 쓰는 문장이 있고, 그 뒤로 원소가 그대로인지입니다."""
    block, position, _ = path[-1]
    between: list[ir.Node] = []
    if isinstance(block[position], ir.While):
        between.append(block[position])  # 조건은 본문을 돈 뒤에도 다시 계산합니다.
    for depth in range(len(path) - 1, -1, -1):
        block, position, _ = path[depth]
        for back in range(position - 1, -1, -1):
            if element.surely_written_by(block[back]):
                return not element.changed_by((*block[back + 1 : position], *between))
        between.extend(block[:position])
        if depth:
            outer, outer_position, field = path[depth - 1]
            match outer[outer_position]:
                case ir.ForRange() | ir.While() as loop:
                    between.append(loop)  # 앞서 돈 본문과 루프 변수도 사이에 있습니다.
                case ir.Try(body=attempted) if field == "handler":
                    between.extend(attempted)
    return False


class _Element:
    """배열 원소 하나 `name[items]` 입니다."""

    def __init__(self, name: str, items: Block) -> None:
        self.name = name
        self._form = _form(items)
        self._inputs = _inputs(items)

    def surely_written_by(self, statement: ir.Node) -> bool:
        """문장이 끝나면 원소에 값이 반드시 쓰여 있는지입니다."""
        match statement:
            case ir.Assign(target=ir.Index(value=ir.Local(name=name), items=items)) if name == self.name:
                return ir.selects_element(items) and _form(items) == self._form
            case ir.If():
                return self._written_in(statement.body) and self._written_in(statement.orelse)
            case ir.Guarded():
                return self._written_in(statement.body)
        return False

    def _written_in(self, block: Block) -> bool:
        """블록을 끝까지 실행하면 원소에 값이 쓰여 있는지입니다. 중간에 나가면 뒤의 읽기에 닿지 않습니다."""
        return any(
            self.surely_written_by(statement) and not self.changed_by(block[position + 1 :])
            for position, statement in enumerate(block)
        )

    def changed_by(self, block: Block) -> bool:
        """블록이 인덱스 식의 값이나 쓴 원소를 바꿀 수 있는지입니다."""
        return any(self._changed_by(node) for node in ir.walk(block))

    def _changed_by(self, node: ir.Node) -> bool:
        match node:
            case ir.Assign(target=ir.Local(name=name)) | ir.AugAssign(target=ir.Local(name=name)) if name == self.name:
                return True
            case ir.Assign(target=target) | ir.AugAssign(target=target):
                whole = isinstance(target, ir.Index) and not ir.selects_element(target.items)
                if whole and _is_local(target.value, self.name):
                    return True  # 채우지 않고 넘어갈 수 있는 `name[...] = 0` 입니다.
                written = _storage_of(target)
            case ir.ForRange(var=name):
                written = (name, None)
            case ir.Effect(call=ir.Call(args=(target, *_))):
                storage = _storage_of(target)
                written = None if storage is None else (storage[0], None)
            case _:
                return False
        if written is None:
            return False
        local, field = written
        return any(name == local and (None in (field, read) or field == read) for name, read in self._inputs)


def _is_local(node: ir.Node, name: str) -> bool:
    return isinstance(node, ir.Local) and node.name == name


def _form(value: Any) -> Any:
    """줄 번호를 뺀 식의 내용입니다. 같은 식인지 비교합니다."""
    if isinstance(value, ir.Node):
        fields = [field.name for field in dataclasses.fields(value) if field.compare and field.name != "line"]
        return (type(value), *(_form(getattr(value, name)) for name in fields))
    if isinstance(value, tuple):
        return tuple(_form(item) for item in value)
    return value


def _storage_of(node: ir.Node) -> tuple[str, str | None] | None:
    """`x[i]`, `rec.F[i]` 가 가리키는 (지역 이름, Record 필드)입니다. 지역 이름에서 시작하지 않으면 `None` 입니다."""
    field: str | None = None
    while isinstance(node, ir.Index | ir.Field):
        if isinstance(node, ir.Field):
            field = node.name
        node = node.value
    return (node.name, field) if isinstance(node, ir.Local) else None


def _inputs(items: Block) -> set[tuple[str, str | None]]:
    """인덱스 식이 읽는 지역 이름과 Record 필드입니다."""
    found: set[tuple[str, str | None]] = set()
    stack = list(items)
    while stack:
        node = stack.pop()
        storage = _storage_of(node)
        if storage is None:
            stack.extend(ir.children(node))
            continue
        found.add(storage)
        while isinstance(node, ir.Index | ir.Field):
            if isinstance(node, ir.Index):
                stack.extend(node.items)
            node = node.value
    return found
