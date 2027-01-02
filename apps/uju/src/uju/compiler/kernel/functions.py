"""커널의 정의가 부르는 함수입니다(:mod:`uju.compiler.emit.functions`).

배열도 반환할 수 있습니다. 반환하는 배열을 쓸 곳은 부르는 쪽이 자기 작업 공간에서 잡아 넘깁니다.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from ...ir import nodes as ir
from ..emit.functions import Argument, CompiledFunction, FunctionBody
from ..emit.values import T, Val, c_type, declare
from ..failures import CompileError
from .arrayfunctions import ArrayFunctions
from .arrays import Elements, count_names, is_array

if TYPE_CHECKING:
    from .program import Program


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


class FunctionEmitter(FunctionBody, FunctionCalls):
    """커널의 함수 하나입니다."""

    scratch_base = "X"
    live = "live"

    def __init__(
        self, program: Program, function: ir.Function, arguments: list[Argument], c_name: str, *, lane: bool
    ) -> None:
        self.program = program
        super().__init__(program, function, arguments, c_name, lane=lane)
        for name, argument in self.received.items():
            if argument.t.kind in ("array", "elements"):
                counts = None if argument.fixed else count_names(f"given_{name}", argument.t)
                self.given[name] = self.in_memory(f"A_{name}", argument.t, counts)

    @property
    def returns_fixed(self) -> bool:
        return ir.RESULT not in self.resized

    # ---- 함수의 앞과 뒤 --------------------------------------------------------------------------

    def head(self) -> str:
        parameters = ["uju_ctx *ctx"]
        if self.lane_def:
            parameters.append("uju_vi live")
        if self.scratch_words:
            parameters.append(f"uint64_t *{self.scratch_base}")
        for name, argument in self.received.items():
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
        return f"static {returned} {self.c_name}({', '.join(parameters)})"

    def given_value(self, name: str, argument: Argument) -> Val:
        return self.given.get(name) or super().given_value(name, argument)

    def close(self) -> None:
        result = self.local_types[ir.RESULT]
        if result.scalar:
            self.line(f"return L_{ir.RESULT};")
        elif ir.RESULT in self.resized:
            for axis, count in enumerate(count_names(ir.RESULT, result)):
                self.line(f"N[{axis}] = {count};")

    def own_place(self, name: str, t: T) -> str:
        return "R" if name == ir.RESULT else super().own_place(name, t)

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
