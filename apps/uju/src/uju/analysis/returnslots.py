"""정의가 반환할 값을 `return_value()` 로 만드는 호출을 검사합니다.

C 엔진은 `return_value(…)` 를 인자와 무관하게 그 정의의 저장 위치로 읽고, 파이썬은 호출할 때마다 0 으로 채운 새 값을
만듭니다. 그래서 두 번 호출하거나 반환 타입과 다른 인자를 주면 두 경로의 값이 달라집니다. 저장 위치에 값을 쓰고 돌려주지
않아도 달라집니다. C 엔진에는 쓴 값이 남고 파이썬은 `None` 을 0 으로 채운 새 값으로 바꿉니다. 정의 안에서 Record 를
생성하는 것도 C 엔진이 할 수 없는 일이라 여기서 찾습니다.
"""

from __future__ import annotations

import ast
from collections.abc import Collection, Mapping
from types import ModuleType
from typing import Any, NamedTuple

from ..callforms import (
    RETURN_VALUE,
    RETURN_VALUE_CALL,
    RETURN_VALUE_OTHER,
    record_construction,
    return_slot_call,
)
from ..modelpackage import RECORD_MODULE
from ..schema import Record
from .astscope import definition_node
from .info import ReturnKind


class _SlotCall(NamedTuple):
    """`return_value(…)` 호출 하나입니다. 줄과 열은 정의 소스 안의 위치입니다."""

    line: int
    column: int
    text: str
    #: `RETURN_VALUE_CALL`, `RETURN_VALUE_OTHER`, 또는 인자로 준 Record 클래스의 이름입니다.
    made: str
    argument: ast.expr | None


class _SlotCallVisitor(ast.NodeVisitor):
    """정의 본문의 `return_value(…)` 호출과 Record 생성을 모읍니다. 데코레이터와 타입 주석은 보지 않습니다."""

    def __init__(self, record_names: Collection[str], namespace: Mapping[str, Any] | None) -> None:
        self.record_names = record_names
        self.namespace = namespace
        self.calls: list[_SlotCall] = []
        #: Record 생성 하나의 `(줄, 열, 호출의 소스, 클래스의 소스)` 입니다.
        self.constructions: list[tuple[int, int, str, str]] = []

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        for statement in node.body:
            self.visit(statement)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        for statement in node.body:
            self.visit(statement)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self.visit(node.target)
        if node.value is not None:
            self.visit(node.value)

    def visit_Call(self, node: ast.Call) -> None:
        made = return_slot_call(node, self.record_names, self.namespace)
        if made is not None:
            argument = node.args[0] if node.args else None
            self.calls.append(_SlotCall(node.lineno, node.col_offset, ast.unparse(node), made, argument))
        elif record_construction(node, self.record_names) is not None and self._names_a_record(node.func):
            self.constructions.append((node.lineno, node.col_offset, ast.unparse(node), ast.unparse(node.func)))
        self.generic_visit(node)

    def _names_a_record(self, func: ast.expr) -> bool:
        """이름이 Record 클래스를 가리키는지 봅니다. 모델이 같은 이름의 함수를 정의했으면 거짓입니다."""
        if not isinstance(func, ast.Name) or self.namespace is None or func.id not in self.namespace:
            return True
        return _is_record_class(self.namespace[func.id])


def _is_record_class(value: Any) -> bool:
    return isinstance(value, type) and issubclass(value, Record)


def _resolve_dotted(expr: ast.expr | None, namespace: Mapping[str, Any]) -> Any:
    """`St` 나 `records.St` 가 가리키는 객체입니다. 찾지 못하면 `None` 입니다."""
    if isinstance(expr, ast.Name):
        return namespace.get(expr.id)
    if isinstance(expr, ast.Attribute):
        owner = _resolve_dotted(expr.value, namespace)
        if isinstance(owner, (ModuleType, type)):
            return getattr(owner, expr.attr, None)
    return None


def _right_form(return_type: Any, return_kind: ReturnKind) -> str | None:
    """반환 타입에 맞는 `return_value` 호출입니다. 배열과 Record 가 아니면 `None` 입니다."""
    if return_kind is ReturnKind.NDARRAY:
        return f"{RETURN_VALUE}()"
    if return_kind is not ReturnKind.RECORD:
        return None
    in_record_module = return_type.__module__.rpartition(".")[2] == RECORD_MODULE
    return f"{RETURN_VALUE}({f'{RECORD_MODULE}.' if in_record_module else ''}{return_type.__name__})"


def _annotation_mismatch(
    call: _SlotCall,
    return_type: Any,
    return_kind: ReturnKind,
    record_classes: Mapping[str, type],
    namespace: Mapping[str, Any] | None,
) -> str | None:
    """반환 타입과 맞지 않는 `return_value(…)` 호출이면 어떻게 다른지 적습니다. 맞으면 `None` 입니다."""
    returns_array = return_kind is ReturnKind.NDARRAY
    shown = "array" if returns_array else getattr(return_type, "__name__", None) or repr(return_type)
    right = _right_form(return_type, return_kind)
    fix = f"; {right}" if right else ""
    if call.made == RETURN_VALUE_OTHER:
        return f"{call.text} whose argument is not a single package Record class (return type {shown}){fix}"
    if call.made == RETURN_VALUE_CALL:
        if return_kind is ReturnKind.RECORD:
            return f"{call.text} without an argument for a Record return (return type {shown}){fix}"
        if not returns_array:
            return f"{call.text} for a non-array return (return type {shown}); return the value as is"
        return None
    if returns_array:
        return f"{call.text} taking a Record for an array return (return type {shown}){fix}"
    # 이름이 같은 Record 가 두 모듈에 있을 수 있으므로 정의가 보는 객체를 먼저 찾습니다.
    made = _resolve_dotted(call.argument, namespace or {})
    if not _is_record_class(made):
        made = record_classes.get(call.made)
    if made is not return_type:
        return f"{call.text} taking a Record that is not the return type (return type {shown}){fix}"
    return None


def return_slot_calls(
    tree: ast.AST,
    start_line: int,
    return_type: Any,
    return_kind: ReturnKind,
    record_classes: Mapping[str, type],
    namespace: Mapping[str, Any] | None,
) -> list[tuple[int, str]]:
    """정의 하나에서 두 경로의 값이 달라지는 호출의 `(소스 파일의 줄, 설명)` 입니다.

    - 정의 안에서 Record 를 생성합니다.
    - `return_value(…)` 를 두 번 이상 호출합니다. C 엔진에서는 나중 호출이 같은 저장 위치를 다시 0 으로 채웁니다.
    - `return_value(…)` 의 인자가 반환 타입과 맞지 않습니다. 반환 타입을 알 수 없는 정의에서는 검사하지 않습니다.
    - `return_value(…)` 를 호출한 뒤에 값을 돌려주지 않고 끝나는 길이 있습니다.
    """
    visitor = _SlotCallVisitor(record_classes, namespace)
    visitor.visit(tree)
    offset = max(start_line, 1) - 1
    found = [
        (
            line + offset,
            (
                f"Record creation {text} inside a definition; the C engine cannot create this new value: "
                f"{RETURN_VALUE}({record})"
            ),
        )
        for line, _, text, record in sorted(visitor.constructions)
    ]
    calls = sorted(visitor.calls, key=lambda call: (call.line, call.column))
    for call in calls:
        if call is not calls[0]:
            first = f"first: line {calls[0].line + offset} {calls[0].text}"
            found.append((call.line + offset, f"second return slot creation {call.text} in one definition ({first})"))
        if return_kind is not ReturnKind.UNKNOWN:
            mismatch = _annotation_mismatch(call, return_type, return_kind, record_classes, namespace)
            if mismatch is not None:
                found.append((call.line + offset, mismatch))
    if calls:
        valueless = (
            f"a path that returns no value after {calls[0].text}; the C engine keeps what was written to the return "
            "slot and the Python path returns zeros: return the value on every path"
        )
        found.extend((line + offset, valueless) for line in _valueless_ends(tree, calls))
    return found


def _valueless_ends(tree: ast.AST, calls: list[_SlotCall]) -> list[int]:
    """`return_value(…)` 를 호출한 뒤에 정의가 값을 돌려주지 않고 끝나는 줄입니다.

    값 없는 `return`, `return None`, 본문의 끝까지 내려가는 길입니다. 본문의 끝은 마지막 문장이 시작하는 줄로 알립니다.
    호출하기 전에 끝나는 길은 세지 않습니다. 그 길에서는 두 경로가 모두 0 을 돌려줍니다.
    """
    function = definition_node(tree) if isinstance(tree, ast.Module) else None
    if function is None:
        return []
    flow = _SlotFlow({(call.line, call.column) for call in calls})
    falls, called = flow.run(function.body, False)
    if falls and called:
        flow.ends.add(function.body[-1].lineno)
    return sorted(flow.ends)


#: 문장들을 지난 뒤의 상태입니다. `(다음 문장으로 내려가는 길이 있는지, 그 길에서 반환값을 이미 받았을 수 있는지)` 입니다.
_Flow = tuple[bool, bool]


def _either(left: _Flow, right: _Flow) -> _Flow:
    """두 갈래 가운데 하나를 지난 뒤의 상태입니다."""
    return left[0] or right[0], (left[0] and left[1]) or (right[0] and right[1])


class _SlotFlow:
    """정의의 문장을 차례로 따라가며, 반환값을 받은 뒤에 값 없이 끝나는 `return` 의 줄을 모읍니다.

    조건의 참거짓은 보지 않습니다. 조건이 상수 `True` 이고 `break` 가 없는 `while` 만 끝나지 않는 반복문으로 봅니다.
    """

    def __init__(self, sites: set[tuple[int, int]]) -> None:
        #: `return_value(…)` 호출의 `(줄, 열)` 입니다.
        self.sites = sites
        self.ends: set[int] = set()

    def calls(self, *nodes: ast.AST | None) -> bool:
        """노드들 안에 `return_value(…)` 호출이 있는지 봅니다."""
        return any(
            isinstance(inner, ast.Call) and (inner.lineno, inner.col_offset) in self.sites
            for node in nodes
            if node is not None
            for inner in ast.walk(node)
        )

    def run(self, body: list[ast.stmt], called: bool) -> _Flow:
        for statement in body:
            falls, called = self.step(statement, called)
            if not falls:
                return False, called
        return True, called

    def step(self, statement: ast.stmt, called: bool) -> _Flow:
        match statement:
            case ast.Return(value=value):
                called = called or self.calls(value)
                if called and (value is None or (isinstance(value, ast.Constant) and value.value is None)):
                    self.ends.add(statement.lineno)
                return False, called
            case ast.Raise():
                return False, called
            case ast.If(test=test, body=body, orelse=orelse):
                called = called or self.calls(test)
                return _either(self.run(body, called), self.run(orelse, called))
            case ast.For(iter=header, body=body, orelse=orelse) | ast.While(test=header, body=body, orelse=orelse):
                # 본문은 여러 번 실행되므로, 본문의 호출은 다음 번 본문의 처음보다 앞섭니다.
                called = called or self.calls(header, *body)
                self.run(body, called)
                if isinstance(statement, ast.While) and _is_true(header) and not _breaks(statement):
                    return False, called
                return self.run(orelse, called)
            case ast.With(items=items, body=body):
                return self.run(body, called or self.calls(*(item.context_expr for item in items)))
            case ast.Try(body=body, handlers=handlers, orelse=orelse, finalbody=finalbody):
                # 예외는 본문의 어느 문장에서나 날 수 있으므로, `except` 와 `finally` 는 본문의 호출 뒤일 수 있습니다.
                raised = called or self.calls(*body)
                done = self.run(body, called)
                if done[0]:
                    done = self.run(orelse, done[1])
                for handler in handlers:
                    done = _either(done, self.run(handler.body, raised))
                if not finalbody:
                    return done
                falls, after = self.run(finalbody, raised or done[1])
                return done[0] and falls, after
            case _:
                return True, called or self.calls(statement)


def _is_true(test: ast.expr) -> bool:
    return isinstance(test, ast.Constant) and bool(test.value)


def _breaks(loop: ast.While) -> bool:
    """이 반복문을 끝내는 `break` 가 있는지 봅니다. 안쪽 반복문의 `break` 는 세지 않습니다."""
    pending: list[ast.AST] = list(loop.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Break):
            return True
        if not isinstance(node, (ast.For, ast.While)):
            pending.extend(ast.iter_child_nodes(node))
    return False


class _ReturnedSlotVisitor(ast.NodeVisitor):
    """`return_value(records.X)` 를 받은 변수를 기억하고, `return` 문이 그 변수를 식에 쓰는 위치를 모읍니다."""

    def __init__(self, record_names: Collection[str], namespace: Mapping[str, Any] | None) -> None:
        self.record_names = record_names
        self.namespace = namespace
        self.slots: set[str] = set()
        self.found: list[tuple[str, int]] = []

    def _makes_slot(self, value: ast.expr | None) -> bool:
        return isinstance(value, ast.Call) and return_slot_call(value, self.record_names, self.namespace) is not None

    def visit_Assign(self, node: ast.Assign) -> None:
        if self._makes_slot(node.value):
            self.slots.update(target.id for target in node.targets if isinstance(target, ast.Name))
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if self._makes_slot(node.value) and isinstance(node.target, ast.Name):
            self.slots.add(node.target.id)
        self.generic_visit(node)

    def visit_Return(self, node: ast.Return) -> None:
        if node.value is None or isinstance(node.value, ast.Name):
            return
        for name in ast.walk(node.value):
            if isinstance(name, ast.Name) and name.id in self.slots:
                self.found.append((name.id, node.lineno))
                break


def operated_return_slots(
    tree: ast.AST, start_line: int, record_names: Collection[str], namespace: Mapping[str, Any] | None
) -> list[tuple[str, int]]:
    """Record 를 돌려주는 정의의 `return` 문이 그 Record 를 식에 쓰는 위치의 `(변수 이름, 소스 파일의 줄)` 입니다.

    `return rec` 처럼 변수 하나를 그대로 반환하는 것은 세지 않습니다.
    """
    visitor = _ReturnedSlotVisitor(record_names, namespace)
    visitor.visit(tree)
    return [(name, line + max(start_line, 1) - 1) for name, line in visitor.found]
