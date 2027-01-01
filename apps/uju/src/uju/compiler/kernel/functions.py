"""정의가 부르는 함수를 C 함수로 옮깁니다.

모델이 `def` 로 쓴 함수는 매개변수의 타입을 적지 않아도 됩니다. 부르는 곳의 인자로 타입을 정하고, 인자의 타입이 다르면 C
함수를 따로 만듭니다. 수로 부를 때와 배열로 부를 때, 시나리오마다 같은 값으로 부를 때와 다른 값으로 부를 때가 그렇습니다.
반환 타입은 본문의 `return` 에서 정합니다.

C 함수는 인자만 읽습니다. 지역 배열의 작업 공간과 반환하는 배열을 쓸 곳은 부르는 쪽이 자기 작업 공간에서 잡아 넘깁니다.
"""

from __future__ import annotations

import dataclasses
import itertools
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from ...ir import nodes as ir
from ...ir.infer import TypeInference
from ...ir.valuetypes import SCALARS, ValueType, array_of, value_type
from ..emit.values import UNKNOWN, T, Val, c_type, declare
from ..failures import CompileError
from ..lanefacts import LaneFacts
from .arrayfunctions import ArrayFunctions
from .arrays import Elements, count_names, is_array

if TYPE_CHECKING:
    from .program import Program

#: C 식의 종류마다의 타입입니다.
_INFERRED = {"f": SCALARS["float"], "i": SCALARS["int"], "b": SCALARS["bool"], "s": SCALARS["str"]}


@dataclasses.dataclass(frozen=True)
class Argument:
    """인자 하나의 타입입니다. 모든 인자의 타입이 같으면 C 함수 하나를 함께 씁니다."""

    t: T
    #: 배열의 길이를 컴파일할 때 아는지입니다.
    fixed: bool = True
    #: 컴파일할 때 아는 값입니다. C 함수의 매개변수가 되지 않고 본문에 그대로 적힙니다.
    const: Any = dataclasses.field(default=UNKNOWN, compare=False)
    #: `const` 를 적은 것입니다. `1` 과 `1.0` 을 다른 값으로 봅니다.
    text: str = ""

    @classmethod
    def of(cls, value: Val, *, constant: bool) -> Argument:
        """값의 타입입니다. `constant` 이면 컴파일할 때 아는 값을 상수로 넘깁니다."""
        if value.known and (constant or not value.t.scalar):
            return cls(value.t, const=value.const, text=repr(value.const))
        t = T(value.t.kind, lane=value.t.lane, item=value.t.item, shape=value.t.shape)
        return cls(t, fixed=not isinstance(value, Elements) or value.fixed)

    @property
    def known(self) -> bool:
        return self.const is not UNKNOWN

    @property
    def inferred(self) -> ValueType:
        """타입 추론(:mod:`uju.ir.infer`)의 타입입니다."""
        if self.known:
            return value_type(self.const)
        return _INFERRED[self.t.kind] if self.t.scalar else array_of(_INFERRED[self.t.item].kind, len(self.t.shape))


@dataclasses.dataclass(frozen=True)
class CompiledFunction:
    """C 함수 하나입니다."""

    name: str
    source: str
    result: T
    #: 반환하는 배열의 길이를 컴파일할 때 아는지입니다.
    fixed: bool
    #: 부르는 쪽이 넘기는 작업 공간의 워드 수입니다.
    scratch_words: int
    #: 인자마다, C 함수에 넘기는지입니다. 상수로 적은 인자는 넘기지 않습니다.
    passed: tuple[bool, ...]
    #: 본문이 부르는 함수입니다.
    called: tuple[CompiledFunction, ...]


class CompiledFunctions:
    """커널 하나의 정의가 부르는 함수입니다. 인자의 타입마다 한 번 옮깁니다."""

    def __init__(self, program: Program) -> None:
        self._program = program
        self._found: dict[object, CompiledFunction | CompileError] = {}
        #: C 이름에 붙이는 번호입니다. 함수를 옮기는 동안 그 함수가 부르는 함수도 옮기므로 먼저 받아 둡니다.
        self._numbers = itertools.count()

    def compiled(self, function: ir.Function, values: Iterable[Val], *, lane: bool) -> CompiledFunction:
        """`values` 로 부를 C 함수입니다. `lane` 은 레인 정의가 부르는지입니다.

        상수 인자도 다른 인자처럼 매개변수로 넘깁니다. `np.zeros(n)` 의 `n` 처럼 상수여야 하는 인자가 있어 옮길 수
        없으면 상수를 본문에 적은 함수를 만듭니다.
        """
        values = list(values)
        found = self._compiled(function, [Argument.of(value, constant=False) for value in values], lane)
        if isinstance(found, CompileError) and any(value.known and value.t.scalar for value in values):
            found = self._compiled(function, [Argument.of(value, constant=True) for value in values], lane)
        if isinstance(found, CompileError):
            raise found
        return found

    def _compiled(
        self, function: ir.Function, arguments: list[Argument], lane: bool
    ) -> CompiledFunction | CompileError:
        key = (function, lane, tuple(arguments))
        if key not in self._found:
            name = f"f_{function.name}_{next(self._numbers)}"
            try:
                self._found[key] = FunctionEmitter(self._program, function, arguments, name, lane=lane).compiled()
            except CompileError as error:
                self._found[key] = error
        return self._found[key]


def in_order(functions: Iterable[CompiledFunction]) -> list[CompiledFunction]:
    """부르는 함수와 그 함수가 부르는 함수를, 불리는 것이 앞에 오게 한 번씩 적은 목록입니다."""
    found: dict[str, CompiledFunction] = {}

    def add(function: CompiledFunction) -> None:
        if function.name not in found:
            for inner in function.called:
                add(inner)
            found[function.name] = function

    for function in functions:
        add(function)
    return list(found.values())


class FunctionCalls(ArrayFunctions):
    """함수를 부르는 식입니다."""

    program: Program

    def reset(self) -> None:
        super().reset()
        #: 본문이 부르는 C 함수입니다. 이름에서 함수로의 사전입니다.
        self.called: dict[str, CompiledFunction] = {}

    def expr_function_call(self, node: ir.FunctionCall) -> Val:
        values = [self._passed(self.expr(arg), node) for arg in node.args]
        try:
            function = self.program.functions.compiled(node.function, values, lane=self.lane_def)
        except CompileError as error:
            raise self.fail(node, str(error)) from None
        self.called[function.name] = function
        codes = ["ctx"]
        if self.lane_def:
            codes.append("act")
        if function.scratch_words:
            codes.append(self.scratch(function.scratch_words))
        for value, passed in zip(values, function.passed, strict=True):
            if passed:
                codes += _argument_codes(value)
        if function.result.scalar:
            return self._returned_scalar(function, codes)
        return self._returned_array(function, codes)

    def _calling(self) -> str:
        """함수를 부르는 문장의 앞에 붙이는 조건입니다. 남은 레인이 없으면 부르지 않습니다.

        남은 레인이 없으면 검사하는 연산이 값을 계산하지 않습니다. 그 값으로 도는 함수 안의 `while` 이 끝나지 않을 수
        있습니다.
        """
        return "if (uju_any(act)) " if self.lane_def and self.divergent else ""

    def _returned_scalar(self, function: CompiledFunction, codes: list[str]) -> Val:
        call = f"{function.name}({', '.join(codes)})"
        if not (condition := self._calling()):
            return self.temp(Val(call, function.result), "r")
        name = self.variable(function.result, "r")
        self.line(f"{condition}{name} = {call};")
        return Val(name, function.result)

    def _passed(self, value: Val, node: ir.Node) -> Val:
        """인자로 넘길 수 있는 값입니다. 계산한 배열은 메모리에 둡니다."""
        if value.known or value.t.scalar:
            return value
        if not is_array(value):
            raise self.fail(node, f"a function takes numbers, strings and arrays, not a value of kind {value.t.kind}")
        return self.stored(value, node)

    def _returned_array(self, function: CompiledFunction, codes: list[str]) -> Val:
        result = self.new_array(function.result)
        codes.append(result.code)
        if function.fixed:
            self.line(f"{self._calling()}{function.name}({', '.join(codes)});")
            return self.in_memory(result.code, result.t)
        counts = self.fresh("n")
        self.line(f"int64_t {counts}[{len(result.t.shape)}] = {{0}};")
        self.line(f"{self._calling()}{function.name}({', '.join((*codes, counts))});")
        lengths = tuple(f"{counts}[{axis}]" for axis in range(len(result.t.shape)))
        return self.in_memory(result.code, result.t, lengths)


def _argument_codes(value: Val) -> list[str]:
    """C 함수에 넘기는 식입니다. 길이를 컴파일할 때 모르는 배열은 길이도 넘깁니다."""
    if not isinstance(value, Elements):
        return [value.code]
    pointer = f"({c_type(dataclasses.replace(value.t, kind='array'))}){value.memory}"
    return [pointer] if value.fixed else [pointer, *value.counts]


class FunctionEmitter(FunctionCalls):
    """함수 하나를 정해진 타입의 인자로 부르는 C 함수로 옮깁니다."""

    scratch_base = "X"
    live = "live"

    def __init__(
        self, program: Program, function: ir.Function, arguments: list[Argument], c_name: str, *, lane: bool
    ) -> None:
        self.program = program
        self._c_name = c_name
        self._arguments = dict(zip(function.parameters, arguments, strict=True))
        inference = TypeInference(function, arguments=[argument.inferred for argument in arguments])
        in_lanes = [name for name, argument in self._arguments.items() if argument.t.lane]
        facts = LaneFacts(function, inference, lane=lane, reads_lane=lambda name: False, uniform={}, arguments=in_lanes)
        super().__init__(program, function, inference, lane=lane, facts=facts)
        self._changed = frozenset(ir.assigned_names(function.body))
        for name, argument in self._arguments.items():
            if argument.t.kind in ("array", "elements"):
                counts = None if argument.fixed else count_names(f"given_{name}", argument.t)
                self.given[name] = self.in_memory(f"A_{name}", argument.t, counts)

    def compiled(self) -> CompiledFunction:
        source = self.function()
        return CompiledFunction(
            self._c_name,
            source,
            self.local_types[ir.RESULT],
            fixed=ir.RESULT not in self.resized,
            scratch_words=self.scratch_words,
            passed=tuple(not argument.known for argument in self._arguments.values()),
            called=tuple(self.called.values()),
        )

    # ---- 함수의 앞과 뒤 --------------------------------------------------------------------------

    def head(self) -> str:
        parameters = ["uju_ctx *ctx"]
        if self.lane_def:
            parameters.append("uju_vi live")
        if self.scratch_words:
            parameters.append(f"uint64_t *{self.scratch_base}")
        for name, argument in self._arguments.items():
            if argument.known:
                continue
            t = dataclasses.replace(argument.t, kind="array") if name in self.given else argument.t
            parameters.append(declare(t, f"A_{name}"))
            if not argument.fixed:
                parameters += [f"int64_t {count}" for count in self.given[name].counts]
        result = self.local_types[ir.RESULT]
        if not result.scalar:
            parameters.append(declare(result, "R"))
            if ir.RESULT in self.resized:
                parameters.append("int64_t *N")
        returned = c_type(result) if result.scalar else "void"
        return f"static {returned} {self._c_name}({', '.join(parameters)})"

    def open_result(self) -> None:
        """반환값은 지역 이름처럼 담습니다."""

    def open_return(self) -> None:
        """반환하는 배열은 쓰지 않은 원소가 없습니다."""

    def receive(self) -> None:
        for name, argument in self._arguments.items():
            if name in self._changed:
                node = ir.Local(self.definition.start_line, name)
                self.assign_local(name, self._received(name, argument), node)

    def _received(self, name: str, argument: Argument) -> Val:
        if argument.known:
            return self.constant(argument.const)
        return self.given.get(name) or Val(f"A_{name}", argument.t)

    def close(self) -> None:
        result = self.local_types[ir.RESULT]
        if result.scalar:
            self.line(f"return L_{ir.RESULT};")
        elif ir.RESULT in self.resized:
            for axis, count in enumerate(count_names(ir.RESULT, result)):
                self.line(f"N[{axis}] = {count};")

    def own_place(self, name: str, t: T) -> str:
        return "R" if name == ir.RESULT else super().own_place(name, t)

    # ---- 인자와 반환 -----------------------------------------------------------------------------

    def expr_local(self, node: ir.Local) -> Val:
        if node.name in self._arguments and node.name not in self._changed:
            return self._received(node.name, self._arguments[node.name])
        return super().expr_local(node)

    def stmt_return(self, node: ir.Return) -> None:
        value = self.expr(node.value)
        if not (value.t.scalar or is_array(value)):
            raise self.fail(node, "a function returns a number, a string or an array")
        found = self.local_types.get(ir.RESULT)
        if found is not None and found.scalar != value.t.scalar:
            raise self.fail(node, "the function returns a number in one place and an array in another")
        if value.t.scalar:
            self.assign_local(ir.RESULT, value, node)
        else:
            self.assign_own(ir.RESULT, value, node)
        self.leave()
