"""표준 파일(`records.py`, `enums.py`, `sizes.py`)의 정의를 소스에서 읽고, 모델이 그 정의를 쓰는지 봅니다."""

from __future__ import annotations

import ast
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from typing import NamedTuple

import numpy as np

from ..callforms import RETURN_VALUE
from ..schema import Record
from .info import AttributeInfo, ReturnKind

_CONSTANT_NAME = re.compile(r"[A-Z][A-Z0-9_]*")


# =============================================================================
# 정의
# =============================================================================


class Definitions(NamedTuple):
    """파일 하나의 최상위에서 정의한 것입니다. 같은 이름을 두 번 정의하면 두 번 들어 있습니다."""

    #: `NUM_FUNDS = 8` 처럼 대문자로만 적은 이름입니다.
    constants: list[str]
    classes: list[ast.ClassDef]

    @classmethod
    def of(cls, source: str, filename: str = "<unknown>") -> Definitions:
        body = ast.parse(source, filename).body
        return cls(
            [name for name in map(constant_name, body) if name is not None],
            [node for node in body if isinstance(node, ast.ClassDef)],
        )

    def class_names(self) -> list[str]:
        return [node.name for node in self.classes]

    def repeated_members(self) -> list[tuple[str, str]]:
        """클래스 안에서 다시 정의한 필드나 멤버입니다. `(클래스, 이름)` 입니다."""
        return [(node.name, name) for node in self.classes for name in repeated(_member_names(node))]


def constant_name(statement: ast.stmt) -> str | None:
    """상수를 정의하는 문장이면 그 이름입니다."""
    match statement:
        case ast.Assign(targets=[ast.Name(id=name)]) if _CONSTANT_NAME.fullmatch(name):
            return name
    return None


def _member_names(node: ast.ClassDef) -> list[str]:
    names: list[str] = []
    for statement in node.body:
        match statement:
            case ast.Assign(targets=[ast.Name(id=name)]) | ast.AnnAssign(target=ast.Name(id=name)):
                names.append(name)
    return names


def repeated(names: Iterable[str]) -> list[str]:
    """두 번째부터 나오는 이름입니다. 세 번 나오면 두 번 들어 있습니다."""
    seen: set[str] = set()
    again: list[str] = []
    for name in names:
        if name in seen:
            again.append(name)
        seen.add(name)
    return again


class NameCollision(NamedTuple):
    """두 파일이나 한 파일 안에서 같은 이름을 두 번 정의한 것입니다."""

    #: `duplicate_constant`, `duplicate_class`, `constant_class_conflict` 가운데 하나입니다.
    kind: str
    name: str
    #: 먼저 정의한 파일과 나중에 정의한 파일입니다. 상수와 클래스의 이름이 같으면 상수의 파일이 먼저입니다.
    files: tuple[str, str]


def name_collisions(files: Mapping[str, Definitions]) -> list[NameCollision]:
    """파일들이 함께 정의한 이름입니다. 파일 이름마다의 정의를 받습니다."""
    constants: dict[str, str] = {}
    classes: dict[str, str] = {}
    found: list[NameCollision] = []
    for file, definitions in files.items():
        for kind, names, owners in (
            ("duplicate_constant", definitions.constants, constants),
            ("duplicate_class", definitions.class_names(), classes),
        ):
            for name in names:
                if name in owners:
                    found.append(NameCollision(kind, name, (owners[name], file)))
                owners.setdefault(name, file)
    return found + [
        NameCollision("constant_class_conflict", name, (file, classes[name]))
        for name, file in constants.items()
        if name in classes
    ]


# =============================================================================
# 정의를 쓰는 곳
# =============================================================================


def names_read(trees: Iterable[ast.AST]) -> set[str]:
    """소스가 읽는 이름입니다. `sizes.NUM_FUNDS` 에서는 `NUM_FUNDS` 이고, 모델 속성을 읽는 `self.X` 는 뺍니다."""
    found: set[str] = set()
    for tree in trees:
        for node in ast.walk(tree):
            match node:
                case ast.Name(id=name, ctx=ast.Load()) | ast.alias(name=name, asname=str()):
                    found.add(name)
                case ast.Attribute(value=ast.Name(id="self")):
                    pass
                case ast.Attribute(attr=name, ctx=ast.Load()):
                    found.add(name)
    return found


class RecordUses(NamedTuple):
    """모델이 Record 를 쓰는 방식입니다."""

    #: 모델이 쓰는 Record 마다 읽거나 대입하는 이름입니다.
    names: dict[type[Record], set[str]]
    #: `(Record, 필드)` 마다 읽은 값을 정수와 실수 가운데 무엇으로 쓰는지입니다.
    kinds: Mapping[tuple[type[Record], str], set[type]]

    def unused_fields(self, record: type[Record]) -> list[str]:
        """Record 에 있지만 모델이 쓰지 않는 필드입니다."""
        return [field for field in record._field_names if field not in self.names[record]]

    def missing_fields(self, record: type[Record]) -> list[str]:
        """모델이 쓰지만 Record 에 없는 필드입니다."""
        return sorted(name for name in self.names[record] if not hasattr(record, name))

    def integer_fields(self, record: type[Record]) -> list[str]:
        """`float` 로 선언했지만 정수로만 쓰는 필드입니다. 정수와 같은지 비교하거나 배열의 위치로 씁니다."""
        return [
            field
            for field, declared in record._field_info.items()
            if declared == (np.dtype(float), ()) and self.kinds.get((record, field)) == {int}
        ]


def record_uses(trees: Iterable[ast.AST], attributes: Mapping[str, AttributeInfo]) -> RecordUses:
    """소스에서 Record 의 필드를 쓰는 곳을 모읍니다.

    속성이 반환하는 Record 와 그것을 담은 지역 변수를 봅니다. 함수의 인자로 받은 Record 는 어느 클래스인지 모르므로 보지
    않습니다.
    """
    returned = {name: info.return_type for name, info in attributes.items() if info.return_kind is ReturnKind.RECORD}
    visitor = _RecordVisitor(returned)
    for tree in trees:
        visitor.visit(tree)
    return RecordUses(visitor.names, visitor.kinds)


class _RecordVisitor(ast.NodeVisitor):
    def __init__(self, returned: Mapping[str, type[Record]]) -> None:
        self._returned = returned
        #: 지금 보는 함수의 이름과, Record 를 담은 지역 변수입니다.
        self._function = ""
        self._locals: dict[str, type[Record]] = {}
        self.names: dict[type[Record], set[str]] = {record: set() for record in returned.values()}
        self.kinds: defaultdict[tuple[type[Record], str], set[type]] = defaultdict(set)

    def _record(self, node: ast.expr | None) -> type[Record] | None:
        """식의 값이 Record 이면 그 클래스입니다."""
        match node:
            case ast.Name(id=name):
                return self._locals.get(name)
            case ast.Attribute(value=ast.Name(id="self"), attr=name):
                return self._returned.get(name)
            case ast.Call(func=ast.Attribute(value=ast.Name(id="self")) as method):
                return self._record(method)
            case ast.Call(func=ast.Name(id=name)) if name == RETURN_VALUE:
                return self._returned.get(self._function)
        return None

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        outer = self._function, self._locals
        self._function, self._locals = node.name, dict(self._locals)
        self.generic_visit(node)
        self._function, self._locals = outer

    def visit_Assign(self, node: ast.Assign) -> None:
        self._bind(node.targets, node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._bind([node.target], node.value)
        self.generic_visit(node)

    def _bind(self, targets: Iterable[ast.expr], value: ast.expr | None) -> None:
        if (record := self._record(value)) is not None:
            self._locals |= {target.id: record for target in targets if isinstance(target, ast.Name)}

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if (record := self._record(node.value)) is not None:
            self.names[record].add(node.attr)
        self.generic_visit(node)

    # ---- 필드의 값을 정수나 실수로 쓰는 식 -------------------------------------------------------

    def _used_as(self, kind: type, node: ast.expr) -> None:
        if isinstance(node, ast.Attribute) and (record := self._record(node.value)) is not None:
            self.kinds[record, node.attr].add(kind)

    def visit_Compare(self, node: ast.Compare) -> None:
        left = node.left
        for operator, right in zip(node.ops, node.comparators, strict=True):
            for operand, other in ((left, right), (right, left)):
                kind = _literal_kind(other)
                if kind is float or (kind is int and isinstance(operator, (ast.Eq, ast.NotEq))):
                    self._used_as(kind, operand)
            left = right
        self.generic_visit(node)

    def visit_BinOp(self, node: ast.BinOp) -> None:
        for operand, other in ((node.left, node.right), (node.right, node.left)):
            if isinstance(node.op, ast.Div) or _literal_kind(other) is float:
                self._used_as(float, operand)
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        for index in node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]:
            self._used_as(int, index)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Name) and node.func.id == "range":
            for argument in node.args:
                self._used_as(int, argument)
        self.generic_visit(node)


def _literal_kind(node: ast.expr) -> type | None:
    """숫자 리터럴의 타입입니다. 부호가 붙은 것도 봅니다."""
    match node:
        case ast.Constant(value=int() | float() as value) if not isinstance(value, bool):
            return type(value)
        case ast.UnaryOp(op=ast.USub() | ast.UAdd(), operand=operand):
            return _literal_kind(operand)
    return None
