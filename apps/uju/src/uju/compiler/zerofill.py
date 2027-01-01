"""0 에서 시작하는 저장소의 어느 부분을 문장이 읽고 덮어쓰는지 IR 에서 찾습니다.

반환하는 배열·Record 와 `np.zeros` 로 만든 지역 배열은 0 에서 시작합니다. 커널이 부를 때마다 이것을 모두 0 으로 채우면
느립니다. 읽기 전에 전체를 덮어쓰는 문장이 있으면 채우지 않아도 됩니다. 언제 채울지는
:class:`uju.compiler.emit.fills.ZeroFills` 가 이 모듈의 답으로 정합니다.
"""

from __future__ import annotations

import dataclasses

from ..ir import nodes as ir

#: 배열의 이름입니다. 배열은 나누지 않고 한 부분으로 봅니다.
WHOLE = "*"


@dataclasses.dataclass(frozen=True)
class ZeroedStorage:
    """0 에서 시작하는 저장소 하나입니다."""

    #: 저장소를 가리키는 지역 이름입니다.
    names: frozenset[str]
    #: 부분의 이름에서 (시작 워드, 워드 수)로의 사전입니다. Record 는 필드마다 한 부분이고, 배열은 :data:`WHOLE`
    #: 하나입니다.
    parts: dict[str, tuple[int, int]]
    #: 반환값을 쓰는 곳인지입니다. 아니면 `np.zeros` 로 만든 지역 배열입니다.
    returned: bool = False
    record: bool = False
    #: 배열의 차원 수입니다.
    ndim: int = 0

    def touched_by(self, *nodes: ir.Node) -> set[str]:
        """노드가 읽거나 쓰는 부분입니다."""
        found: set[str] = set()
        stack = list(nodes)
        while stack:
            node = stack.pop()
            match node:
                case ir.Field(value=ir.Local(name=owner), name=field) if owner in self.names:
                    found.add(field)
                    continue
                case ir.Local(name=name) if name in self.names:
                    return set(self.parts)
                case ir.Assign(target=ir.Local(), value=ir.ReturnSlot()) if self.returned:
                    continue  # 이름을 붙이기만 합니다.
                case ir.ReturnSlot() | ir.Return() if self.returned:
                    return set(self.parts)
            stack.extend(ir.children(node))
        return found

    def overwritten_by(self, statement: ir.Node) -> set[str]:
        """문장이 읽지 않고 덮어쓰는 부분입니다.

        배열 전체 대입(`x[...] = v`, `x[:, :] = v`), 필드 대입(`rec.F = v`, `rec.F[...] = v`), `carry_into(rec, v)`,
        다른 값을 돌려주는 `return v` 가 덮어씁니다. `v` 가 이 저장소를 읽으면 덮어쓰는 것으로 세지 않습니다.
        """
        match statement:
            case ir.Assign(target=target, value=value):
                written = self._assigned(target)
            case ir.Effect(call=ir.Call(function="uju.carry_into", args=(ir.Local(name=name), value))):
                written = set(self.parts) if self.record and name in self.names else set()
            case ir.Return(value=ir.Const(value=None)):
                return set()
            case ir.Return(value=ir.Node() as value) if self.returned:
                written = set(self.parts)
            case _:
                return set()
        return set() if written and self.touched_by(value) else written

    def _assigned(self, target: ir.Node) -> set[str]:
        if self.record:
            if isinstance(target, ir.Index) and covers_array(target.items, None):
                target = target.value
            match target:
                case ir.Field(value=ir.Local(name=owner), name=field) if owner in self.names:
                    return {field}
            return set()
        match target:
            case ir.Index(value=ir.Local(name=name), items=items) if name in self.names:
                return set(self.parts) if covers_array(items, self.ndim) else set()
        return set()


def return_names(body: tuple[ir.Node, ...]) -> frozenset[str]:
    """`rec = return_value(…)` 의 `rec` 처럼 반환값을 쓰는 곳을 가리키는 지역 이름입니다."""
    return frozenset(
        node.target.name
        for node in ir.walk(body)
        if isinstance(node, ir.Assign) and isinstance(node.target, ir.Local) and isinstance(node.value, ir.ReturnSlot)
    )


def covers_array(items: tuple[ir.Node, ...], ndim: int | None) -> bool:
    """첨자가 배열 전체를 가리키는지입니다. `...` 하나이거나 축마다 `:` 입니다. `ndim` 을 모르면 `...` 만 인정합니다."""
    if len(items) == 1 and isinstance(items[0], ir.Whole):
        return True
    return len(items) == ndim and all(is_full_slice(item) for item in items)


def is_full_slice(item: ir.Node) -> bool:
    """범위를 적지 않은 `:` 인지입니다."""
    return isinstance(item, ir.Slice) and not ir.children(item)


def never_read(body: tuple[ir.Node, ...], name: str) -> bool:
    """지역 배열 `name` 에 쓰기만 하고 읽는 곳이 없는지입니다. `name[i] += v` 는 읽습니다."""
    stack = list(body)
    while stack:
        node = stack.pop()
        match node:
            case ir.Assign(target=ir.Local(name=found), value=value) if found == name:
                stack.append(value)
            case ir.Assign(target=ir.Index(value=ir.Local(name=found), items=items), value=value) if found == name:
                stack += [*items, value]
            case ir.Effect(call=ir.Call(function="uju.put", args=(ir.Local(name=found), *rest))) if found == name:
                stack += rest
            case ir.Local(name=found) if found == name:
                return False
            case _:
                stack.extend(ir.children(node))
    return True
