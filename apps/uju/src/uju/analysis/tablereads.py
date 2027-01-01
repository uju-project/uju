"""정의가 리터럴 이름으로 어느 표를 읽는지 소스에서 찾습니다. 실행하기 전에 표 파일과 비교합니다."""

from __future__ import annotations

import ast
from collections.abc import Iterable, Mapping

from .astscope import definition_node
from .info import AttributeInfo, TableRead, TableReads, TableReadSite

#: 표를 읽는 프레임워크 메서드와, 표 이름이 몇 번째 인자인지입니다.
TABLE_READ_METHODS: Mapping[str, int] = {
    "table_lookup": 0,
    "table_lookup_text": 0,
    "table_cell": 0,
    "table_cell_text": 0,
    "table_row_count": 0,
    "table_column_count": 0,
    "scenario_column": 0,
    "scenario_column_date": 0,
    "grid_ref": 1,
}

#: 키로 행을 찾는 메서드입니다. 표 이름 뒤의 인자가 모두 키이고, 마지막 하나는 컬럼 이름일 수 있습니다.
TABLE_KEYED_METHODS = frozenset({"table_lookup", "table_lookup_text"})

#: 시나리오 표를 읽는 메서드와, 키 뒤에 오는 인자의 수입니다. 연도와 월이면 2, 날짜 하나면 1 입니다.
TABLE_SCENARIO_METHODS: Mapping[str, int] = {"scenario_column": 2, "scenario_column_date": 1, "grid_ref": 0}

#: 행 번호와 컬럼 이름으로 읽는 메서드입니다.
TABLE_CELL_METHODS = frozenset({"table_cell", "table_cell_text"})

_BRANCHING = (ast.If, ast.Try, ast.For, ast.While, ast.Match, ast.With)


def _literal_text(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _table_read(node: ast.Call, *, guarded: bool) -> TableRead | None:
    """리터럴 이름으로 표를 읽는 호출이면 그 내용을 반환합니다."""
    match node.func:
        case ast.Attribute(value=ast.Name(id="self"), attr=method) if method in TABLE_READ_METHODS:
            position = TABLE_READ_METHODS[method]
        case _:
            return None
    table = _literal_text(node.args[position]) if len(node.args) > position else None
    if table is None:
        return None
    rest = node.args[position + 1 :]
    keys: int | None = None
    column: str | None = None
    if method in TABLE_CELL_METHODS:
        named = (keyword.value for keyword in node.keywords if keyword.arg == "column")
        column = _literal_text(next(named, rest[1] if len(rest) > 1 else None))
    elif not any(isinstance(argument, ast.Starred) for argument in rest):
        if method in TABLE_KEYED_METHODS:
            keys = len(rest)
            column = _literal_text(rest[-1]) if rest else None
        elif method in TABLE_SCENARIO_METHODS:
            keys = len(rest) - TABLE_SCENARIO_METHODS[method]
    return TableRead(method, table, keys, column, guarded)


class _TableReadScanner(ast.NodeVisitor):
    """표를 읽는 호출을 모으고, 그 호출이 언제나 실행되는지 셉니다.

    `depth` 가 0 이면 정의를 부를 때마다 실행되는 위치입니다. 조건문과 반복문의 본문, `and` 와 `or` 의 둘째 항부터, 안쪽
    함수의 본문은 한 단계 안입니다. 앞에 조건에 따라 `return` 하는 문장이 있으면 그 뒤도 한 단계 안입니다.
    """

    def __init__(self) -> None:
        self.depth = 0
        self.found: dict[TableRead, None] = {}

    def _inside(self, nodes: Iterable[ast.AST]) -> None:
        self.depth += 1
        for node in nodes:
            self.visit(node)
        self.depth -= 1

    def visit_statements(self, statements: list[ast.stmt]) -> None:
        for index, statement in enumerate(statements):
            self.visit(statement)
            may_leave = isinstance(statement, _BRANCHING) and any(
                isinstance(node, (ast.Return, ast.Raise)) for node in ast.walk(statement)
            )
            if may_leave:
                self._inside(statements[index + 1 :])
                return

    def visit_If(self, node: ast.If) -> None:
        self.visit(node.test)
        self._inside([*node.body, *node.orelse])

    visit_While = visit_If

    def visit_For(self, node: ast.For | ast.AsyncFor) -> None:
        self.visit(node.iter)
        self._inside([*node.body, *node.orelse])

    visit_AsyncFor = visit_For

    def visit_Try(self, node: ast.Try | ast.TryStar) -> None:
        self._inside([*node.body, *node.handlers, *node.orelse, *node.finalbody])

    visit_TryStar = visit_Try

    def visit_With(self, node: ast.With | ast.AsyncWith) -> None:
        for item in node.items:
            self.visit(item)
        self.visit_statements(node.body)

    visit_AsyncWith = visit_With

    def visit_Match(self, node: ast.Match) -> None:
        self.visit(node.subject)
        self._inside(node.cases)

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> None:
        self._inside(node.body)

    visit_AsyncFunctionDef = visit_ClassDef = visit_FunctionDef

    def visit_Lambda(self, node: ast.Lambda) -> None:
        self._inside([node.body])

    def visit_IfExp(self, node: ast.IfExp) -> None:
        self.visit(node.test)
        self._inside([node.body, node.orelse])

    def visit_BoolOp(self, node: ast.BoolOp) -> None:
        self.visit(node.values[0])
        self._inside(node.values[1:])

    def _visit_comprehension(self, node: ast.ListComp | ast.SetComp | ast.GeneratorExp | ast.DictComp) -> None:
        first, *others = node.generators
        self.visit(first.iter)
        self._inside(first.ifs)
        self._inside(others)
        self._inside([node.key, node.value] if isinstance(node, ast.DictComp) else [node.elt])

    visit_ListComp = visit_SetComp = visit_GeneratorExp = visit_DictComp = _visit_comprehension

    def visit_Call(self, node: ast.Call) -> None:
        read = _table_read(node, guarded=self.depth > 0)
        if read is not None:
            self.found.setdefault(read)
        self.generic_visit(node)


def scan_table_reads(tree: ast.AST) -> tuple[TableRead, ...]:
    """정의 하나에서 리터럴 이름으로 표를 읽는 호출을 소스 순서로 모읍니다.

    실행 중에 만드는 표 이름은 알 수 없어 빠집니다.
    """
    definition = definition_node(tree) if isinstance(tree, ast.Module) else tree
    if not isinstance(definition, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return ()
    scanner = _TableReadScanner()
    scanner.visit_statements(definition.body)
    return tuple(scanner.found)


def table_readers(attributes: Mapping[str, AttributeInfo], names: Iterable[str]) -> TableReads:
    """속성마다 읽는 표를 표마다 읽는 속성으로 바꿉니다."""
    return TableReads.of(
        (read.table, TableReadSite(name, read.method, read.keys, read.column, read.guarded))
        for name in names
        if name in attributes
        for read in attributes[name].table_reads
    )
