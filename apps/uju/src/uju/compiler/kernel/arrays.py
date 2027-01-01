"""커널의 배열 연산입니다. 배열끼리의 사칙연산과 비교, 자르기, 배열을 담는 지역 이름을 옮깁니다.

**계산한 배열.** 배열을 만드는 식의 값은 :class:`Elements` 입니다. 메모리에 있는 배열이 아니라 원소 하나를 계산하는 C 식을
만드는 함수를 가집니다. `a * b + c` 는 중간 배열을 만들지 않고, 값을 쓰는 곳에서 원소마다 한 번에 계산합니다.

**길이.** 배열의 가장 큰 길이는 컴파일할 때 정해져 있어야 합니다. `x[t:]` 처럼 자른 배열은 길이가 실행할 때 정해집니다.
그 길이는 모든 시나리오가 같아야 합니다.

**지역 이름.** 계산한 배열을 대입하는 이름은 작업 공간에 자기 저장소를 가지고, 대입할 때마다 원소를 그곳에 복사합니다. 어느
이름이 저장소를 가지는지는 :mod:`uju.compiler.arraynames` 가 정합니다.

늘려 맞추기(broadcast)와 자료형은 numpy 와 같습니다. 배열의 정수를 0 으로 나누면 numpy 처럼 0 입니다.
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import math
from collections.abc import Callable, Iterable, Iterator, Sequence

import numpy as np

from ...ir import nodes as ir
from ..arraynames import SharedArrayError, owning_names
from ..emit.gathers import Gathers
from ..emit.statements import Range
from ..emit.storage import flatten
from ..emit.values import T, Val, c_type, declare, leaf_type, wider_kind
from ..failures import CompileError, Failure
from ..zerofill import covers_array, return_names

#: 배열의 정수 나눗셈입니다. 0 으로 나누면 0 이고 실패하지 않습니다.
_WHOLE_DIVISIONS = {"//": "np_floordiv", "%": "np_mod"}
#: bool 끼리 계산해도 정수인 연산입니다.
_WHOLE_RESULTS = frozenset({"-", "//", "%", "**"})
#: numpy 가 배열의 거듭제곱을 다른 연산으로 바꾸는 지수입니다.
_SIMPLE_POWERS = (2.0, 0.5, -1.0, 1.0, 0.0)
#: numpy 자료형의 종류마다의 원소의 종류입니다. 상수로 채운 배열이 씁니다.
_CONSTANT_KINDS = {"f": "f", "i": "i", "b": "b"}
#: 배열에서 읽는 속성입니다.
_ATTRIBUTES = frozenset({"shape", "size", "ndim", "T"})

type Index = Sequence[str]


@dataclasses.dataclass(frozen=True)
class Elements(Val):
    """계산한 배열입니다. `t.shape` 는 축마다의 가장 큰 길이입니다."""

    #: 축마다의 인덱스를 나타내는 C 식을 받아, 그 원소를 지금 쓰는 자리에서 계산합니다.
    at: Callable[[Index], Val] = dataclasses.field(kw_only=True)
    #: 축마다의 길이를 나타내는 C 식입니다. 컴파일할 때 알면 정수입니다.
    counts: tuple[str, ...] = dataclasses.field(kw_only=True)
    #: 원소가 메모리에 C 순서로 붙어 있으면 그 시작을 가리키는 C 이름입니다.
    memory: str = ""
    #: 원소를 만들 때 지역 배열의 다른 위치를 읽을 수 있는지입니다. 거짓이면 같은 위치만 읽습니다.
    moved: bool = False

    @property
    def fixed(self) -> bool:
        """길이를 컴파일할 때 아는지입니다."""
        return self.counts == _static(self.t.shape)

    @property
    def total(self) -> str:
        """원소의 수를 나타내는 C 식입니다."""
        return str(math.prod(self.t.shape)) if self.fixed else " * ".join(self.counts)


@dataclasses.dataclass(frozen=True)
class Part(Val):
    """`x[i]` 처럼 배열의 앞 축을 골라 얻은 배열입니다. 원래 배열의 한 부분을 가리킵니다."""


def is_array(value: Val) -> bool:
    """배열인지입니다. 메모리에 있는 배열과 계산한 배열이 있습니다."""
    return value.t.kind in ("array", "elements")


class Arrays(Gathers):
    """배열을 다루는 식과 문장입니다."""

    def __init__(self, *args, **kwargs) -> None:
        #: 식으로 계산한 배열을 담는 지역 이름입니다.
        self._computed: set[str] = set()
        #: 길이가 실행할 때 정해지는 배열을 담는 지역 이름입니다.
        self.resized: set[str] = set()
        #: 타입을 찾는 중인 지역 이름입니다.
        self._learning: set[str] = set()
        #: 함수가 인자로 받은 배열입니다. 정의에는 없습니다.
        self.given: dict[str, Elements] = {}
        super().__init__(*args, **kwargs)

    def reset(self) -> None:
        super().reset()
        arrays = {name for name, t in self.local_types.items() if not t.scalar} | self.given.keys()
        try:
            #: 자기 저장소를 가지는 지역 이름과, 이름마다 가리킬 수 있는 저장소입니다.
            self._owners, self._places = owning_names(self.definition, arrays, self._computed, self.facts, self.given)
        except SharedArrayError as error:
            names = ", ".join(error.names)
            raise self.fail(
                None,
                f"an array is changed while another name or definition still reads it ({names}); "
                "copy it first with np.copy(…)",
            ) from None

    def decided(self) -> object:
        return super().decided(), frozenset(self._computed), frozenset(self.resized)

    # ---- 계산한 배열 -----------------------------------------------------------------------------

    def elements(self, value: Val, node: ir.Node) -> Elements:
        """배열을 원소마다의 식으로 바꿉니다. 튜플 상수는 그 값을 담은 배열입니다."""
        if isinstance(value, Elements):
            return value
        if value.t.kind == "tuple":
            return self.table(value.const, node)
        if value.t.kind != "array":
            raise self.fail(node, f"an array is required here, not a value of kind {value.t.kind}")
        name = value.code
        if not name.isidentifier():
            name = self.fresh("p")
            self.line(f"{declare(value.t, name)} = {value.code};")
        return self.in_memory(name, value.t, moved=isinstance(value, Part))

    def in_memory(self, name: str, t: T, counts: tuple[str, ...] | None = None, *, moved: bool = False) -> Elements:
        """메모리에 C 순서로 붙어 있는 배열입니다."""
        counts = counts or _static(t.shape)
        array = Val(name, dataclasses.replace(t, kind="array"))
        return Elements(
            name,
            dataclasses.replace(t, kind="elements"),
            at=lambda index: self.load(array, flatten(index, counts)),
            counts=counts,
            memory=name,
            moved=moved,
        )

    def table(self, rows: object, node: ir.Node, item: str = "") -> Elements:
        """상수로 채운 배열입니다. 원소의 종류는 `item` 이고, 적지 않으면 값의 종류입니다."""
        try:
            values = np.array(rows)
            item = item or _CONSTANT_KINDS[values.dtype.kind]
        except (ValueError, KeyError):
            raise self.fail(node, "an array holds numbers in rows of the same length") from None
        codes = [self.to_kind(self.constant(value), item).code for value in values.ravel().tolist()]
        name = self.fresh("tab")
        self.line(f"static const {leaf_type(item)} {name}[{max(values.size, 1)}] = {{{', '.join(codes) or '0'}}};")
        return self.in_memory(name, T("array", item=item, shape=values.shape))

    def computed(
        self,
        shape: tuple[int, ...],
        at: Callable[[Index], Val],
        *,
        counts: tuple[str, ...] | None = None,
        moved: bool = False,
    ) -> Elements:
        """원소를 만드는 함수로 배열을 만듭니다. 원소의 종류는 한 번 불러 보고 정합니다."""
        with self.discarded():
            sample = at(["0"] * len(shape)).t
        t = T("elements", lane=sample.lane, item=sample.kind, shape=shape)
        return Elements("", t, at=at, counts=counts or _static(shape), moved=moved)

    def elementwise(self, compute: Callable[..., Val], operands: Sequence[Val], node: ir.Node) -> Val:
        """원소마다 `compute` 를 적용합니다. 스칼라는 모든 원소에 씁니다. 배열이 없으면 `compute` 의 값 그대로입니다."""
        if not any(map(is_array, operands)):
            return compute(*operands)
        parts = [self.temp(value) if value.t.scalar else self.elements(value, node) for value in operands]
        arrays = [part for part in parts if isinstance(part, Elements)]
        shape, counts = self._stretched(arrays, node)
        parts = [self._spared(part, counts, node) if isinstance(part, Elements) else part for part in parts]

        def element(part: Val, index: Index) -> Val:
            return part.at(_aligned(index, part.counts, counts)) if isinstance(part, Elements) else part

        return self.computed(
            shape,
            lambda index: compute(*(element(part, index) for part in parts)),
            counts=counts,
            moved=any(part.moved or part.counts != counts for part in arrays),
        )

    def _spared(self, part: Elements, counts: tuple[str, ...], node: ir.Node) -> Elements:
        """늘려서 되풀이해 쓰는 배열은 원소를 한 번만 계산하게 메모리에 둡니다."""
        repeated = part.counts != counts and math.prod(part.t.shape) > 1
        return self.stored(part, node) if repeated else part

    def _stretched(self, arrays: list[Elements], node: ir.Node) -> tuple[tuple[int, ...], tuple[str, ...]]:
        """배열들의 길이를 뒤의 축부터 맞춘 모양과 길이입니다. 길이가 1 인 축은 늘립니다."""
        shape, counts = [], []
        for axis in range(-max(len(part.t.shape) for part in arrays), 0):
            length, count = 1, "1"
            for part in arrays:
                if axis < -len(part.t.shape) or part.counts[axis] in (count, "1"):
                    continue
                size, own = part.t.shape[axis], part.counts[axis]
                if count == "1":
                    length, count = size, own
                elif own.isdigit() and count.isdigit():
                    raise self.fail(node, f"arrays of lengths {count} and {own} cannot be combined")
                else:
                    detail = "operands could not be broadcast together"
                    self.raise_if(f"{count} != {own} && {count} != 1 && {own} != 1", node, Failure.VALUE, detail)
                    longer = self.temp(Val(f"({count} == 1 ? {own} : {count})", T("i")), "n")
                    length, count = max(length, size), longer.code
            shape.append(length)
            counts.append(count)
        return tuple(shape), tuple(counts)

    # ---- 메모리에 쓰기 ---------------------------------------------------------------------------

    @contextlib.contextmanager
    def over(self, counts: Iterable[str]) -> Iterator[list[str]]:
        """모든 원소를 C 순서로 돕니다. 축마다의 인덱스를 줍니다."""
        with contextlib.ExitStack() as nested:
            yield ["0" if count == "1" else nested.enter_context(self.counted(count)) for count in counts]

    @contextlib.contextmanager
    def every_lane(self) -> Iterator[None]:
        """새 배열에 쓰는 동안입니다. 남길 값이 없으므로 활성이 아닌 레인에도 씁니다."""
        divergent, self.divergent = self.divergent, False
        yield
        self.divergent = divergent

    def new_array(self, t: T) -> Val:
        """작업 공간의 새 배열입니다. 원소의 값은 정해져 있지 않습니다."""
        t = T("array", lane=t.lane, item=t.item, shape=t.shape)
        name = self.fresh("p")
        self.line(f"{declare(t, name)} = {self._place(t)};")
        return Val(name, t)

    def _place(self, t: T) -> str:
        """작업 공간에서 배열을 둘 곳을 가리키는 C 식입니다."""
        return f"({c_type(t)}){self.scratch(math.prod(t.shape) * self.width(t.lane))}"

    def stored(self, value: Val, node: ir.Node) -> Elements:
        """메모리에 C 순서로 붙어 있는 배열로 만듭니다."""
        source = self.elements(value, node)
        return source if source.memory else self.copied(source, node)

    def copied(self, source: Elements, node: ir.Node, item: str = "") -> Elements:
        """원소를 작업 공간의 새 배열에 복사합니다. `item` 이 있으면 원소를 그 종류로 바꿉니다."""
        t = dataclasses.replace(source.t, item=item or source.t.item)
        array = self.new_array(t)
        with self.over(source.counts) as index, self.every_lane():
            value = self._as_item(source.at(index), array.t.item, node)
            self.store(array, flatten(index, source.counts), value, node)
        return self.in_memory(array.code, array.t, source.counts)

    def _as_item(self, value: Val, item: str, node: ir.Node) -> Val:
        """원소를 다른 종류로 바꿉니다. 실수를 정수로 바꾸면 소수점 아래를 버립니다."""
        if item == "b":
            return self.truth(value)
        return self.int_of(value, node) if (value.t.kind, item) == ("f", "i") else value

    def write(self, target: Val, value: Val, node: ir.Node) -> None:
        """메모리에 있는 배열 전체에 씁니다. 모양이 같아야 합니다."""
        source, shape = self.elements(value, node), target.t.shape
        if not source.fixed:
            raise self.fail(node, "the length of the array is not fixed; put it in a part of an np.zeros(…) array")
        if source.t.shape != shape:
            raise self.fail(node, f"an array of shape {source.t.shape} is put where the shape is {shape}")
        with self.over(source.counts) as index:
            self.store(target, flatten(index, shape), source.at(index), node)

    def copy(self, target: Val, source: Val, node: ir.Node) -> None:
        if isinstance(source, Elements) and target.t.kind == "array":
            self.write(target, source, node)
        else:
            super().copy(target, source, node)

    def return_whole(self, value: Val, node: ir.Node) -> None:
        # 반환할 곳을 `return_value()` 로 이미 쓰고 있으면, 그곳의 다른 위치를 읽으면서 덮어쓰지 않게 먼저 복사합니다.
        if isinstance(value, Elements) and value.moved and return_names(self.definition.body):
            value = self.copied(value, node)
        super().return_whole(value, node)

    def _apart(self, value: Val, node: ir.Assign | ir.AugAssign, *, whole: bool) -> Val:
        """대입하는 동안 달라지지 않는 배열입니다. 쓰는 배열을 읽는 값이면 먼저 메모리에 복사합니다.

        `whole` 은 배열 전체에 쓰는지입니다. 그러면 같은 위치의 원소만 읽는 값은 복사하지 않아도 됩니다.
        """
        target = ir.base_of(node.target)
        if not is_array(value) or not isinstance(target, ir.Local):
            return value
        moved = value.moved if isinstance(value, Elements) else isinstance(value, Part)
        written = self._places.get(target.name, frozenset())
        for name in {part.name for part in ir.walk(node.value) if isinstance(part, ir.Local)}:
            if name == target.name and whole and not moved:
                continue
            if name == target.name or self._places.get(name, frozenset()) & written:
                return self.copied(self.elements(value, node), node)
        return value

    # ---- 연산 ------------------------------------------------------------------------------------

    def unary(self, op: str, operand: Val, node: ir.Node) -> Val:
        if is_array(operand) and operand.t.item == "b":
            raise self.fail(node, f"unary {op} on a bool array; negate it with ~")
        compute = functools.partial(super().unary, op, node=node)
        return self.elementwise(compute, [operand], node)

    def binary(self, op: str, left: Val, right: Val, node: ir.Node) -> Val:
        if not (is_array(left) or is_array(right)):
            return super().binary(op, left, right, node)
        if item_kind(left) == item_kind(right) == "b":
            sides = [f"a bool{' array' * is_array(side)}" for side in (left, right)]
            if op == "-":
                raise self.fail(node, f"{sides[0]} minus {sides[1]}; compare them with !=")
            if op == "+":
                # numpy 는 「또는」으로 계산합니다. 값 하나의 bool 끼리는 더하면 수라서, 어느 뜻인지 적게 합니다.
                advice = "combine them with |, or turn one into numbers with np.where(…, 1, 0)"
                raise self.fail(node, f"{sides[0]} plus {sides[1]}; {advice}")
            if op == "*":
                op = "&"
        return self.elementwise(functools.partial(self.element_binary, op, node=node), [left, right], node)

    def element_binary(self, op: str, left: Val, right: Val, node: ir.Node) -> Val:
        # 스칼라의 연산과 다른 것만 따로 계산합니다.
        if op in _WHOLE_DIVISIONS and "f" not in (left.t.kind, right.t.kind):
            return self.same_kind(_WHOLE_DIVISIONS[op], "i", left, right)
        if op == "**" and right.known and left.t.kind == "f" and right.const in _SIMPLE_POWERS:
            return self._simple_power(self.temp(left), float(right.const))
        return super().binary(op, left, right, node)

    def _simple_power(self, base: Val, power: float) -> Val:
        """numpy 가 `pow` 를 부르지 않는 거듭제곱입니다."""
        if power == 0.5:
            return self.same_kind("np_sqrt", "f", base)
        one = self.cast(self.constant(1.0), base.t).code
        codes = {2.0: f"({base.code} * {base.code})", 1.0: base.code, 0.0: one, -1.0: f"({one} / {base.code})"}
        return Val(codes[power], base.t)

    def same_kind(self, function: str, kind: str, *values: Val, result: str = "") -> Val:
        """인자를 모두 `kind` 로 바꿔 부르는, 실패하지 않는 런타임 함수입니다. 결과의 종류는 `result` 입니다."""
        t = T(kind, lane=any(value.t.lane for value in values))
        arguments = ", ".join(self.cast(value, t).code for value in values)
        return Val(f"uju_{'v' if t.lane else ''}{function}({arguments})", T(result or kind, lane=t.lane))

    def compare(self, op: str, left: Val, right: Val, node: ir.Node) -> Val:
        compute = functools.partial(super().compare, op, node=node)
        return self.elementwise(compute, [left, right], node)

    def number(self, value: Val, node: ir.Call) -> Val:
        if is_array(value):
            raise self.fail(node, f"{node.function} takes a number, not an array; use the numpy function for arrays")
        return super().number(value, node)

    def truth(self, value: Val) -> Val:
        if is_array(value):
            raise self.fail(None, "an array is used as a condition; use np.any(…) or np.all(…)")
        return super().truth(value)

    def expr_choose(self, node: ir.Choose) -> Val:
        if self.inference.type_of(node).kind != "array":
            return super().expr_choose(node)
        test = self.expr(node.test)
        if test.known:
            return self.expr(node.body if test.const else node.orelse)
        with self.discarded():
            arms = [self.elements(self.expr(arm), node) for arm in (node.body, node.orelse)]
        if not all(arm.fixed and arm.t.shape == arms[0].t.shape for arm in arms):
            raise self.fail(node, "the two arrays of a conditional expression must have the same fixed shape")
        item = self.wider_item(arms, node)
        if not self.drafting and any(arm.t.item != item for arm in arms):
            raise self.fail(node, "the two arrays of a conditional expression must have the same type; use np.where(…)")
        lane = test.t.lane or any(arm.t.lane for arm in arms)
        t = T("array", lane=lane, item=item, shape=arms[0].t.shape)
        out = self.new_array(t)
        for arm in self.either(test, node.body, node.orelse):
            self.write(out, self.expr(arm), node)
        return self.in_memory(out.code, t)

    def wider_item(self, values: Iterable[Val], node: ir.Node) -> str:
        """값을 모두 담는 원소의 종류입니다."""
        kind = functools.reduce(lambda left, right: wider_kind(left, right) or "", map(item_kind, values))
        if not kind:
            raise self.fail(node, "mixes strings and numbers in an array")
        return kind

    # ---- 인덱스와 자르기 -------------------------------------------------------------------------

    def item(self, base: Val, node: ir.Index) -> Val:
        if isinstance(base, Elements) or (base.t.kind == "array" and not ir.selects_element(node.items)):
            return self._part(self.elements(base, node), node)
        match node:
            case ir.Index(value=ir.Field(name="shape", value=owner), items=(axis,)) if base.t.kind == "none":
                return self._length(self.elements(self.expr(owner), node), self.expr(axis), node)
        return super().item(base, node)

    def at_element(self, node: ir.Call) -> tuple[Val, Val, str | None]:
        if isinstance(self.probe(node.args[0]), Elements):
            raise self.fail(node, "at() reads an array that has a name; assign the array to a name first")
        return super().at_element(node)

    def partial_array(self, base: Val, indices: list[Val], node: ir.Node) -> Val:
        if any(index.t.lane for index in indices):
            return self._part(self.elements(base, node), node)
        part = super().partial_array(base, indices, node)
        return Part(part.code, part.t, borrowed=part.borrowed)

    def _part(self, base: Elements, node: ir.Index) -> Val:
        """배열의 한 부분입니다. 축마다 인덱스 하나이거나 범위입니다. 적지 않은 뒤의 축은 전체입니다."""
        shape, counts = [], []
        #: 축마다, 결과의 인덱스를 차례로 받아 원래 배열의 위치를 정하는 함수입니다.
        places: list[Callable[[Iterator[str]], Val]] = []
        for axis, item in enumerate(self._items(node, len(base.t.shape))):
            size, count = base.t.shape[axis], base.counts[axis]
            chosen = self.axis(item, node)
            if isinstance(chosen, Val):
                position = self._position(chosen, size, count, axis, node)
                places.append(lambda index, position=position: position)
                continue
            length, length_code, place = self._range(chosen, size, count, node)
            places.append(lambda index, place=place: Val(place(next(index)), T("i")))
            shape.append(length)
            counts.append(length_code)

        def at(index: Index) -> Val:
            free = iter(index)
            chosen = [place(free) for place in places]
            if any(position.t.lane for position in chosen):
                return self._gathered(base, chosen, node)
            return base.at([position.code for position in chosen])

        return self.computed(tuple(shape), at, counts=tuple(counts), moved=True) if shape else at(())

    def _items(self, node: ir.Index, ndim: int) -> list[ir.Node]:
        """축마다의 첨자입니다. `...` 과 적지 않은 축은 `:` 입니다."""
        items = list(node.items)
        wholes = [position for position, item in enumerate(items) if isinstance(item, ir.Whole)]
        missing = ndim - (len(items) - len(wholes))
        if missing < 0 or len(wholes) > 1:
            raise self.fail(node, "more indices than array dimensions")
        position = wholes[0] if wholes else len(items)
        items[position : position + len(wholes)] = [ir.Slice(node.line, None, None, None)] * missing
        return items

    def _position(self, index: Val, size: int, count: str, axis: int, node: ir.Node) -> Val:
        """축에서 인덱스 하나가 고르는 위치입니다. 범위 밖이면 실패합니다."""
        if index.known and count == str(size):
            return self.element_index((size,), [index], node)
        detail = f"index out of bounds for axis {axis}"
        code = self.checked("wrap", f"{index.code}, {count}", node, detail, lane=index.t.lane)
        return self.temp(Val(code, T("i", lane=index.t.lane)), "w")

    def _range(self, chosen: Range, size: int, count: str, node: ir.Node) -> tuple[int, str, Callable[[str], str]]:
        """범위의 가장 큰 길이와 길이의 C 식, 몇 번째인지로 위치를 만드는 함수입니다."""
        if any(bound.t.lane for bound in chosen.bounds):
            raise self.fail(node, "a slice bound that differs per scenario; use np.where or a loop")
        if chosen.step is not None and chosen.step.known and chosen.step.const == 0:
            raise self.fail(node, "slice step cannot be zero")
        if count == str(size) and all(bound.known for bound in chosen.bounds):
            bounds = (None if part is None else int(part.const) for part in (chosen.lower, chosen.upper, chosen.step))
            found = range(size)[slice(*bounds)]
            return len(found), str(len(found)), functools.partial(_stepped, found.start, found.step)
        if not chosen.bounds:
            return size, count, lambda k: k
        length, element = self.open_range(chosen, count, node)
        return size, length, element

    def _gathered(self, base: Elements, places: list[Val], node: ir.Node) -> Val:
        """시나리오마다 다른 위치의 원소입니다."""
        if not base.memory:
            raise self.fail(node, "an index that differs per scenario on a computed array; assign the array to a name")
        array = Val(base.memory, dataclasses.replace(base.t, kind="array"))
        return self.load(array, flatten([self.to_lane(place).code for place in places], base.counts, lane=True))

    # ---- 범위를 돌며 모은 배열 -------------------------------------------------------------------

    def gathered_type(self, node: ir.Gather, value: Val) -> T:
        if node.function != "numpy.array":
            return super().gathered_type(node, value)
        with self.constant_names():
            bounds = [self.expr(bound) for bound in (node.start, node.stop, node.step)]
        if not all(bound.known for bound in bounds):
            raise self.fail(node, "the range of a list must be constant; use np.zeros(…) and a loop")
        length = len(range(*(int(bound.const) for bound in bounds)))
        if value.t.scalar:
            return T("array", lane=value.t.lane, item=value.t.kind, shape=(length,))
        row = self.elements(value, node)
        if not row.fixed:
            raise self.fail(node, "the arrays in a list must have the same fixed length")
        return T("array", lane=row.t.lane, item=row.t.item, shape=(length, *row.t.shape))

    def expr_gather(self, node: ir.Gather) -> Val:
        if node.function != "numpy.array":
            return super().expr_gather(node)
        with self.discarded(), self.gathered(node) as value:
            t = self.gathered_type(node, value)
        out, position = self.new_array(t), self.fresh("n")
        self.line(f"int64_t {position} = 0;")
        with self.gathered(node) as value:
            if value.t.scalar:
                self.store(out, Val(position, T("i")), value, node)
            else:
                row = self.elements(value, node)
                with self.over(row.counts) as index:
                    self.store(out, flatten([position, *index], t.shape), row.at(index), node)
            self.line(f"{position}++;")
        return self.in_memory(out.code, t)

    # ---- 속성 ------------------------------------------------------------------------------------

    def expr_field(self, node: ir.Field) -> Val:
        if node.name not in _ATTRIBUTES or not is_array(self.probe(node.value)):
            return super().expr_field(node)
        array = self.elements(self.expr(node.value), node)
        match node.name:
            case "ndim":
                return self.constant(len(array.t.shape))
            case "T":
                return self.transposed(array)
            case "size":
                return self.constant(math.prod(array.t.shape)) if array.fixed else Val(f"({array.total})", T("i"))
        return self.constant(array.t.shape if array.fixed else None)

    def transposed(self, array: Elements) -> Elements:
        """축의 순서를 뒤집은 배열입니다."""
        if len(array.t.shape) < 2:
            return array
        return self.computed(
            array.t.shape[::-1], lambda index: array.at(index[::-1]), counts=array.counts[::-1], moved=True
        )

    def _length(self, array: Elements, axis: Val, node: ir.Node) -> Val:
        """축의 길이입니다."""
        ndim = len(array.t.shape)
        if not (axis.known and axis.t.kind == "i" and -ndim <= axis.const < ndim):
            raise self.fail(node, "the axis must be an integer constant inside the array")
        count = array.counts[axis.const]
        return self.constant(int(count)) if count.isdigit() else Val(count, T("i"))

    def call_builtins_len(self, node: ir.Call) -> Val:
        (value,) = self.arguments(node, 1)
        if value.t.kind == "tuple":
            return self.constant(len(value.const))
        return self._length(self.elements(value, node), self.constant(0), node)

    # ---- 지역 이름 -------------------------------------------------------------------------------

    def expr_local(self, node: ir.Local) -> Val:
        value = super().expr_local(node)
        if node.name in self.resized and value.t.kind == "array":
            return self.in_memory(value.code, value.t, count_names(node.name, value.t))
        return value

    def local_type(self, name: str, node: ir.Node) -> T:
        guess = self.inference.locals.get(name)
        if name not in self.local_types and guess is not None and guess.kind == "array":
            self._learn(name)
        return super().local_type(name, node)

    def _learn(self, name: str) -> None:
        """대입보다 먼저 읽는 배열의 타입을 대입하는 식에서 찾습니다. 루프의 앞바퀴에서 대입한 배열이 그렇습니다."""
        if name in self._learning:
            return
        self._learning.add(name)
        for node in ir.walk(self.definition.body):
            if isinstance(node, ir.Assign) and isinstance(node.target, ir.Local) and node.target.name == name:
                with contextlib.suppress(CompileError), self.discarded():
                    self.stmt_assign(node)
        self._learning.discard(name)

    def make_zeros(self, target: ir.Local, call: ir.Call) -> None:
        name, t = target.name, self.zeros_type(target, call)
        if name in self._owners or self._reshapes(name, t):
            self.assign_own(name, self.filled(t, self.constant(0)), call)
        else:
            super().make_zeros(target, call)

    def filled(self, t: T, value: Val, counts: tuple[str, ...] | None = None) -> Elements:
        """모든 원소가 한 값인 배열입니다."""
        value = self.temp(self.to_kind(value, t.item))
        return self.computed(t.shape, lambda index: value, counts=counts)

    def assign_local(self, name: str, value: Val, node: ir.Node) -> None:
        if isinstance(value, Elements) or name in self._owners or self._reshapes(name, value.t):
            self.assign_own(name, value, node)
        else:
            super().assign_local(name, value, node)

    def _reshapes(self, name: str, t: T) -> bool:
        """이름이 앞에서 담은 배열과 타입이 다른 배열인지입니다."""
        current = self.local_types.get(name)
        return t.kind == "array" and current is not None and current.kind == "array" and current != t

    def assign_own(self, name: str, value: Val, node: ir.Node) -> None:
        """이름의 저장소에 배열을 복사합니다."""
        if value.t.kind == "record":
            raise self.fail(
                node, f"{name} holds different Records in different scenarios; use one name for each Record"
            )
        if not is_array(value):
            raise self.fail(node, f"Local name {name} is assigned both a scalar and an array; start from np.zeros(…)")
        source = self.elements(value, node)
        self._computed.add(name)
        t = self._own_type(name, source, node)
        if t.item != source.t.item and name != ir.RESULT and not self.drafting:
            self._require_convertible(name, node)
        if isinstance(node, ir.Assign):
            source = self._apart(source, node, whole=True)
        target = Val(f"L_{name}", t)
        if name not in self.resized:
            self.write(target, source, node)
        else:
            self._resize(name, target, source, node)
        self.bound(name)

    def _require_convertible(self, name: str, node: ir.Node) -> None:
        """정수 배열과 실수 배열을 모두 담는 이름은 실수 배열로 옮깁니다. 그래도 값이 같은지 확인합니다."""
        if ir.keeps_kind(self.definition.body, name, node.value if isinstance(node, ir.Assign) else None):
            raise self.fail(
                node,
                f"Local name {name} holds an integer array here and a float array elsewhere; "
                "make both float arrays, as in np.arange(4) * 1.0",
            )

    def _own_type(self, name: str, source: Elements, node: ir.Node) -> T:
        """이름에 대입한 배열을 모두 담는 타입입니다."""
        t = T("array", lane=name in self.facts.locals, item=source.t.item, shape=source.t.shape)
        current = self.local_types.get(name)
        if current is not None and current.scalar and not self.drafting:
            raise self.fail(node, f"Local name {name} is assigned both a scalar and an array; start from np.zeros(…)")
        if not source.fixed:
            self.resized.add(name)
        if current is not None and current.kind == "array":
            if len(current.shape) != len(t.shape):
                raise self.fail(node, f"Local name {name} is assigned arrays of different dimensions")
            if current.shape != t.shape:
                self.resized.add(name)
            longest = tuple(map(max, current.shape, t.shape))
            t = dataclasses.replace(t, item=self.wider_item((source, Val("", current)), node), shape=longest)
        self.local_types[name] = t
        return t

    def _resize(self, name: str, target: Val, source: Elements, node: ir.Node) -> None:
        """길이가 실행할 때 정해지는 배열을 이름의 저장소에 복사합니다."""
        if self.divergent:
            raise self.fail(node, f"the length of {name} would differ per scenario")
        counts = tuple(self.temp(self._length(source, self.constant(axis), node), "n").code for axis in _axes(source))
        with self.over(counts) as index:
            self.store(target, flatten(index, counts), source.at(index), node)
        for place, count in zip(count_names(name, target.t), counts, strict=True):
            self.line(f"{place} = {count};")

    def declare_local(self, name: str, t: T) -> None:
        if name not in self._owners:
            super().declare_local(name, t)
            return
        self.line(f"{declare(t, f'L_{name}')} = {self.own_place(name, t)};")
        if name in self.resized:
            self.line("int64_t " + ", ".join(f"{count} = 0" for count in count_names(name, t)) + ";")

    def own_place(self, name: str, t: T) -> str:
        """이름의 저장소를 가리키는 C 식입니다."""
        return self._place(t)

    # ---- 배열에 쓰기 -----------------------------------------------------------------------------

    def target_items(self, target: ir.Index, array: Val) -> tuple[ir.Node, ...]:
        """`m[0] = v` 처럼 뒤의 축을 적지 않으면 그 축은 전체입니다."""
        ndim = len(array.t.shape)
        whole = covers_array(target.items, ndim) or len(target.items) == ndim
        return target.items if whole else tuple(self._items(target, ndim))

    def store_slices(self, array: Val, items: tuple[ir.Node, ...], value: Val, node: ir.Node, *, op: str = "") -> None:
        if op or is_array(value):
            self._require_item(array, value, op, node)
        if is_array(value) and isinstance(node, ir.Assign | ir.AugAssign):
            whole = covers_array(items, len(array.t.shape))
            value = self._apart(value, node, whole=whole)
        super().store_slices(array, items, value, node, op=op)

    def _require_item(self, array: Val, value: Val, op: str, node: ir.Node) -> None:
        """값의 원소를 배열에 그대로 쓸 수 있는지 확인합니다. bool 배열을 `+=` 나 `*=` 가 아닌 산술로 고치면 정수가 됩니다."""
        item = "f" if op == "/" else item_kind(value)
        if op in _WHOLE_RESULTS and item == "b":
            item = "i"
        if wider_kind(array.t.item, item) != array.t.item:
            raise self.fail(node, "the values do not fit the type of the array; make the array with np.zeros(…)")

    def spread(self, value: Val, loops: list[tuple[str, str]], node: ir.Node) -> Callable[[], Val]:
        if not isinstance(value, Elements):
            return super().spread(value, loops, node)
        while len(value.counts) > len(loops) and value.counts[0] == "1":
            value = self._without_first(value)
        if len(value.counts) > len(loops):
            raise self.fail(node, "assigns an array to a slice of fewer dimensions")
        counts = [count for _counter, count in loops][len(loops) - len(value.counts) :]
        for own, count in zip(value.counts, counts, strict=True):
            if own not in ("1", count):
                stretched = "" if own.isdigit() else f" && {own} != 1"
                detail = "could not broadcast the array into the slice"
                self.raise_if(f"{count} != {own}{stretched}", node, Failure.VALUE, detail)
        index = _aligned([counter for counter, _count in loops], value.counts, tuple(counts))
        return lambda: value.at(index)

    def _without_first(self, value: Elements) -> Elements:
        """길이가 1 인 첫 축을 뗀 배열입니다."""
        return self.computed(
            value.t.shape[1:], lambda index: value.at(["0", *index]), counts=value.counts[1:], moved=value.moved
        )

    def stmt_aug_assign(self, node: ir.AugAssign) -> None:
        if not (isinstance(node.target, ir.Local) and is_array(self.probe(node.target))):
            super().stmt_aug_assign(node)
            return
        current = self.expr(node.target)
        self.require_writable(current, node)
        target, value = self.elements(current, node), self.expr(node.value)
        self._require_item(target, value, node.op, node)
        value = self._apart(value, node, whole=True)
        # 조건 배열에 조건을 더하면 numpy 처럼 그 자리에서 「또는」으로 합칩니다. 원소와 구간에 쓰는 것도 참인지를 담습니다.
        op = "|" if node.op == "+" and item_kind(target) == item_kind(value) == "b" else node.op
        updated = self.elements(self.binary(op, target, value, node), node)
        detail = f"{node.op}= would change the shape of the array"
        if len(updated.counts) != len(target.counts) or (
            updated.fixed and target.fixed and updated.counts != target.counts
        ):
            raise self.fail(node, detail)
        for count, own in zip(updated.counts, target.counts, strict=True):
            if count != own:
                self.raise_if(f"{count} != {own}", node, Failure.VALUE, detail)
        memory = Val(target.memory, dataclasses.replace(target.t, kind="array"))
        with self.over(target.counts) as index:
            self.store(memory, flatten(index, target.counts), updated.at(index), node)


def item_kind(value: Val) -> str:
    """배열이면 원소의 종류이고, 아니면 값의 종류입니다."""
    return value.t.item if is_array(value) else value.t.kind


def _static(shape: tuple[int, ...]) -> tuple[str, ...]:
    return tuple(map(str, shape))


def _axes(array: Val) -> range:
    return range(len(array.t.shape))


def count_names(name: str, t: T) -> tuple[str, ...]:
    """길이가 실행할 때 정해지는 지역 배열에서, 축마다의 길이를 담는 C 이름입니다."""
    return tuple(f"N_{name}_{axis}" for axis in range(len(t.shape)))


def _aligned(index: Index, counts: tuple[str, ...], whole: tuple[str, ...]) -> list[str]:
    """길이가 `whole` 인 배열의 인덱스에 맞는, 길이가 `counts` 인 배열의 인덱스입니다. 뒤의 축부터 맞춥니다."""
    found = []
    for k, own, full in zip(index[len(index) - len(counts) :], counts, whole[len(whole) - len(counts) :], strict=True):
        if own == full:
            found.append(k)
        elif own == "1":
            found.append("0")
        else:
            found.append(k if own.isdigit() else f"({own} == 1 ? 0 : {k})")
    return found


def _stepped(start: int, step: int, k: str) -> str:
    """`start + k * step` 입니다."""
    if k.isdigit():
        return str(start + int(k) * step)
    scaled = k if step == 1 else f"{k} * {step}"
    return f"({start} + {scaled})" if start else f"({scaled})"
