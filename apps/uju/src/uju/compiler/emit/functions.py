"""정의가 부르는 함수를 C 함수로 옮깁니다.

모델이 `def` 로 쓴 함수는 매개변수의 타입을 적지 않아도 됩니다. 부르는 곳의 인자로 타입을 정하고, 인자의 타입이 다르면 C
함수를 따로 만듭니다. 수로 부를 때와 배열로 부를 때, 시나리오마다 같은 값으로 부를 때와 다른 값으로 부를 때가 그렇습니다.
반환 타입은 본문의 `return` 에서 정합니다.

C 함수는 인자만 읽습니다. 지역 배열의 작업 공간은 부르는 쪽이 자기 작업 공간에서 잡아 넘깁니다.
"""

from __future__ import annotations

import dataclasses
import itertools
from collections.abc import Callable, Iterable
from typing import Any

from ...ir import nodes as ir
from ...ir.infer import TypeInference
from ...ir.valuetypes import SCALARS, ValueType, array_of, value_type
from ..failures import CompileError
from ..lanefacts import LaneFacts
from .scalars import Unit
from .statements import Emitter
from .values import UNKNOWN, T, Val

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
        return cls(dataclasses.replace(value.t, computed=False), fixed=value.fixed)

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
    """프로그램 하나의 정의가 부르는 함수입니다. 인자의 타입마다 한 번 옮깁니다."""

    def __init__(self, emitter: Callable[..., FunctionBody]) -> None:
        """`emitter(함수, 인자, C 이름, lane=…)` 이 함수 하나를 옮기는 객체를 만듭니다."""
        self._emitter = emitter
        self._found: dict[object, CompiledFunction | CompileError] = {}
        #: C 이름에 붙이는 번호입니다. 함수를 옮기는 동안 그 함수가 부르는 함수도 옮기므로 먼저 받아 둡니다.
        self._numbers = itertools.count()

    def compiled(self, function: ir.Function, values: Iterable[Val], *, lane: bool = False) -> CompiledFunction:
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
                self._found[key] = self._emitter(function, arguments, name, lane=lane).compiled()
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


class FunctionBody(Emitter):
    """함수 하나를 정해진 타입의 인자로 부르는 C 함수로 옮깁니다. 반환값은 지역 이름처럼 담습니다.

    함수를 부르는 식을 옮기는 클래스와 함께 상속합니다.
    """

    def __init__(
        self, unit: Unit, function: ir.Function, arguments: list[Argument], c_name: str, *, lane: bool
    ) -> None:
        self.c_name = c_name
        #: 매개변수마다의 인자입니다.
        self.received = dict(zip(function.parameters, arguments, strict=True))
        #: 본문이 대입하는 이름입니다.
        self.changed = frozenset(ir.assigned_names(function.body))
        inference = TypeInference(function, arguments=[argument.inferred for argument in arguments])
        in_lanes = [name for name, argument in self.received.items() if argument.t.lane]
        facts = LaneFacts(function, inference, lane=lane, reads_lane=lambda name: False, uniform={}, arguments=in_lanes)
        super().__init__(unit, function, inference, lane=lane, facts=facts)

    def compiled(self) -> CompiledFunction:
        source = self.function()
        return CompiledFunction(
            self.c_name,
            source,
            self.local_types[ir.RESULT],
            fixed=self.returns_fixed,
            scratch_words=self.scratch_words,
            passed=tuple(not argument.known for argument in self.received.values()),
            called=tuple(self.called.values()),
        )

    @property
    def returns_fixed(self) -> bool:
        """반환하는 배열의 길이를 컴파일할 때 아는지입니다."""
        return True

    def open_result(self) -> None:
        """반환값을 쓰는 곳은 지역 이름입니다."""

    def open_return(self) -> None:
        """반환하는 배열은 쓰지 않은 원소가 없습니다."""

    def receive(self) -> None:
        for name, argument in self.received.items():
            if name in self.changed:
                self.assign_local(name, self.given_value(name, argument), ir.Local(self.definition.start_line, name))

    def given_value(self, name: str, argument: Argument) -> Val:
        """인자의 값입니다."""
        return self.constant(argument.const) if argument.known else Val(f"A_{name}", argument.t)

    def expr_local(self, node: ir.Local) -> Val:
        if node.name in self.received and node.name not in self.changed:
            return self.given_value(node.name, self.received[node.name])
        return super().expr_local(node)
