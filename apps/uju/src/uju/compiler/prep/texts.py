"""해석기와 같은 값을 내는 문자의 연산입니다.

문자의 값은 커널에서처럼 코드이지만, 준비 프로그램은 문자를 새로 만들 수 있습니다. 새 문자의 코드는 런타임이 계약마다
정합니다.

모델의 문자 배열은 numpy 의 고정폭 배열이라 원소를 쓸 때 64자에서 잘립니다. `text_array` 로 만든 배열만 길이에 제한이
없습니다 (`T.unbounded`). 파이썬에서는 두 배열의 자료형이 다르므로, 정의가 어느 쪽을 돌려주는지도 기록해 해석기에 같은
자료형으로 넘깁니다.
"""

from __future__ import annotations

import dataclasses

import numpy as np

from ...ir import nodes as ir
from ...schema import TYPE_DTYPES
from ..emit.values import T, Val
from ..failures import CompileError
from ..layout import Field
from .numbers import Numbers

#: 고정폭 문자 배열과 Record 의 문자 필드가 담는 글자 수입니다.
TEXT_WIDTH = np.dtype(TYPE_DTYPES[str]).itemsize // np.dtype("U1").itemsize


class Texts(Numbers):
    """문자를 옮기는 메서드입니다."""

    def reset(self) -> None:
        super().reset()
        #: 돌려준 문자 배열마다, 길이에 제한이 없는지입니다.
        self._returned: set[bool | None] = set()

    # ---- 값 --------------------------------------------------------------------------------------

    def binary(self, op: str, left: Val, right: Val, node: ir.Node) -> Val:
        if op != "+" or left.t.kind != "s" or right.t.kind != "s":
            return super().binary(op, left, right, node)
        if left.known and right.known:
            return self.constant(left.const + right.const)
        return Val(f"uju_text_concat(ctx, {left.code}, {right.code})", T("s"))

    def float_of(self, value: Val, node: ir.Call) -> Val:
        if value.t.kind != "s" or value.known:
            return super().float_of(value, node)
        return Val(f"uju_text_to_num(ctx, {value.code})", T("f"))

    def expr_text(self, node: ir.Text) -> Val:
        """f-string 입니다. 문자와 정수만 받습니다. 정수는 십진수로 적습니다."""
        found = self.constant("")
        for part in node.parts:
            found = self.binary("+", found, self.in_order(self._text_part(part, node)), node)
        return found

    def _text_part(self, part: str | tuple[ir.Node, int, object], node: ir.Text) -> Val:
        if isinstance(part, str):
            return self.constant(part)
        value, conversion, form = part
        if form or conversion not in (-1, ord("s")):
            raise self.fail(node, "an f-string with a format or a conversion")
        found = self.expr(value)
        if found.t.kind == "s":
            return found
        if found.t.kind != "i":
            raise self.fail(node, f"a value in an f-string is not a string or an integer ({found.t.kind})")
        return self.constant(str(found.const)) if found.known else Val(f"uju_int_text(ctx, {found.code})", T("s"))

    # ---- 함수 ------------------------------------------------------------------------------------

    def _text(self, value: Val, node: ir.Node) -> str:
        if value.t.kind != "s":
            raise self.fail(node, f"expects a string but the value is not one ({value.t.kind})")
        return value.code

    def _count(self, value: Val, node: ir.Call) -> str:
        """글자 수나 글자의 위치입니다."""
        return self.in_order(self.whole(value, node)).code

    def call_uju_text_left(self, node: ir.Call) -> Val:
        text, count = self.arguments(node, 2)
        return Val(f"uju_text_left(ctx, {self._text(text, node)}, {self._count(count, node)})", T("s"))

    def call_uju_text_right(self, node: ir.Call) -> Val:
        text, count = self.arguments(node, 2)
        return Val(f"uju_text_right(ctx, {self._text(text, node)}, {self._count(count, node)})", T("s"))

    def call_uju_text_mid(self, node: ir.Call) -> Val:
        text, start, count = self.arguments(node, 3)
        part = f"{self._text(text, node)}, {self._count(start, node)}, {self._count(count, node)}"
        return Val(f"uju_text_mid(ctx, {part})", T("s"))

    def call_uju_text_length(self, node: ir.Call) -> Val:
        (text,) = self.arguments(node, 1)
        return Val(f"uju_text_length({self._text(text, node)})", T("i"))

    def call_uju_text_to_num(self, node: ir.Call) -> Val:
        (text,) = self.arguments(node, 1)
        return Val(f"uju_text_to_num(ctx, {self._text(text, node)})", T("f"))

    def call_uju_num_to_text(self, node: ir.Call) -> Val:
        value, digits = self.arguments(node, 2)
        if self.number(value, node).t.kind == "b":
            raise self.fail(node, "num_to_text() of a bool")
        number = self.in_order(self.to_kind(value, "f")).code
        return Val(f"uju_num_to_text(ctx, {number}, {self._count(digits, node)})", T("s"))

    def call_uju_text_at(self, node: ir.Call) -> Val:
        array, index, inside = self.at_element(node)
        if array.t.item != "s":
            raise self.fail(node, "the first argument of text_at is not a string array")
        return self.load(array, index, inside=inside)

    # ---- 배열과 Record 에 쓰기 -------------------------------------------------------------------

    def stmt_assign(self, node: ir.Assign) -> None:
        match node:
            case ir.Assign(target=ir.Local(name=name), value=ir.Call(function="uju.text_array") as call):
                self.assign_local(name, self._text_array(call), node)
            case _:
                super().stmt_assign(node)

    def _text_array(self, call: ir.Call) -> Val:
        """`text_array(…)` 입니다. 빈 문자열의 코드는 0 입니다."""
        if call.keywords:
            raise self.fail(call, "text_array does not accept keyword arguments")
        t = T("array", item="s", shape=self.static_shape(call.args, call), unbounded=True)
        words = int(np.prod(t.shape))
        pointer = self.scratch(words)
        self.line(f"uju_zero({pointer}, {words});")
        return Val(f"((int64_t *){pointer})", t)

    def store(self, array: Val, index: Val, value: Val, node: ir.Node, *, inside: str | None = None) -> None:
        if array.t.item == "s" and not array.t.unbounded and _may_be_long(value):
            value = Val(f"uju_text_clip(ctx, {value.code}, {TEXT_WIDTH})", T("s"))
        super().store(array, index, value, node, inside=inside)

    def store_field(self, record: Val, field: Field, value: Val, node: ir.Node) -> None:
        if field.kind == "s" and _may_be_long(value):
            value = self.in_order(Val(f"uju_text_fit(ctx, {value.code}, {TEXT_WIDTH})", T("s")))
        super().store_field(record, field, value, node)

    # ---- return ----------------------------------------------------------------------------------

    def stmt_return(self, node: ir.Return) -> None:
        if self.shape.item == "s":
            t = T("none") if node.value is None else self.probe(node.value).t
            self._returned.add(t.unbounded if t.kind == "array" else False)
        super().stmt_return(node)

    def return_whole(self, value: Val, node: ir.Node) -> None:
        if value.t.kind != "array" or value.t.item != "s":
            super().return_whole(value, node)
        elif value.code != self.return_storage.code:
            # 해석기는 배열을 그대로 돌려주므로 원소를 자르지 않습니다.
            storage = self.return_storage
            self.copy(dataclasses.replace(storage, t=dataclasses.replace(storage.t, unbounded=True)), value, node)

    @property
    def returns_unbounded(self) -> bool:
        """길이에 제한이 없는 문자 배열을 돌려주는지입니다.

        분기마다 다르거나 알 수 없으면 :class:`CompileError` 입니다.
        """
        found = self._returned or {False}
        if len(found) > 1 or None in found:
            raise CompileError(f"{self.name}: cannot decide the dtype of the returned string array")
        return True in found


def _may_be_long(value: Val) -> bool:
    return value.t.kind == "s" and not (value.known and len(value.const) <= TEXT_WIDTH)
