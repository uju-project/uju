"""정의나 함수 하나를 C 함수 하나로 옮깁니다.

**수.** 파이썬 경로의 값은 대부분 numpy 스칼라이므로 그 규칙을 따릅니다. 실수를 0 으로 나누면 무한이나 NaN 이고, 정수를
0 으로 나누면 실패합니다. NaN 과 무한에 `int()` 를 적용하거나 배열 밖의 인덱스나 시간 축 밖의 시점을 읽어도 실패합니다.

**문자.** 문자는 코드(`int64_t`)로 계산하고 같은지만 비교합니다. 빈 문자열이 0 입니다.

**레인.** 레인 정의는 시나리오 `W` 개를 한 번에 계산합니다. 조건이 레인마다 다른 `if`, `while`, 조건식, `and`, `or` 는
활성 레인의 마스크 `act` 를 줄여 가며 두 갈래를 모두 실행하고, 대입은 활성 레인의 값만 바꿉니다. 먼저 `return` 이나
`break` 한 레인은 마스크에서 뺍니다. 활성 레인이 아닌 레인은 실패하지 않습니다.
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import math
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

from ...ir import nodes as ir
from ...ir.infer import TypeInference
from ...ir.valuetypes import ValueType
from ..failures import CATCHABLE, Failure
from ..lanefacts import LaneFacts
from ..layout import INFERRED_KINDS, Field, ValueShape
from ..writtenfirst import written_first
from ..zerofill import WHOLE, ZeroedStorage, covers_array, return_names
from .expressions import Expressions
from .fills import ZeroFills
from .scalars import Unit
from .storage import flatten
from .values import T, Val, c_type, declare, zero

#: 지역 이름의 타입을 정하려고 본문을 쓰는 최대 횟수입니다. 대부분 두 번이면 정해집니다.
_MAX_DRAFTS = 8


@dataclasses.dataclass(frozen=True)
class Range:
    """`lower:upper:step` 의 값입니다. 적지 않은 것은 `None` 입니다."""

    lower: Val | None = None
    upper: Val | None = None
    step: Val | None = None

    @property
    def bounds(self) -> list[Val]:
        """적은 것만 모은 값입니다."""
        return [part for part in (self.lower, self.upper, self.step) if part is not None]


@dataclasses.dataclass(frozen=True)
class _Loop:
    """본문을 쓰는 중인 루프입니다."""

    #: 루프를 `break` 로 나간 레인을 적는 C 이름입니다. 모든 레인이 함께 나가는 루프는 `None` 입니다.
    left: str | None
    #: 루프를 감싼 `try` 의 수입니다.
    tries: int


class Emitter(Expressions):
    """정의나 함수 하나를 옮깁니다. :meth:`function` 이 C 함수의 소스를 반환합니다."""

    #: 지역 배열을 두는 작업 공간의 C 식입니다.
    scratch_base = ""
    #: C 함수를 부를 때의 활성 레인입니다.
    live = "st->live"

    def __init__(
        self, unit: Unit, definition: ir.Code, inference: TypeInference, *, lane: bool, facts: LaneFacts
    ) -> None:
        super().__init__(unit, definition, inference, lane=lane)
        self.facts = facts
        #: 지역 이름의 타입입니다. 스칼라는 타입 추론에서 정하고 배열과 Record 는 대입하는 값에서 정합니다.
        self.local_types: dict[str, T] = {}
        self._reads_constants = False
        #: 지역 이름의 타입을 정하려고 쓰는 중인지입니다. 쓴 것은 버립니다.
        self.drafting = True
        self.reset()

    def reset(self) -> None:
        """본문을 처음부터 쓸 준비를 합니다."""
        self.start_over()
        self.divergent = False
        self.fills = ZeroFills(self)
        #: 정의가 쓰는 작업 공간의 워드 수입니다.
        self.scratch_words = 0
        #: `n = len(x)` 처럼 한 번만 대입하고 그 값이 상수인 지역 이름입니다. 배열의 모양을 정할 때만 상수로 읽습니다.
        self._constants: dict[str, Val] = {}
        #: 바깥 루프부터 적은, 열려 있는 루프입니다.
        self._loops: list[_Loop] = []
        #: 레인 값으로 쓰는 루프 변수와, 그 루프의 스칼라 카운터입니다. 본문에서는 모든 레인이 같은 값이므로 카운터로
        #: 읽으면 인덱스가 레인 값이 되지 않습니다.
        self._counters: dict[str, str] = {}
        #: 바깥 `try` 부터, 그 `try` 앞의 복귀 지점(`jmp_buf`)을 담은 C 이름입니다.
        self._tries: list[str] = []

    # ---- 함수 ------------------------------------------------------------------------------------

    def function(self) -> str:
        """C 함수의 소스입니다.

        지역 이름의 타입은 뒤의 대입이 넓힐 수 있습니다. 타입이 바뀌지 않을 때까지 본문을 쓰고, 정한 타입으로 한 번 더
        써서 반환합니다.
        """
        self.drafting = True
        for _ in range(_MAX_DRAFTS):
            before = self.decided()
            self._write()
            if self.decided() == before:
                break
        else:
            raise self.fail(None, "cannot decide the types of the local names")
        self.drafting = False
        return self._write()

    def decided(self) -> object:
        """본문을 쓰면서 정한 것입니다. 바뀌면 본문을 다시 씁니다."""
        return dict(self.local_types)

    def _write(self) -> str:
        self.reset()
        self.open()
        opening = len(self.lines)
        self.receive()
        self.statements(self.definition.body)
        self.fills.flush_return()
        self.line("goto L_end;")
        self.lines.append("L_end:;")
        if self.lane_def:
            self.line("(void)act; (void)done;")
        self.close()
        body, self.lines = self.lines, []
        self.declarations()
        return "\n".join([self.head(), "{", *body[:opening], *self.lines, *body[opening:], "}\n"])

    def head(self) -> str:
        """함수의 첫 줄입니다."""
        raise NotImplementedError

    def return_place(self) -> str:
        """반환값을 쓰는 곳을 가리키는 C 식입니다."""
        raise NotImplementedError

    @functools.cached_property
    def shape(self) -> ValueShape:
        """정의가 돌려주는 값의 모양입니다."""
        return self.unit.shape_of(self.name)

    def receive(self) -> None:
        """지역 이름을 선언한 뒤, 본문 앞에 쓰는 코드입니다."""

    def close(self) -> None:
        """본문이 끝난 뒤에 쓰는 코드입니다."""

    def open(self) -> None:
        """함수의 앞부분입니다. 활성 레인 `act` 와 반환값을 쓰는 곳을 선언합니다."""
        if self.lane_def:
            self.line(f"uju_vi act = {self.live}, done = uju_splat_i(0);")
        self.line(f"/* {Path(self.definition.path).name}:{self.definition.start_line} */")
        self.open_result()

    def open_result(self) -> None:
        """반환값을 쓰는 곳 `R` 을 선언합니다."""
        shape, lane = self.shape, self.lane_def
        if shape.scalar:
            ctype = c_type(T(shape.kind, lane=lane))
            self.line(f"{ctype} *R = ({ctype} *){self.return_place()}; *R = {zero(shape.kind, lane)};")
            return
        self.line(f"char *R = {self.return_place()};")
        width = self.width(lane)
        words = shape.leaves * width
        parts = {WHOLE: (0, words)}
        if shape.record is not None:
            parts = {field.name: (field.leaf * width, field.leaves * width) for field in shape.record.fields}
        names = return_names(self.definition.body)
        storage = ZeroedStorage(names, parts, returned=True, record=shape.record is not None, ndim=len(shape.shape))
        self.fills.add_return("((uint64_t *)R)", storage, words)

    def declarations(self) -> None:
        """본문을 쓴 뒤에 정해지는 선언입니다."""
        for name, t in sorted(self.local_types.items()):
            if name != "t" or not self.definition.is_time_method:
                self.declare_local(name, t)
        self.open_return()
        if self.scratch_words:
            self.open_scratch(self.scratch_words)

    def declare_local(self, name: str, t: T) -> None:
        self.line(f"{declare(t, f'L_{name}')} = {zero(t.kind, t.lane and t.scalar)};")

    def open_return(self) -> None:
        """배열이나 Record 를 돌려줄 때, 반환값을 쓰는 곳을 준비합니다."""
        if not self.shape.scalar:
            self.line(f"UJU_POISON(R, {self.shape.leaves * self.width(self.lane_def)});")

    def open_scratch(self, words: int) -> None:
        """작업 공간을 준비합니다."""
        self.line(f"UJU_POISON({self.scratch_base}, {words});")

    def scratch(self, words: int) -> str:
        """작업 공간에서 `words` 워드를 잡고, 그 시작을 가리키는 C 식을 반환합니다."""
        start = self.scratch_words
        self.scratch_words += words
        return f"({self.scratch_base} + {start})"

    @contextlib.contextmanager
    def discarded(self) -> Iterator[None]:
        words = self.scratch_words
        with super().discarded():
            yield
        self.scratch_words = words

    # ---- 지역 이름 -------------------------------------------------------------------------------

    def expr_local(self, node: ir.Local) -> Val:
        if node.name == "t" and self.definition.is_time_method:
            return Val("t", T("i"))
        if self._reads_constants and node.name in self._constants:
            return self._constants[node.name]
        t = self.local_type(node.name, node)
        counter = self._counters.get(node.name)
        return Val(f"L_{node.name}", t) if counter is None else Val(counter, T("i"))

    def local_type(self, name: str, node: ir.Node) -> T:
        """이름의 타입입니다. 대입을 아직 쓰지 않았으면 타입 추론을 따릅니다."""
        found = self.local_types.get(name)
        if found is not None:
            return found
        guess = self.inference.locals.get(name)
        kind = None if guess is None else INFERRED_KINDS.get(guess.kind)
        if kind is None:
            if not self.drafting:
                raise self.fail(node, f"Cannot decide the type of local name {name}")
            kind = "f"
        t = self.local_types[name] = T(kind, lane=name in self.facts.locals)
        return t

    def bind_local(self, name: str, value: Val, node: ir.Node) -> T:
        """값을 대입할 수 있게 이름의 타입을 정합니다.

        스칼라는 넓히고, 배열과 Record 는 모든 대입이 같은 타입이어야 합니다.
        """
        current = self.local_types.get(name)
        if value.t.scalar:
            t = value.t if current is None or not current.scalar else self.common_type(current, value.t, node)
            # 컴파일하지 않은 갈래가 수를 대입하는 이름도 수입니다(:meth:`as_inferred`).
            t = self.as_inferred(Val("", t), self.inferred_local(name)).t
            t = dataclasses.replace(t, lane=name in self.facts.locals)
        elif value.t.kind in ("array", "record"):
            t = value.t
            if current is not None and current.scalar and not self.drafting:
                raise self.fail(node, f"Local name {name} is assigned both a scalar and an array")
            if current is not None and not current.scalar and current != t:
                raise self.fail(node, f"Local name {name} is assigned arrays or Records of different shapes")
        else:
            raise self.fail(node, f"This value cannot be assigned to local name {name} ({value.t.kind})")
        self.local_types[name] = t
        return t

    def inferred_local(self, name: str) -> ValueType | None:
        """타입 추론이 정한 지역 이름의 타입입니다. 함수가 돌려주는 값의 이름이면 반환 타입입니다."""
        if name == ir.RESULT:
            return self.inference.returns if isinstance(self.definition, ir.Function) else None
        return self.inference.locals.get(name)

    @functools.cached_property
    def _assigned_once(self) -> frozenset[str]:
        """본문의 한 곳에서만 대입하는 지역 이름입니다."""
        counts = Counter(ir.assigned_names(self.definition.body))
        parameters = self.definition.parameters if isinstance(self.definition, ir.Function) else ()
        return frozenset(name for name, count in counts.items() if count == 1).difference(parameters)

    @contextlib.contextmanager
    def constant_names(self) -> Iterator[None]:
        outer, self._reads_constants = self._reads_constants, True
        try:
            yield
        finally:
            self._reads_constants = outer

    def assign_local(self, name: str, value: Val, node: ir.Node) -> None:
        t = self.bind_local(name, value, node)
        if t.scalar:
            if value.t.lane and not t.lane:
                raise self.fail(node, f"A lane value is assigned to the non-lane local name {name}")
            self.assign(f"L_{name}", t, self.cast(value, t).code)
        else:
            self.line(f"L_{name} = {value.code};")
        self.bound(name)

    def bound(self, name: str) -> None:
        """이름에 값을 대입했습니다. 준비 프로그램이 대입하지 않은 이름을 읽는지 확인하는 데 씁니다."""

    # ---- 문장 ------------------------------------------------------------------------------------

    def statements(self, body: Iterable[ir.Node]) -> None:
        """블록 하나입니다."""
        with self.fills.block():
            for node in body:
                self.statement(node)

    def statement(self, node: ir.Node) -> None:
        method = getattr(self, f"stmt_{ir.kind_name(node)}", None)
        if method is None:
            raise self.fail(node, f"This statement cannot be compiled: {type(node).__name__}")
        self.fills.settle(node, masked=self.divergent)
        method(node)

    def stmt_guarded(self, node: ir.Guarded) -> None:
        self.statements(node.body)

    def stmt_assign(self, node: ir.Assign) -> None:
        match node:
            case ir.Assign(target=ir.Local() as target, value=ir.Call(function="numpy.zeros") as made):
                self.make_zeros(target, made)
            case ir.Assign(target=ir.Local(name=name)):
                value = self.expr(node.value)
                if value.known and name in self._assigned_once:
                    self._constants[name] = value
                self.assign_local(name, value, node)
            case ir.Assign(target=ir.Field() as target):
                self.assign_field(target, self.expr(node.value), node)
            case ir.Assign(target=ir.Index() as target):
                self.assign_items(target, self.expr(node.value), node)
            case _:
                raise self.fail(node, "the assignment target is not a local name, an index or a field")

    def stmt_aug_assign(self, node: ir.AugAssign) -> None:
        """`x += v` 같은 증분 대입입니다. 파이썬처럼 지금 값을 읽은 뒤에 `v` 를 계산합니다."""
        match node.target:
            case ir.Local(name=name) as target:
                self.assign_local(name, self._updated(self.expr(target), node), node)
            case ir.Field() as target:
                record, field = self.target_field(target, node)
                if field.shape:
                    raise self.fail(node, "an augmented assignment to an array field cannot be compiled")
                self.store_field(record, field, self._updated(self.field_value(record, field, node), node), node)
            case ir.Index() as target:
                array = self.target_array(target.value, node)
                items = self.target_items(target, array)
                if ir.selects_element(items):
                    index = self.target_index(array, items, node)
                    self.store(array, index, self._updated(self.load(array, index), node), node)
                else:
                    self.store_slices(array, items, self.expr(node.value), node, op=node.op)
            case _:
                raise self.fail(node, "the augmented assignment target is not a local name, an index or a field")

    def _updated(self, current: Val, node: ir.AugAssign) -> Val:
        current = self.in_order(current)
        return self.in_order(self.binary(node.op, current, self.expr(node.value), node))

    def stmt_effect(self, node: ir.Effect) -> None:
        match node.call:
            case ir.Call(function="uju.put") as call:
                self.put(call)
            case ir.Call(function="uju.carry_into") as call:
                self.carry_into(call)
            case _:
                raise self.fail(node, "only put and carry_into are accepted as statements that discard their value")

    def stmt_fail(self, node: ir.Fail) -> None:
        # 예외의 종류는 `KernelError` 가 앞에 적으므로 여기에는 메시지만 둡니다.
        match node.message:
            case ir.Const(value=str(text)):
                detail = text
            case ir.Text(parts=parts):
                detail = "".join(part if isinstance(part, str) else "{…}" for part in parts)
            case _:
                detail = "raised by the model"
        code = Failure.NOT_IMPLEMENTED if issubclass(node.error, NotImplementedError) else Failure.RUNTIME
        self.raise_if("1", node, code, detail)

    # ---- 배열과 Record 에 쓰기 -------------------------------------------------------------------

    def make_zeros(self, target: ir.Local, call: ir.Call) -> None:
        """`x = np.zeros(…)` 입니다. 0 은 필요할 때 채웁니다(:mod:`uju.compiler.emit.fills`)."""
        t = self.zeros_type(target, call)
        words = math.prod(t.shape) * self.width(t.lane)
        pointer = self.scratch(words)
        self.assign_local(target.name, Val(f"(({c_type(t)}){pointer})", t), call)
        self.fills.add_local(
            pointer,
            target,
            self.definition.body,
            ndim=len(t.shape),
            words=words,
            written_first=target.name in self._written_first,
        )

    def zeros_type(self, target: ir.Local, call: ir.Call) -> T:
        """`np.zeros(…)` 를 대입한 이름의 타입입니다."""
        if not call.args:
            raise self.fail(call, "np.zeros has no shape")
        items = call.args[0].items if isinstance(call.args[0], ir.Pack) else call.args[:1]
        lane = target.name in self.facts.locals
        return T("array", lane=lane, item=self.element_kind(call), shape=self.static_shape(items, call))

    @functools.cached_property
    def _written_first(self) -> frozenset[str]:
        """원소를 모두 쓴 뒤에 읽는 지역 배열입니다."""
        body = self.definition.body
        return frozenset(
            node.target.name
            for node in ir.walk(body)
            if isinstance(node, ir.Assign)
            and isinstance(node.target, ir.Local)
            and isinstance(node.value, ir.Call)
            and node.value.function == "numpy.zeros"
            and written_first(body, node.target.name)
        )

    def target_array(self, target: ir.Node, node: ir.Node) -> Val:
        """쓸 배열입니다."""
        array = self.expr(target)
        if array.t.kind != "array":
            raise self.fail(node, "writes by index to a value that is not an array")
        self.require_writable(array, node)
        return array

    def target_items(self, target: ir.Index, array: Val) -> tuple[ir.Node, ...]:
        """쓸 부분을 고르는, 축마다의 첨자입니다."""
        return target.items

    def target_index(self, array: Val, items: tuple[ir.Node, ...], node: ir.Node) -> Val:
        """쓸 원소의 위치입니다."""
        indices = [self.expr(item) for item in items]
        self.require_indices(array, indices, node)
        return self.element_index(array.t.shape, indices, node)

    def target_field(self, target: ir.Field, node: ir.Node) -> tuple[Val, Field]:
        """쓸 Record 와 필드입니다."""
        record = self.expr(target.value)
        field = self.field_of(record, target.name, node)
        self.require_writable(record, node)
        return record, field

    def assign_items(self, target: ir.Index, value: Val, node: ir.Node) -> None:
        """`x[…] = v` 입니다."""
        array = self.target_array(target.value, node)
        items = self.target_items(target, array)
        if ir.selects_element(items):
            self.store(array, self.target_index(array, items, node), value, node)
            return
        first = isinstance(target.value, ir.Local) and target.value.name in self._written_first
        if first and value.known and covers_array(items, len(array.t.shape)):
            self.line(f"/* fill skipped: {target.value.name} writes the cells it reads first */")
        else:
            self.store_slices(array, items, value, node)

    def assign_field(self, target: ir.Field, value: Val, node: ir.Node) -> None:
        """`rec.F = v` 입니다."""
        record, field = self.target_field(target, node)
        if field.shape:
            self.store_slices(self.field_value(record, field, node), (ir.Whole(node.line),), value, node)
        else:
            self.store_field(record, field, value, node)

    def put(self, call: ir.Call) -> None:
        """`put(배열, *인덱스, 값)` 입니다. 인덱스가 범위 밖이면 쓰지 않습니다."""
        if len(call.args) < 3:
            raise self.fail(call, "put takes an array, indices and a value")
        target, *items, value_node = call.args
        array = self.target_array(target, call)
        indices, value = [self.expr(item) for item in items], self.expr(value_node)
        self.require_indices(array, indices, call)
        index, inside = self.guarded_index(array.t.shape, indices, call)
        self.store(array, index, value, call, inside=inside)

    def carry_into(self, call: ir.Call) -> None:
        """`carry_into(rec, 원본)` 입니다. Record 전체를 복사합니다."""
        target, source = self.arguments(call, 2)
        if target.t.kind != "record":
            raise self.fail(call, "an argument of carry_into is not a Record")
        self.require_writable(target, call)
        self.copy(target, source, call)

    # ---- 자르기 대입 -----------------------------------------------------------------------------

    def store_slices(self, array: Val, items: tuple[ir.Node, ...], value: Val, node: ir.Node, *, op: str = "") -> None:
        """자른 부분에 씁니다. 값은 스칼라이거나 원소 수가 같은 배열입니다. `op` 는 `x[…] += v` 처럼 지금 값과 계산할
        연산입니다."""
        shape = array.t.shape
        if covers_array(items, len(shape)):
            if value.t.scalar and not op and not (array.t.lane and self.divergent):
                self._fill(array, value, node)
                return
            axes: list[Val | Range] = [Range() for _ in shape]
        elif len(items) != len(shape) or any(isinstance(item, ir.Whole) for item in items):
            raise self.fail(node, "the number of axes of the slice assignment differs from the array")
        else:
            axes = [self.axis(item, node) for item in items]
        with self._one_lane(axes, node) as own:
            self._store_region(array, own, value, node, op)

    def _fill(self, array: Val, value: Val, node: ir.Node) -> None:
        """배열의 모든 원소에 스칼라 하나를 씁니다."""
        if value.known and value.t.number and value.const == 0 and math.copysign(1.0, value.const) > 0:
            self.line(f"uju_zero({array.code}, {math.prod(array.t.shape) * self.width(array.t.lane)});")
            return
        with self.block():
            self.copy(array, self.temp(value, "f"), node)

    def axis(self, item: ir.Node, node: ir.Node) -> Val | Range:
        """첨자 하나가 고르는 인덱스나 범위입니다."""
        if not isinstance(item, ir.Slice):
            return self._bound(item, node)
        parts = (item.lower, item.upper, item.step)
        return Range(*(None if part is None else self._bound(part, node) for part in parts))

    def _bound(self, item: ir.Node, node: ir.Node) -> Val:
        """인덱스나 자르기의 경계입니다."""
        return self.temp(self.integer_index(self.expr(item), node), "i")

    @contextlib.contextmanager
    def _one_lane(self, axes: list[Val | Range], node: ir.Node) -> Iterator[list[Val | Range]]:
        """경계가 레인 값이면 레인마다 한 번씩 그 레인만 활성으로 두고 씁니다. 그 레인의 경계를 줍니다."""
        values = [v for axis in axes for v in ([axis] if isinstance(axis, Val) else axis.bounds)]
        if not any(value.t.lane for value in values):
            yield axes
            return
        if not self.lane_def:
            raise self.fail(node, "a slice bound is a lane value")
        lane, saved, divergent = self.fresh("lv"), self.fresh("sv"), self.divergent

        def own(value: Val | None) -> Val | None:
            return Val(f"{value.code}[{lane}]", T("i")) if value is not None and value.t.lane else value

        self.line(f"uju_vi {saved} = act;")
        self.divergent = True
        with self.block(f"UJU_LANES({lane}) if ({saved}[{lane}])"):
            self.line(f"act = uju_splat_i(0); act[{lane}] = -1;")
            yield [own(a) if isinstance(a, Val) else Range(own(a.lower), own(a.upper), own(a.step)) for a in axes]
        self.divergent = divergent
        self.line(f"act = {saved};")

    def _store_region(self, array: Val, axes: list[Val | Range], value: Val, node: ir.Node, op: str) -> None:
        """축마다 인덱스 하나이거나 범위인 부분에 씁니다."""
        with self.block():
            loops: list[tuple[str, str]] = []
            parts: list[str] = []
            for axis, (chosen, n) in enumerate(zip(axes, array.t.shape, strict=True)):
                if isinstance(chosen, Val):
                    detail = f"index out of bounds for axis {axis} with size {n}"
                    code = self.checked("wrap", f"{chosen.code}, {n}", node, detail, lane=False)
                    parts.append(self.temp(Val(code, T("i")), "w").code)
                else:
                    count, element = self.open_range(chosen, n, node)
                    loops.append((self.fresh("k"), count))
                    parts.append(element(loops[-1][0]))
            place = flatten(parts, array.t.shape)
            source = self.spread(value, loops, node)
            with contextlib.ExitStack() as nested:
                for counter, count in loops:
                    nested.enter_context(self.block(f"for (int64_t {counter} = 0; {counter} < {count}; {counter}++)"))
                element = source()
                if op:
                    element = self.element_binary(op, self.load(array, place), element, node)
                self.store(array, place, element, node)

    def element_binary(self, op: str, left: Val, right: Val, node: ir.Node) -> Val:
        """배열의 원소마다 하는 이항 연산입니다."""
        return self.binary(op, left, right, node)

    def spread(self, value: Val, loops: list[tuple[str, str]], node: ir.Node) -> Callable[[], Val]:
        """자른 부분의 원소 하나에 쓸 값을 만드는 함수입니다. `loops` 는 자른 축마다의 카운터와 횟수입니다.

        numpy 처럼 뒤의 축부터 맞추고, 길이가 1 인 축은 되풀이합니다. 길이가 다르면 실패합니다.
        """
        if value.t.scalar:
            # 자른 부분에 값을 쓰는 동안 값이 달라지지 않게 먼저 계산합니다.
            value = self.temp(value)
            return lambda: value
        if value.t.kind != "array":
            raise self.fail(node, "assigns a non-array value to a slice")
        shape = value.t.shape
        while len(shape) > len(loops) and shape[0] == 1:
            shape = shape[1:]
        if len(shape) > len(loops):
            raise self.fail(node, "assigns an array to a slice of fewer dimensions")
        parts: list[str] = []
        for (counter, count), n in zip(loops[len(loops) - len(shape) :], shape, strict=True):
            if n != 1:
                detail = f"could not broadcast input array of shape {value.t.shape} into the slice"
                self.raise_if(f"{count} != {n}", node, Failure.VALUE, detail)
            parts.append("0" if n == 1 else counter)
        place = flatten(parts, shape)
        return lambda: self.load(value, place)

    def open_range(self, bounds: Range, n: int | str, node: ir.Node) -> tuple[str, Callable[[str], str]]:
        """길이가 `n` 인 축에서 범위가 고르는 인덱스의 수와, 몇 번째인지를 받아 인덱스의 C 식을 만드는 함수입니다."""
        start, step, count = (self.fresh(prefix) for prefix in ("a", "s", "n"))
        lower, upper = ("INT64_MIN" if part is None else part.code for part in (bounds.lower, bounds.upper))
        self.line(f"int64_t {start}, {step} = {'1' if bounds.step is None else bounds.step.code};")
        detail = "slice step cannot be zero"
        if self.lane_def and bounds.step is not None and not bounds.step.known:
            # 남은 레인이 없으면 간격이 0 이어도 실패하지 않습니다.
            self.raise_if(f"{step} == 0", node, Failure.VALUE, detail)
            self.line(f"{step} += {step} == 0;")
        site = self.site(node, detail)
        open_ends = f"{int(bounds.lower is None)}, {int(bounds.upper is None)}"
        self.line(f"int64_t {count} = uju_slice(ctx, {lower}, {upper}, {step}, {n}, {open_ends}, {site}, &{start});")
        return count, lambda k: f"({start} + {k} * {step})"

    # ---- return ----------------------------------------------------------------------------------

    def expr_return_slot(self, node: ir.ReturnSlot) -> Val:
        """`return_value(…)` 입니다. 반환값을 쓰는 곳을 가리킵니다."""
        shape = self.shape
        if shape.scalar:
            raise self.fail(node, "return_value() in a definition that returns a scalar cannot be compiled")
        if node.record is not (None if shape.record is None else shape.record.cls):
            raise self.fail(node, "the Record of return_value differs from the return annotation")
        return self.return_storage

    @functools.cached_property
    def return_storage(self) -> Val:
        t = T.of(self.shape, lane=self.lane_def)
        return Val("R" if t.kind == "record" else f"(({c_type(t)})R)", t)

    @functools.cached_property
    def _return_aliases(self) -> frozenset[str]:
        """반환값을 쓰는 곳만 가리키는 지역 이름입니다."""
        times = Counter(ir.assigned_names(self.definition.body))
        return frozenset(name for name in return_names(self.definition.body) if times[name] == 1)

    def stmt_return(self, node: ir.Return) -> None:
        match node.value:
            case None | ir.Const(value=None):
                pass
            case ir.Node() as value if self.shape.scalar:
                self._return_scalar(self.expr(value), node)
            case ir.Local(name=name) if name in self._return_aliases:
                pass
            case ir.Node() as value:
                self.return_whole(self.expr(value), node)
        self.leave()

    def return_whole(self, value: Val, node: ir.Node) -> None:
        """배열이나 Record 를 반환합니다. 스칼라이면 모든 원소가 그 값인 배열입니다."""
        if value.code != self.return_storage.code:
            self.copy(self.return_storage, value, node)

    def _return_scalar(self, value: Val, node: ir.Node) -> None:
        kind = self.shape.kind
        if not value.t.scalar or (kind == "s") != (value.t.kind == "s"):
            raise self.fail(node, "returns a value of a kind different from the return annotation")
        if kind == "i" and value.t.kind == "f":
            value = self.cast_int(value, node)
        self.assign("*R", T(kind, lane=self.lane_def), self.to_leaf(value, kind, lane=self.lane_def).code)

    def leave(self) -> None:
        """본문을 끝냅니다. 활성 레인만 끝낼 때는 남은 레인이 있으면 계속합니다."""
        restore = self._leave_tries(0)
        if self.divergent:
            self.line("done |= act; act = uju_splat_i(0);")
            self.line(f"if (!uju_any({self.live} & ~done)) {{ {restore}goto L_end; }}")
        else:
            self.line(f"{restore}goto L_end;")

    def _leave_tries(self, outer: int) -> str:
        """`try` 의 본문에서 나가기 전에 복귀 지점을 되돌리는 C 문장입니다. 바깥의 `outer` 개는 나가지 않습니다."""
        return f"memcpy(ctx->jmp, {self._tries[outer]}, sizeof(jmp_buf)); " if len(self._tries) > outer else ""

    # ---- if --------------------------------------------------------------------------------------

    def stmt_if(self, node: ir.If) -> None:
        test = self.truth(self.expr(node.test))
        if test.known:
            self.statements(node.body if test.const else node.orelse)
        elif test.t.lane:
            self._lane_if(test.code, node)
        else:
            branches = self.fills.branches(node)
            with self.block(f"if ({test.code})"), branches.arm():
                self.statements(node.body)
            with self.otherwise(), branches.arm():
                self.statements(node.orelse)
            branches.close()

    def _lane_if(self, mask: str, node: ir.If) -> None:
        """조건이 레인마다 다른 `if` 입니다. 두 갈래를 각자의 활성 레인으로 실행합니다."""
        branches = self.fills.branches(node)
        branches.flush_shared()
        saved, chosen, divergent = self.fresh("sv"), self.fresh("c"), self.divergent
        self.line(f"uju_vi {saved} = act, {chosen} = {mask} & act;")
        self.divergent = True
        for arm, active in ((node.body, chosen), (node.orelse, f"{self._remaining(saved)} & ~{chosen}")):
            if arm:
                self.line(f"act = {active};")
                with self.block("if (uju_any(act))"), branches.lane_arm():
                    self.statements(arm)
        self.line(f"act = {self._remaining(saved)};")
        arms = (*node.body, *node.orelse)
        self.divergent = divergent or ir.has_return(arms) or ir.breaks_out(arms)

    def _remaining(self, saved: str) -> str:
        """문장 앞의 활성 레인 `saved` 가운데 `return` 이나 `break` 하지 않은 레인입니다."""
        left = self._loops[-1].left if self._loops else None
        return f"{saved} & ~done" + (f" & ~{left}" if left else "")

    # ---- 루프 ------------------------------------------------------------------------------------

    def stmt_break(self, node: ir.Break) -> None:
        if not self._loops:
            raise self.fail(node, "break outside a loop")
        loop = self._loops[-1]
        if loop.left is not None and self.divergent:
            self.line(f"{loop.left} |= act; act = uju_splat_i(0);")
        else:
            self.line(f"{self._leave_tries(loop.tries)}break;")

    def _loop_body(self, body: tuple[ir.Node, ...], left: str | None) -> None:
        divergent = self.divergent
        self._loops.append(_Loop(left, len(self._tries)))
        with self.fills.loop():
            self.statements(body)
        self._loops.pop()
        self.divergent = divergent

    @contextlib.contextmanager
    def _lane_loop(self, node: ir.ForRange | ir.While | ir.Gather) -> Iterator[tuple[str, str]]:
        """레인마다 도는 횟수가 다른 루프입니다. 루프 앞의 활성 레인과, 루프를 나간 레인을 적는 C 이름을 줍니다."""
        if not self.lane_def:
            raise self.fail(node, "a lane loop is inside a policy-constant definition")
        saved, left, divergent = self.fresh("sv"), self.fresh("brk"), self.divergent
        self.line(f"uju_vi {saved} = act, {left} = uju_splat_i(0);")
        self.divergent = True
        yield saved, left
        self.line(f"act = {self._remaining(saved)};")
        self.divergent = divergent or (not isinstance(node, ir.Gather) and ir.has_return(node.body))

    def stmt_while(self, node: ir.While) -> None:
        if id(node) not in self.facts.masked_loops:
            with self.block("for (;;)"):
                self.line(f"if (!{self.truth(self.expr(node.test)).code}) break;")
                self._loop_body(node.body, None)
            return
        with self._lane_loop(node) as (saved, left), self.block("for (;;)"):
            self.line(f"act = {saved} & ~{left} & ~done;")
            self.line("if (!uju_any(act)) break;")
            chosen = self.fresh("c")
            mask = self.lane_mask(self.expr(node.test))
            self.line(f"uju_vi {chosen} = {mask};")
            self.line(f"{left} |= act & ~{chosen}; act &= {chosen};")
            self.line("if (!uju_any(act)) break;")
            self._loop_body(node.body, left)

    def stmt_for_range(self, node: ir.ForRange) -> None:
        with self.each(node) as left:
            self._loop_body(node.body, left)

    def each(self, node: ir.ForRange | ir.Gather) -> contextlib.AbstractContextManager[str | None]:
        """범위를 도는 루프를 열고 루프 변수에 값을 넣습니다. 루프를 나간 레인을 적는 C 이름을 줍니다."""
        bounds = []
        for part in (node.start, node.stop, node.step):
            value = self.expr(part)
            if value.t.kind not in ("i", "b"):
                raise self.fail(node, "an argument of range is not an integer")
            bounds.append(self.to_kind(value, "i"))
        t = self.bind_local(node.var, Val("0", T("i")), node)
        return (self._lane_for if id(node) in self.facts.masked_loops else self._plain_for)(node, bounds, t)

    @contextlib.contextmanager
    def _plain_for(self, node: ir.ForRange | ir.Gather, bounds: list[Val], t: T) -> Iterator[None]:
        start, stop, step = (self.temp(value, "r") for value in bounds)
        self._require_step(f"{step.code} == 0", step, node)
        k = self.fresh("k")
        if step.known:
            inside = f"{k} {'<' if step.const > 0 else '>'} {stop.code}"
        else:
            inside = f"({step.code} > 0 ? {k} < {stop.code} : {k} > {stop.code})"
        name, outer = node.var, self._counters.copy()
        with self.block(f"for (int64_t {k} = {start.code}; {inside}; {k} += {step.code})"):
            self.assign(f"L_{name}", t, self.cast(Val(k, T("i")), t).code)
            self.bound(name)
            if t.lane and t.kind == "i" and name not in _assigned_inside(node):
                self._counters[name] = k
            yield None
        self._counters = outer

    @contextlib.contextmanager
    def _lane_for(self, node: ir.ForRange | ir.Gather, bounds: list[Val], t: T) -> Iterator[str]:
        with self._lane_loop(node) as (saved, left):
            start, stop, step = (self.temp(self.to_lane(value), "r").code for value in bounds)
            self._require_step(f"uju_any(({step} == 0) & act)", bounds[2], node)
            count, longest, j = self.fresh("n"), self.fresh("m"), self.fresh("j")
            self.line(f"uju_vi {count} = uju_range_len({start}, {stop}, {step});")
            self.line(f"int64_t {longest} = uju_hmax({count} & act);")
            with self.block(f"for (int64_t {j} = 0; {j} < {longest}; {j}++)"):
                self.line(f"act = {saved} & ~{left} & ~done & (uju_splat_i({j}) < {count});")
                self.line("if (!uju_any(act)) break;")
                value = Val(f"({start} + uju_splat_i({j}) * {step})", T("i", lane=True))
                self.assign(f"L_{node.var}", t, self.cast(value, t).code)
                yield left

    def _require_step(self, is_zero: str, step: Val, node: ir.Node) -> None:
        if not step.known or step.const == 0:
            self.raise_if(is_zero, node, Failure.VALUE, "range() arg 3 must not be zero")

    # ---- try -------------------------------------------------------------------------------------

    def stmt_try(self, node: ir.Try) -> None:
        """`try` 입니다. 본문이 실패하면 실패 코드가 잡는 예외에 해당하는지 보고 처리 블록을 실행합니다.

        실패는 `longjmp` 로 돌아오므로, 본문 앞에서 바깥의 복귀 지점을 저장하고 새로 정합니다. 레인마다 다르게 실패할 수
        있는 본문은 컴파일하지 않습니다(:mod:`uju.compiler.lanetry`).
        """
        self.fills.flush_all()
        saved, code = self.fresh("jb"), self.fresh("ec")
        restore = f"memcpy(ctx->jmp, {saved}, sizeof(jmp_buf));"
        caught = " || ".join(
            f"{code} == {failure}"
            for failure, error in sorted(CATCHABLE.items())
            if any(issubclass(error, kind) for kind in node.catches)
        )
        with self.block():
            self.line(f"jmp_buf {saved};")
            self.line(f"memcpy({saved}, ctx->jmp, sizeof(jmp_buf));")
            with self.block("if (setjmp(ctx->jmp) == 0)"):
                self._tries.append(saved)
                self.statements(node.body)
                self._tries.pop()
                self.fills.flush_all(nested=True)
                self.line(restore)
            with self.otherwise():
                self.line(restore)
                host = f"ctx->fail->code == {Failure.HOST}"
                self.line(f"const int64_t {code} = {host} ? ctx->fail->ints[0] : ctx->fail->code;")
                self.line(f"if (!({caught or '0'})) longjmp(ctx->jmp, 1);")
                self.statements(node.handler)
                self.fills.flush_all(nested=True)


def _assigned_inside(loop: ir.ForRange | ir.Gather) -> list[str]:
    """루프의 본문이 대입하는 이름입니다."""
    return [] if isinstance(loop, ir.Gather) else ir.assigned_names(loop.body)
