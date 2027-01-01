"""모델 소스의 정렬입니다(`uju.analysis.sourcesort`). 줄을 옮기기만 하고, 정렬한 소스를 다시 정렬하면 그대로입니다."""

from __future__ import annotations

import ast
from collections import Counter

import pytest

from uju.analysis.sourcesort import sort_class, sort_standard_file
from uju.cli.projectfiles import template


# =============================================================================
# 믹스인 클래스
# =============================================================================
def _code_lines(source: str) -> Counter[str]:
    return Counter(line for line in source.split("\n") if line.strip())


MULTILINE_HEADER = """\
class Mixin(
    Base,
):
    @property
    def zeta(self) -> float:
        return 1.0

    @dataclass
    class Nested:
        value: int

    async def alpha(self) -> float:
        return 2.0
"""

MULTILINE_HEADER_SORTED = """\
class Mixin(
    Base,
):

    async def alpha(self) -> float:
        return 2.0

    @dataclass
    class Nested:
        value: int

    @property
    def zeta(self) -> float:
        return 1.0
"""


def test_multiline_header_and_decorated_members_keep_their_lines() -> None:
    result = sort_class(MULTILINE_HEADER, "Mixin")

    assert result == MULTILINE_HEADER_SORTED
    assert _code_lines(result) == _code_lines(MULTILINE_HEADER)
    assert sort_class(result, "Mixin") == result


FOLLOWED = """\
class First:

    def b(self) -> float:
        return 2.0

    def a(self) -> float:
        return 1.0


class Second:

    def c(self) -> float:
        return 3.0
"""


def test_code_after_the_class_keeps_its_blank_lines() -> None:
    result = sort_class(FOLLOWED, "First")

    assert "        return 1.0\n\n    def b" in result
    assert "        return 2.0\n\n\nclass Second:" in result
    assert sort_class(result, "First") == result


@pytest.mark.parametrize(
    "statement",
    ["for _name in ():\n        pass", "x = y = 1", "x = 1; y = 2"],
    ids=["loop", "two targets", "one line"],
)
def test_a_class_with_a_statement_that_cannot_move_is_left_alone(statement: str) -> None:
    source = f"class Mixin:\n    zeta = 1\n    {statement}\n    alpha = 2\n"
    assert sort_class(source, "Mixin") == source


def test_a_body_on_the_header_line_is_left_alone() -> None:
    assert sort_class("class Mixin: x = 1\n", "Mixin") == "class Mixin: x = 1\n"


def test_comments_above_a_member_move_with_it_and_private_members_come_first() -> None:
    source = """\
class Mixin:
    \"\"\"설명입니다.\"\"\"
    # b 의 주석입니다.

    b = 2
    _second = 0
    _first = 0
    # a 의 주석입니다.
    a = 1
"""
    assert (
        sort_class(source, "Mixin")
        == """\
class Mixin:
    \"\"\"설명입니다.\"\"\"

    _second = 0

    _first = 0

    # a 의 주석입니다.
    a = 1

    # b 의 주석입니다.
    b = 2
"""
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("    b = 1\n    a = b + 1\n", ["b", "a"]),
        ("    b = 1\n    def a(self, x=b): ...\n", ["b", "a"]),
        ("    class B: ...\n    def a(self) -> B: ...\n", ["B", "a"]),
        # 함수의 본문은 나중에 실행합니다.
        ("    b = 1\n    def a(self): return self.b\n", ["a", "b"]),
        # 접근자는 프로퍼티 뒤에 남습니다.
        (
            "    @property\n    def b(self): ...\n    @b.setter\n    def b(self, value): ...\n    a = 1\n",
            ["a", "b", "b"],
        ),
        # 서로를 읽으면 순서를 바꾸지 않습니다.
        ("    b = a\n    a = b\n", ["b", "a"]),
    ],
)
def test_a_member_stays_after_the_members_it_reads(source: str, expected: list[str]) -> None:
    result = sort_class("class Mixin:\n" + source, "Mixin")
    names = [getattr(node, "name", None) or node.targets[0].id for node in ast.parse(result).body[0].body]
    assert names == expected


def test_annotations_that_are_not_evaluated_do_not_hold_a_member_back() -> None:
    body = "class Mixin:\n    class B: ...\n    def a(self, x: B) -> B: ...\n"
    lazy = "from __future__ import annotations\n\n\n"
    assert sort_class(body, "Mixin").index("class B") < sort_class(body, "Mixin").index("def a")
    assert sort_class(lazy + body, "Mixin").index("def a") < sort_class(lazy + body, "Mixin").index("class B")


# =============================================================================
# 표준 파일
# =============================================================================
def _sortable(statement: ast.stmt) -> bool:
    """정렬하는 최상위 문장(클래스와 대문자 상수)인지입니다."""
    if isinstance(statement, ast.ClassDef):
        return True
    return (
        isinstance(statement, ast.Assign)
        and len(statement.targets) == 1
        and isinstance(statement.targets[0], ast.Name)
        and statement.targets[0].id[:1].isupper()
    )


def _assert_only_moved(before: str, after: str) -> None:
    """줄이 하나도 사라지지 않았고, 정렬하지 않는 문장의 순서가 그대로인지 봅니다."""
    tree_before, tree_after = ast.parse(before), ast.parse(after)
    assert Counter(after.split("\n")) == Counter(before.split("\n"))
    others = [[ast.dump(node) for node in tree.body if not _sortable(node)] for tree in (tree_before, tree_after)]
    assert others[0] == others[1]
    moved = [sorted(ast.dump(node) for node in tree.body if _sortable(node)) for tree in (tree_before, tree_after)]
    assert moved[0] == moved[1]


@pytest.mark.parametrize("name", ["records.py", "enums.py", "sizes.py"])
def test_init_stubs_come_back_unchanged(name: str) -> None:
    stub = template(f"model/{name}").template

    assert sort_standard_file(stub, sort_fields=name == "records.py") == stub


UNSORTED_SIZES = '''\
"""크기."""

from uju import run_axis

# --- 차원 ---
ZETA = 3  # 꼬리 주석
# ALPHA 의 뜻입니다. 바로 아래 정의와 함께 옮깁니다
ALPHA = run_axis("ALPHA", 2)
MID = ALPHA + 1
_CAP = 7

# --- 파생 ---
TABLE = {
    "a": ZETA,
}
BETA = ZETA * 2
AAA = 1
'''

SORTED_SIZES = '''\
"""크기."""

from uju import run_axis

# --- 차원 ---
# ALPHA 의 뜻입니다. 바로 아래 정의와 함께 옮깁니다
ALPHA = run_axis("ALPHA", 2)
MID = ALPHA + 1
ZETA = 3  # 꼬리 주석
_CAP = 7

# --- 파생 ---
AAA = 1
BETA = ZETA * 2
TABLE = {
    "a": ZETA,
}
'''


def test_constants_sort_within_their_section_and_keep_comments() -> None:
    """빈 줄 뒤의 주석과 옮기지 않는 문장(`_CAP`)이 정렬 범위를 나눕니다. `MID` 는 자기가 읽는 `ALPHA` 뒤에 둡니다."""
    assert sort_standard_file(UNSORTED_SIZES) == SORTED_SIZES
    assert sort_standard_file(SORTED_SIZES) == SORTED_SIZES


def test_a_constant_stays_after_the_constant_it_reads() -> None:
    source = "B_SIZE = 1\nA_SIZE = B_SIZE + 1\n"

    assert sort_standard_file(source) == source


def test_statements_on_one_line_split_the_sorted_range() -> None:
    source = "C = 1\nB = 1; X = 2\nA = 1\n"

    assert sort_standard_file(source) == source


UNSORTED_RECORDS = '''\
"""Record."""
from uju import Record


class Zeta(Record):
    b: float
    a: int


class Alpha(Record):
    """docstring 이 있으면 필드는 옮기지 않습니다."""
    y: float
    x: float
'''

SORTED_RECORDS = '''\
"""Record."""
from uju import Record


class Alpha(Record):
    """docstring 이 있으면 필드는 옮기지 않습니다."""
    y: float
    x: float


class Zeta(Record):
    a: int
    b: float
'''


def test_classes_and_record_fields_sort_with_blank_lines_in_place() -> None:
    assert sort_standard_file(UNSORTED_RECORDS, sort_fields=True) == SORTED_RECORDS
    assert sort_standard_file(SORTED_RECORDS, sort_fields=True) == SORTED_RECORDS


@pytest.mark.parametrize("source", [UNSORTED_SIZES, SORTED_SIZES, UNSORTED_RECORDS, SORTED_RECORDS])
def test_sorting_loses_no_line(source: str) -> None:
    after = sort_standard_file(source)

    _assert_only_moved(source, after)
    assert sort_standard_file(after) == after
