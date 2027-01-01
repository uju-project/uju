"""준비 프로그램의 정의 하나를 C 함수로 옮깁니다. 다른 정의를 읽는 식과 지역 배열의 저장소를 더합니다.

파이썬은 식을 적힌 순서대로 계산하지만 C 는 한 식 안의 호출을 어느 순서로 할지 정하지 않습니다. 커널과 달리 여기서는
실패의 순서가 값을 바꿀 수 있으므로(`try` 가 어느 예외를 잡는지), 실패할 수 있는 식을 하나씩 C 이름에
담습니다(:meth:`PrepEmitter.in_order`).
"""

from __future__ import annotations

import dataclasses
import math
from typing import TYPE_CHECKING

import numpy as np

from ...definitions import ParsedReturnType
from ...ir import nodes as ir
from ..emit.values import T, Val, c_type, declare
from ..failures import CompileError, Failure
from ..lanefacts import LaneFacts
from ..layout import Field
from .inputs import Inputs
from .unbound import assigned_in_try, possibly_unbound

if TYPE_CHECKING:
    from .program import PrepProgram

#: 이 워드 수 이상인 지역 배열은 작업 공간 대신 힙에 둡니다. 시나리오 축이 있는 배열은 수백 MB 일 수 있습니다.
_HEAP_WORDS = 1 << 15
#: 반환값과 Record 의 필드가 가질 수 있는 자료형입니다. 문자(`U`)도 됩니다. 메모리에 저장한 8바이트에서 파이썬의 값을
#: 그대로 되살립니다.
_DTYPES = frozenset({np.dtype(np.float64), np.dtype(np.int64), np.dtype(np.bool_)})


class PrepEmitter(Inputs):
    """준비 프로그램의 정의 하나입니다."""

    scratch_base = "XS"

    def __init__(self, program: PrepProgram, definition: ir.Definition) -> None:
        _require_supported(definition)
        #: 대입하지 않은 채 읽을 수 있는 지역 이름과, `try` 안에서 대입하는 지역 이름입니다.
        self._unbound = possibly_unbound(definition)
        self._in_try = assigned_in_try(definition)
        #: 읽는 정의입니다.
        self.reads: set[str] = set()
        inference = program.infer(definition)
        facts = LaneFacts(definition, inference, lane=False, reads_lane=lambda name: False, uniform={})
        super().__init__(program, definition, inference, lane=False, facts=facts)
        self.program = program

    def reset(self) -> None:
        super().reset()
        #: 힙에 둔 배열을 가리키는 C 이름입니다.
        self._heaps: list[str] = []

    # ---- 함수 ------------------------------------------------------------------------------------

    def head(self) -> str:
        return f"static void q_{self.name}(uju_ctx *ctx, uju_pst *st, int64_t t)"

    def return_place(self) -> str:
        return f"uju_storage(st, K_{self.name}, t)"

    def declarations(self) -> None:
        super().declarations()
        for name in self._heaps:
            self.line(f"double *volatile {name} = NULL;")

    def declare_local(self, name: str, t: T) -> None:
        volatile = "volatile " if name in self._in_try else ""
        self.line(f"{declare(t, f'{volatile}L_{name}')} = 0;")
        if name in self._unbound:
            self.line(f"{volatile}uint8_t B_{name} = 0;")

    def open_scratch(self, words: int) -> None:
        self.line(f"uint64_t *{self.scratch_base} = uju_scratch(ctx, st, {words});")
        super().open_scratch(words)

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

    def make_zeros(self, target: ir.Local, call: ir.Call) -> None:
        t = self.zeros_type(target, call)
        words = math.prod(t.shape)
        if words < _HEAP_WORDS:
            super().make_zeros(target, call)
            return
        # 처음 만들 때는 0 으로 채워진 메모리를 받고, 루프에서 다시 만들면 같은 메모리를 0 으로 채웁니다.
        heap = self.fresh("H")
        self._heaps.append(heap)
        self.line(f"if (!{heap}) {heap} = uju_heap(ctx, {words}); else uju_zero({heap}, {words});")
        self.assign_local(target.name, Val(f"(({c_type(t)}){heap})", t), call)

    # ---- 다른 정의 -------------------------------------------------------------------------------

    def read_property(self, node: ir.ModelRead) -> Val:
        return self.read_place(f"uju_property(ctx, st, K_{node.name})", self._read(node))

    def read_time(self, node: ir.ModelRead, index: Val) -> Val:
        return self.read_place(f"uju_time_value(ctx, st, K_{node.name}, {index.code})", self._read(node))

    def _read(self, node: ir.ModelRead) -> T:
        """정의를 읽는다고 기록하고, 그 값의 타입을 반환합니다."""
        if node.name not in self.program.names:
            raise self.fail(node, f"{node.name} is not in the prep program")
        self.reads.add(node.name)
        return self.program.value_type(node.name)

    # ---- Record 의 필드 --------------------------------------------------------------------------

    def target_field(self, target: ir.Field, node: ir.Node) -> tuple[Val, Field]:
        """배열 필드는 받지 않습니다.

        파이썬은 필드에 대입하면 새 배열로 바꾸므로, 그 배열을 가리키던 이름의 값이 달라집니다.
        """
        record, field = super().target_field(target, node)
        if field.shape:
            raise self.fail(node, "an assignment to a whole array field")
        return record, field


def _require_supported(definition: ir.Definition) -> None:
    """옮길 수 있는 정의인지 확인합니다."""
    name, returns = definition.name, definition.returns
    if definition.rejections:
        raise CompileError(f"{name}: a form outside the spec: {definition.rejections[0].describe()}")
    if definition.is_time_method and "t" in ir.assigned_names(definition.body):
        raise CompileError(f"{name}: the time method assigns t again")
    if sum(isinstance(node, ir.ReturnSlot) for node in ir.walk(definition.body)) > 1:
        raise CompileError(f"{name}: return_value() is called twice")
    if returns is None:
        raise CompileError(f"{name}: no return annotation")
    for place, dtype in _stored_dtypes(returns).items():
        if dtype not in _DTYPES and dtype.kind != "U":
            raise CompileError(f"{name}: a prep program cannot store {place} of dtype {dtype}")


def _stored_dtypes(returns: ParsedReturnType) -> dict[str, np.dtype]:
    """반환값이나, 반환하는 Record 의 필드마다의 자료형입니다."""
    if not returns.is_record:
        return {"the returned value": np.dtype(returns.dtype)}
    return {f"field {field}": np.dtype(dtype) for field, (dtype, _) in returns.record_cls._field_info.items()}
