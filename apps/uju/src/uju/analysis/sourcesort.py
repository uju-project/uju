"""모델 소스의 정의를 이름순으로 옮깁니다(`uju format`).

- 믹스인 클래스의 메서드와 프로퍼티: :func:`sort_class`
- 표준 파일(`records.py`, `enums.py`, `sizes.py`)의 상수와 클래스: :func:`sort_standard_file`

줄을 옮기기만 하고 코드와 주석을 고치지 않습니다. 정렬한 소스를 다시 정렬하면 그대로입니다. 대소문자는 구별하지
않습니다. 다른 정의를 읽는 정의는 읽히는 정의보다 뒤에 둡니다. 이름순으로만 옮기면 모듈을 임포트할 때 `NameError` 가
납니다.
"""

from __future__ import annotations

import ast
import heapq
from collections import defaultdict
from collections.abc import Sequence
from graphlib import CycleError, TopologicalSorter
from itertools import pairwise
from typing import NamedTuple

from .standardfiles import constant_name


class _Definition(NamedTuple):
    """옮길 수 있는 정의입니다. 위에 붙은 주석도 함께 옮깁니다."""

    name: str
    lines: list[str]
    #: 정의를 실행할 때 읽는 이름입니다(:func:`_names_read`).
    reads: set[str]
    #: 소스에서 차지하는 줄의 범위입니다. 첫 줄이 0 이고 `end` 줄은 넣지 않습니다.
    start: int
    end: int


def _sorted_definitions(definitions: Sequence[_Definition]) -> list[_Definition]:
    """읽히는 정의를 먼저 두면서 이름순으로 정렬합니다. 밑줄로 시작하는 이름은 소스의 순서대로 맨 앞에 둡니다.

    정의들이 서로를 읽어 순서를 정할 수 없으면 그대로 반환합니다.
    """
    by_name = defaultdict(set)
    for index, definition in enumerate(definitions):
        by_name[definition.name].add(index)

    def order(index: int) -> tuple[bool, str, int]:
        name = definitions[index].name
        return (False, "", index) if name.startswith("_") else (True, name.lower(), index)

    sorter = TopologicalSorter(
        {
            index: set().union(*(by_name[name] for name in definition.reads if name in by_name)) - {index}
            for index, definition in enumerate(definitions)
        }
    )
    try:
        sorter.prepare()
    except CycleError:
        return list(definitions)
    result: list[_Definition] = []
    ready: list[tuple[bool, str, int]] = []
    while sorter.is_active():
        for index in sorter.get_ready():
            heapq.heappush(ready, order(index))
        *_, index = heapq.heappop(ready)
        result.append(definitions[index])
        sorter.done(index)
    return result


class _NamesRead(ast.NodeVisitor):
    """문장을 실행할 때 읽는 이름입니다. 함수의 본문은 함수를 부를 때 실행하므로 뺍니다."""

    def __init__(self, statement: ast.stmt, *, lazy_annotations: bool) -> None:
        self.found: set[str] = set()
        #: `from __future__ import annotations` 가 있어 함수의 타입 주석을 실행하지 않는지입니다. 클래스의 필드에 적은
        #: 타입은 Record 를 만들 때 읽으므로 언제나 셉니다.
        self._lazy_annotations = lazy_annotations
        self.visit(statement)

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Load):
            self.found.add(node.id)

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        for child in (*node.decorator_list, node.args, node.returns):
            if child is not None and not (child is node.returns and self._lazy_annotations):
                self.visit(child)

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_arg(self, node: ast.arg) -> None:
        if not self._lazy_annotations:
            self.generic_visit(node)


def _has_lazy_annotations(tree: ast.Module) -> bool:
    return any(
        isinstance(node, ast.ImportFrom)
        and node.module == "__future__"
        and any(alias.name == "annotations" for alias in node.names)
        for node in tree.body
    )


def _first_line(statement: ast.stmt) -> int:
    """문장이 시작하는 줄입니다. 첫 줄이 0 이고, 데코레이터도 문장에 넣습니다."""
    decorators = getattr(statement, "decorator_list", ())
    return min(node.lineno for node in (statement, *decorators)) - 1


# =============================================================================
# 믹스인 클래스
# =============================================================================


def sort_class(source: str, class_name: str) -> str:
    """클래스의 메서드, 프로퍼티, 속성을 이름순으로 옮기고 그 사이를 빈 줄 하나로 맞춥니다.

    정의 위의 주석은 정의에 붙입니다. 클래스 앞과 뒤의 코드는 그대로 둡니다. 클래스 본문에 `for` 나 `if` 같은 문장이
    있거나 한 줄에 문장이 둘 있으면 옮겼을 때 뜻이 달라질 수 있으므로 소스를 그대로 반환합니다.
    """
    tree = ast.parse(source)
    node = next((node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == class_name), None)
    if node is None:
        return source
    lazy_annotations = _has_lazy_annotations(tree)
    lines = source.rstrip().split("\n")
    cursor = header = _header_end(node, lines)

    definitions: list[_Definition] = []
    for statement in node.body[1:] if ast.get_docstring(node) is not None else node.body:
        name = _member_name(statement)
        start, end = _first_line(statement), statement.end_lineno
        if name is None or lines[statement.lineno - 1][: statement.col_offset].strip():
            return source
        comments = [line for line in lines[cursor:start] if line.strip()]
        reads = _NamesRead(statement, lazy_annotations=lazy_annotations).found
        definitions.append(_Definition(name, comments + lines[start:end], reads, cursor, end))
        cursor = end
    if not definitions:
        return source
    body = [line for definition in _sorted_definitions(definitions) for line in ("", *definition.lines)]
    return "\n".join([*lines[:header], *body, *lines[cursor:], ""])


def _is_comment(line: str) -> bool:
    return line.lstrip().startswith("#")


def _header_end(node: ast.ClassDef, lines: list[str]) -> int:
    """클래스의 머리가 끝나는 줄입니다. docstring 이 있으면 머리에 넣고, 첫 정의 위의 주석은 넣지 않습니다."""
    if ast.get_docstring(node) is not None:
        return node.body[0].end_lineno
    end = _first_line(node.body[0])
    while end > node.lineno and (not lines[end - 1].strip() or _is_comment(lines[end - 1])):
        end -= 1
    return end


def _member_name(statement: ast.stmt) -> str | None:
    """클래스 본문에서 이름 하나를 정의하는 문장이면 그 이름입니다."""
    match statement:
        case ast.FunctionDef(name=name) | ast.AsyncFunctionDef(name=name) | ast.ClassDef(name=name):
            return name
        case ast.Assign(targets=[ast.Name(id=name)]) | ast.AnnAssign(target=ast.Name(id=name)):
            return name
    return None


# =============================================================================
# 표준 파일
# =============================================================================


def sort_standard_file(source: str, *, sort_fields: bool = False) -> str:
    """최상위 상수와 클래스를 이름순으로 옮깁니다.

    같은 종류의 정의가 빈 줄만 사이에 두고 이어진 범위 안에서만 옮깁니다. 임포트나 함수 같은 다른 문장, 그리고 빈 줄로
    정의와 떨어진 주석은 범위를 나누고 제자리에 남습니다. 빈 줄의 위치도 그대로입니다. `sort_fields` 이면 클래스 안의
    필드도 이름순으로 옮깁니다.
    """
    lines = source.split("\n")
    result: list[str] = []
    cursor = 0
    for group in _sortable_groups(ast.parse(source), lines, sort_fields=sort_fields):
        for place, definition in zip(group, _sorted_definitions(group), strict=True):
            result += lines[cursor : place.start] + definition.lines
            cursor = place.end
    return "\n".join(result + lines[cursor:])


def _sortable_groups(tree: ast.Module, lines: list[str], *, sort_fields: bool) -> list[list[_Definition]]:
    """함께 정렬할 정의들을 소스의 순서대로 모읍니다."""
    lazy_annotations = _has_lazy_annotations(tree)
    groups: list[list[_Definition]] = []
    open_kind: type[ast.stmt] | None = None  # 마지막 그룹에 이어 넣을 수 있는 문장의 종류입니다.
    previous_end = 0
    starts = [*map(_first_line, tree.body), len(lines)]
    for statement, (start, next_start) in zip(tree.body, pairwise(starts), strict=True):
        end = _trailing_comment_end(lines, statement.end_lineno, next_start)
        blanks = [not line.strip() for line in lines[previous_end:start]]
        # 앞 문장과의 사이에 빈 줄이 없으면 그 사이의 주석은 이 문장의 것입니다.
        attached = previous_end > 0 and not any(blanks)
        name = _standard_name(statement)
        if name is None or start < previous_end or next_start < end:
            open_kind = None  # 다른 문장이거나, 옆 문장과 같은 줄에 있습니다.
        else:
            if type(statement) is not open_kind or not (attached or all(blanks)):
                groups.append([])
            open_kind = type(statement)
            first = previous_end if attached else start
            own = lines[first:end]
            if sort_fields and isinstance(statement, ast.ClassDef):
                own = _with_sorted_fields(statement, own, first)
            reads = _NamesRead(statement, lazy_annotations=lazy_annotations).found
            groups[-1].append(_Definition(name, own, reads, first, end))
        previous_end = end
    return groups


def _standard_name(statement: ast.stmt) -> str | None:
    """표준 파일에서 옮기는 문장(상수와 클래스)이면 그 이름입니다."""
    return statement.name if isinstance(statement, ast.ClassDef) else constant_name(statement)


def _trailing_comment_end(lines: list[str], end: int, limit: int) -> int:
    """문장 뒤에 들여쓴 주석이 있으면 그 끝까지 넓힙니다. 클래스 본문의 마지막에 적은 주석입니다."""
    for position in range(end, limit):
        line = lines[position]
        if line[:1].isspace() and _is_comment(line):
            end = position + 1
        elif line.strip():
            break
    return end


def _with_sorted_fields(node: ast.ClassDef, lines: list[str], start: int) -> list[str]:
    """본문이 `이름: 타입` 한 줄짜리 필드와 빈 줄뿐인 클래스이면 필드를 이름순으로 옮깁니다. 아니면 그대로입니다."""
    fields: dict[int, str] = {}
    for statement in node.body:
        match statement:
            case ast.AnnAssign(target=ast.Name(id=name), lineno=line, end_lineno=last) if (
                line == last and line - 1 - start not in fields
            ):
                fields[line - 1 - start] = name
            case _:
                return lines
    first = min(fields)
    if any(line.strip() and first + offset not in fields for offset, line in enumerate(lines[first:])):
        return lines
    result = list(lines)
    for place, source in zip(
        sorted(fields), sorted(fields, key=lambda position: fields[position].lower()), strict=True
    ):
        result[place] = lines[source]
    return result
