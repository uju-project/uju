"""준비 프로그램의 정의와 함수를 옮기는 공통 부분이고, 정의가 부르는 함수를 더합니다.

파이썬은 식을 적힌 순서대로 계산하지만 C 는 한 식 안의 호출을 어느 순서로 할지 정하지 않습니다. 커널과 달리 여기서는
실패의 순서가 값을 바꿀 수 있으므로(`try` 가 어느 예외를 잡는지), 실패할 수 있는 식을 하나씩 C 이름에
담습니다(:meth:`PrepCode.in_order`).

함수(:mod:`uju.compiler.emit.functions`)는 수와 문자와 배열을 받아 수나 문자를 반환합니다. 배열을 반환하는 함수를 부르는
정의는 해석기가 계산합니다. 함수 안에서 실패하면 그 함수를 부른 정의가 실패합니다.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from ...ir import nodes as ir
from ...ir.infer import TypeInference
from ..emit.functions import Argument, CompiledFunction, FunctionBody
from ..emit.values import T, Val, c_type, declare
from ..failures import CompileError, Failure
from ..lanefacts import LaneFacts
from .inputs import Inputs
from .unbound import assigned_in_try, possibly_unbound

if TYPE_CHECKING:
    from .program import PrepProgram

#: 정의는 이 워드 수 이상인 지역 배열을 작업 공간에 두지 않고, 함수의 지역 배열은 모두 더해 이보다 작아야 합니다. 시나리오
#: 축이 있는 배열은 수백 MB 일 수 있습니다.
SCRATCH_WORDS = 1 << 15


class PrepCode(Inputs):
    """준비 프로그램의 정의나 함수 하나입니다."""

    scratch_base = "XS"

    def __init__(
        self, program: PrepProgram, code: ir.Code, inference: TypeInference, *, lane: bool, facts: LaneFacts
    ) -> None:
        self.program = program
        #: 대입하지 않은 채 읽을 수 있는 지역 이름과, `try` 안에서 대입하는 지역 이름입니다.
        self._unbound = possibly_unbound(code)
        self._in_try = assigned_in_try(code)
        super().__init__(program, code, inference, lane=lane, facts=facts)

    def reset(self) -> None:
        super().reset()
        #: 본문이 부르는 C 함수입니다. 이름에서 함수로의 사전입니다.
        self.called: dict[str, CompiledFunction] = {}

    def declare_local(self, name: str, t: T) -> None:
        volatile = "volatile " if name in self._in_try else ""
        self.line(f"{declare(t, f'{volatile}L_{name}')} = 0;")
        if name in self._unbound:
            self.line(f"{volatile}uint8_t B_{name} = 0;")

    def scratch(self, words: int) -> str:
        # 길이가 0 인 배열도 작업 공간을 가리키므로, 작업 공간이 없는 함수가 되지 않게 한 워드를 잡습니다.
        return super().scratch(max(words, 1))

    def static_shape(self, items: tuple[ir.Node, ...], node: ir.Call) -> tuple[int, ...]:
        shape = super().static_shape(items, node)
        if min(shape) < 0:
            raise self.fail(node, "a negative array length")
        return shape

    # ---- 계산 순서 -------------------------------------------------------------------------------

    def expr(self, node: ir.Node) -> Val:
        return self.in_order(super().expr(node))

    def in_order(self, value: Val) -> Val:
        if value.known or "ctx" not in value.code:
            return value
        name = self.fresh("h")
        self.line(f"{declare(value.t, name)} = {value.code};")
        return dataclasses.replace(value, code=name)

    # ---- 지역 이름 -------------------------------------------------------------------------------

    def bound(self, name: str) -> None:
        if name in self._unbound:
            self.line(f"B_{name} = 1;")

    def expr_local(self, node: ir.Local) -> Val:
        if node.name in self._unbound:
            self.raise_if(f"!B_{node.name}", node, Failure.UNBOUND, f"{node.name} is read before it is assigned")
        return super().expr_local(node)

    # ---- 함수를 부르는 식 ------------------------------------------------------------------------

    def expr_function_call(self, node: ir.FunctionCall) -> Val:
        values = [self.expr(arg) for arg in node.args]
        for value in values:
            if not (value.known or value.t.scalar or value.t.kind == "array"):
                raise self.fail(node, f"a function argument of kind {value.t.kind}")
        try:
            function = self.program.functions.compiled(node.function, values)
        except CompileError as error:
            raise self.fail(node, str(error)) from None
        self.called[function.name] = function
        codes = ["ctx"]
        if function.scratch_words:
            codes.append(self.scratch(function.scratch_words))
        codes += [value.code for value, passed in zip(values, function.passed, strict=True) if passed]
        return Val(f"{function.name}({', '.join(codes)})", function.result)


class PrepFunction(FunctionBody, PrepCode):
    """정의가 부르는 함수 하나입니다."""

    def head(self) -> str:
        parameters = ["uju_ctx *ctx"]
        if self.scratch_words:
            parameters.append(f"uint64_t *{self.scratch_base}")
        parameters += [declare(given.t, f"A_{name}") for name, given in self.received.items() if not given.known]
        return f"static {c_type(self.local_types[ir.RESULT])} {self.c_name}({', '.join(parameters)})"

    def close(self) -> None:
        self.line(f"return L_{ir.RESULT};")

    def given_value(self, name: str, argument: Argument) -> Val:
        value = super().given_value(name, argument)
        # 해석기는 배열을 읽을 수만 있게 넘깁니다.
        return value if value.t.scalar else dataclasses.replace(value, borrowed=True)

    def assign_local(self, name: str, value: Val, node: ir.Node) -> None:
        if value.borrowed and not value.t.scalar:
            # 이 이름으로 원소에 쓰면 해석기는 실패하지만 C 는 부른 쪽의 배열을 바꿉니다.
            raise self.fail(node, "assigns an array argument to a local name")
        super().assign_local(name, value, node)

    def scratch(self, words: int) -> str:
        place = super().scratch(words)
        # 작업 공간은 부르는 식마다 따로 잡으므로, 함수가 함수를 부르면 곱으로 늘어납니다.
        if self.scratch_words >= SCRATCH_WORDS:
            raise self.fail(None, "the local arrays of a function are too large")
        return place

    def stmt_return(self, node: ir.Return) -> None:
        value = self.expr(node.value)
        if not value.t.scalar:
            raise self.fail(node, "a function that returns an array")
        self.assign_local(ir.RESULT, value, node)
        self.leave()
