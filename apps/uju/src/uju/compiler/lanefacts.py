"""레인 정의에서 어느 값이 시나리오마다 다른지 정합니다.

레인 정의는 시나리오 여러 개를 벡터 하나로 묶어 계산합니다. 벡터의 원소 하나가 레인이고, 시나리오마다 다를 수 있는 값이
레인 값입니다. 레인 값이 아닌 값은 스칼라 하나로 계산하므로, 레인 값을 적게 정할수록 커널이 빠릅니다.
"""

from __future__ import annotations

import enum
from collections.abc import Callable, Iterable, Mapping

from ..ir import nodes as ir
from ..ir.infer import TypeInference
from .layout import Field, RecordLayout, record_layout


class Exits(enum.Flag):
    """시나리오마다 실행 여부가 다른 `break` 와 `return` 이 있는지입니다."""

    NONE = 0
    BREAK = enum.auto()
    RETURN = enum.auto()


class LaneFacts:
    """정의나 함수 하나의 레인 값입니다.

    지역 이름은 레인 값을 대입하거나, 실행 여부가 시나리오마다 다른 문장이 대입하면 레인 값입니다. 그런 문장은 레인 조건
    안에 있거나 레인마다 다른 `return`·`break` 뒤에 있습니다. 한 이름의 판정이 다른 이름의 판정을 바꾸므로 더 바뀌지
    않을 때까지 본문을 다시 훑습니다.

    레인 정의가 돌려주는 Record 는 필드마다 정합니다. 모든 레인에서 같은 필드를 균일 필드라고 합니다. 균일 필드를 레인
    값이 아닌 인덱스로 읽는 식은 레인 값이 아닙니다. 저장 배치는 다른 필드와 같아서 레인마다 같은 값이 들어 있고, 읽을
    때는 레인 0 을 읽습니다.
    """

    def __init__(
        self,
        definition: ir.Code,
        inference: TypeInference,
        *,
        lane: bool,
        reads_lane: Callable[[str], bool],
        uniform: Mapping[str, Mapping[str, Field]],
        arguments: Iterable[str] = (),
    ) -> None:
        """`lane` 은 이 정의가 레인 정의인지, `reads_lane` 은 이름을 받아 그 정의가 레인 정의인지 알려 줍니다.

        `uniform` 은 정의 이름에서 균일 필드로의 사전입니다. 이 정의의 항목이 없으면 이 정의의 필드는 모두 레인 값으로
        봅니다. `arguments` 는 함수일 때 레인 값인 매개변수입니다.
        """
        self._definition = definition
        self._inference = inference
        self._lane_definition = lane
        self._reads_lane = reads_lane
        self._uniform = uniform
        #: 레인 값인 지역 이름입니다. 함수의 반환값은 이름이 :data:`~uju.ir.nodes.RESULT` 입니다.
        self.locals: set[str] = set(arguments)
        #: 레인마다 도는 횟수가 다를 수 있는 루프입니다(노드의 `id`).
        self.masked_loops: set[int] = set()
        #: 실행 여부가 레인마다 다를 수 있는 문장입니다(노드의 `id`).
        self.divergent: set[int] = set()
        #: 반환하는 Record 의 필드 가운데 레인 값인 것입니다.
        self.lane_fields: set[str] = set()
        self._all_fields: frozenset[str] = frozenset()
        #: `rec = return_value(…)` 의 `rec` 입니다. 이 이름으로 필드에 쓰는 곳을 모두 찾을 수 있을 때만 있습니다.
        self._record_name: str | None = None
        if lane:
            self._read_return_record()
            self._settle()

    def _read_return_record(self) -> None:
        returns = self._definition.returns if isinstance(self._definition, ir.Definition) else None
        if returns is None or not returns.is_record:
            return
        layout = record_layout(returns.record_cls)
        self._all_fields = frozenset(field.name for field in layout.fields)
        self.lane_fields = set(self._all_fields)
        own = self._uniform.get(self._definition.name)
        found = None if own is None else _return_record(self._definition, layout)
        if found is not None:
            self._record_name, untracked = found
            self.lane_fields = (self._all_fields - own.keys()) | untracked

    def _settle(self) -> None:
        gathered = [node for node in ir.walk(self._definition.body) if isinstance(node, ir.Gather)]
        while True:
            found = self._found_count()
            for node in gathered:
                if self.any_lane((node.start, node.stop, node.step)):
                    self.masked_loops.add(id(node))
                    self.locals.add(node.var)
            self._block(self._definition.body, divergent=False)
            if self._found_count() == found:
                return

    def _found_count(self) -> int:
        return len(self.locals) + len(self.masked_loops) + len(self.lane_fields)

    # ---- 식 --------------------------------------------------------------------------------------

    def lane(self, node: ir.Node | None) -> bool:
        """식이 레인 값인지입니다."""
        if node is None or not self._lane_definition or self.uniform_read(node):
            return False
        match node:
            case ir.Local():
                return node.name in self.locals
            case ir.RunScalar():
                return node.name == "scenario_id"
            case ir.ModelRead():
                return self._reads_lane(node.name) or self.lane(node.index)
            case ir.Call(function="builtins.len"):
                return False
            case ir.Field(name="shape" | "size" | "ndim", value=array):
                # 배열의 길이는 모든 시나리오가 같습니다. Record 의 필드도 이 이름일 수 있습니다.
                return self._inference.type_of(array).kind != "array" and self.lane(array)
        return self.any_lane(ir.children(node))

    def any_lane(self, nodes: Iterable[ir.Node | None]) -> bool:
        """식 가운데 레인 값이 있는지입니다."""
        return any(self.lane(node) for node in nodes)

    def uniform_read(self, node: ir.Node) -> bool:
        """균일 필드의 값 하나를 레인 값이 아닌 인덱스로 읽는 식인지입니다."""
        if not self._lane_definition:
            return False
        if isinstance(node, ir.Field):
            field = self._uniform_field(node)
            return field is not None and not field.shape
        element = element_read(node)
        if element is None:
            return False
        array, items = element
        field = self._uniform_field(array)
        return field is not None and len(items) == len(field.shape) > 0 and not self.any_lane(items)

    def _uniform_field(self, node: ir.Field) -> Field | None:
        own = self._definition.name
        match node.value:
            case ir.Local(name=name) if name == self._record_name:
                owner = own
            case ir.ModelRead(name=owner, index=index) if owner in self._uniform and not self.lane(index):
                pass
            case _:
                return None
        if owner == own and node.name in self.lane_fields:
            return None
        return self._uniform[owner].get(node.name)

    # ---- 문장 ------------------------------------------------------------------------------------

    def _block(self, body: tuple[ir.Node, ...], *, divergent: bool) -> Exits:
        """블록의 문장을 차례로 봅니다. `divergent` 는 블록의 실행 여부가 레인마다 다를 수 있는지입니다."""
        exits = Exits.NONE
        for statement in body:
            if divergent:
                self.divergent.add(id(statement))
            found = self._statement(statement, divergent)
            divergent = divergent or bool(found)
            exits |= found
        return exits

    def _statement(self, node: ir.Node, divergent: bool) -> Exits:
        match node:
            case ir.Assign() | ir.AugAssign():
                self._assign(node, divergent)
            case ir.Effect(call=ir.Call(args=args) as call) if args:
                self._effect(call, divergent)
            case ir.If():
                inner = divergent or self.lane(node.test)
                return self._block(node.body, divergent=inner) | self._block(node.orelse, divergent=inner)
            case ir.ForRange():
                return self._loop(node, (node.start, node.stop, node.step), divergent)
            case ir.While():
                return self._loop(node, (node.test,), divergent)
            case ir.Guarded():
                return self._block(node.body, divergent=divergent)
            case ir.Try():
                # 레인마다 다르게 실패할 수 있는 `try` 는 컴파일하지 않습니다(`uju.compiler.lanetry`). 그래서 모든
                # 레인이 같은 블록을 실행합니다.
                return self._block(node.body, divergent=divergent) | self._block(node.handler, divergent=divergent)
            case ir.Return():
                if not self._returns_record_name(node.value):
                    self.lane_fields |= self._all_fields
                if divergent or self.lane(node.value):
                    self.locals.add(ir.RESULT)
                return Exits.RETURN if divergent else Exits.NONE
            case ir.Break():
                return Exits.BREAK if divergent else Exits.NONE
        return Exits.NONE

    def _assign(self, node: ir.Assign | ir.AugAssign, divergent: bool) -> None:
        target = node.target
        items = target.items if isinstance(target, ir.Index) else ()
        if divergent or self.lane(node.value) or self.any_lane(items):
            self._write(target)

    def _effect(self, call: ir.Call, divergent: bool) -> None:
        """값을 쓰는 호출입니다. 첫 인자에 씁니다."""
        target, *values = call.args
        items = target.items if isinstance(target, ir.Index) else ()
        if divergent or self.any_lane((target, *values)):
            self._mark(target)
        if isinstance(target, ir.Local) and target.name == self._record_name:
            if divergent or not self._carries_itself(call):
                self.lane_fields |= self._all_fields
        elif divergent or self.any_lane((*items, *values)):
            self._mark_field(target)

    def _carries_itself(self, call: ir.Call) -> bool:
        """`carry_into(rec, self.<이 정의>(…))` 인지입니다. 같은 필드끼리 복사하므로 균일 필드는 그대로 균일합니다."""
        match call:
            case ir.Call(function="uju.carry_into", args=(_, ir.ModelRead(name=name, index=index))):
                return name == self._definition.name and not self.lane(index)
        return False

    def _returns_record_name(self, value: ir.Node | None) -> bool:
        """`return rec`, `return`, `return None` 인지입니다. 다른 값을 돌려주면 필드가 레인 값인지 알 수 없습니다."""
        match value:
            case None | ir.Const(value=None):
                return True
            case ir.Local(name=name):
                return name == self._record_name
        return False

    def _loop(self, node: ir.ForRange | ir.While, bounds: tuple[ir.Node, ...], divergent: bool) -> Exits:
        lane_bounds = self.any_lane(bounds)
        if lane_bounds:
            self.masked_loops.add(id(node))
        masked = divergent or id(node) in self.masked_loops
        if masked and isinstance(node, ir.ForRange):
            self.locals.add(node.var)
        exits = self._block(node.body, divergent=masked)
        if exits:
            self.masked_loops.add(id(node))
        return exits & Exits.RETURN

    # ---- 레인 값 기록 ----------------------------------------------------------------------------

    def _write(self, target: ir.Node) -> None:
        """`target` 에 레인 값을 씁니다."""
        self._mark(target)
        self._mark_field(target)

    def _mark(self, target: ir.Node) -> None:
        base = ir.base_of(target)
        if isinstance(base, ir.Local):
            self.locals.add(base.name)

    def _mark_field(self, target: ir.Node) -> None:
        match target.value if isinstance(target, ir.Index) else target:
            case ir.Field(name=name, value=ir.Local(name=owner)) if owner == self._record_name:
                self.lane_fields.add(name)


def element_read(node: ir.Node) -> tuple[ir.Field, tuple[ir.Node, ...]] | None:
    """`rec.F[i, j]` 나 `at(rec.F, i, j)` 이면 필드와 인덱스입니다. 자르기가 있으면 `None` 입니다."""
    match node:
        case ir.Index(value=ir.Field() as field, items=items):
            pass
        case ir.Call(function="uju.at", args=(ir.Field() as field, *rest)):
            items = tuple(rest)
        case _:
            return None
    return (field, items) if ir.selects_element(items) else None


def _return_record(definition: ir.Definition, layout: RecordLayout) -> tuple[str, set[str]] | None:
    """반환하는 Record 를 가리키는 지역 이름과, 쓰는 곳을 모두 찾을 수 없는 필드입니다.

    이름은 `rec = return_value(…)` 로 한 번만 대입해야 하고, 필드를 고르거나(`rec.F`) `carry_into` 의 첫 인자나
    `return rec` 에만 써야 합니다. 그렇지 않으면 `None` 입니다. 배열 필드를 원소 하나를 읽거나 쓰는 것 말고 다른 데
    쓰면(부분 배열, 다른 이름에 대입, 함수의 인자) 그 필드에 쓰는 곳을 모두 찾을 수 없습니다.
    """
    nodes = ir.walk(definition.body)
    assigned = [
        node for node in nodes if isinstance(node, ir.Assign | ir.AugAssign) and isinstance(node.target, ir.Local)
    ]
    names = {node.target.name for node in assigned if isinstance(node.value, ir.ReturnSlot)}
    if len(names) != 1:
        return None
    (name,) = names
    if sum(node.target.name == name for node in assigned) != 1:
        return None

    shapes = {field.name: field.shape for field in layout.fields}
    fields: list[ir.Field] = []
    tracked: set[int] = set()
    for node in nodes:
        match node:
            case ir.Field(value=ir.Local(name=owner)) if owner == name:
                fields.append(node)
                tracked.add(id(node.value))
                if shapes.get(node.name) == ():
                    tracked.add(id(node))
            case ir.Assign(target=target) | ir.AugAssign(target=target) | ir.Effect(call=ir.Call(args=(target, *_))):
                tracked.add(id(target))
                if isinstance(target, ir.Index):
                    tracked.add(id(target.value))
            case ir.Return(value=ir.Node() as value):
                tracked.add(id(value))
        element = element_read(node)
        if element is not None and len(element[1]) == len(shapes.get(element[0].name, ())):
            tracked.add(id(element[0]))
    if any(isinstance(node, ir.Local) and node.name == name and id(node) not in tracked for node in nodes):
        return None
    return name, {field.name for field in fields if id(field) not in tracked}
