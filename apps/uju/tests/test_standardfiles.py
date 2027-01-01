"""표준 파일의 정의와, 모델이 그 정의를 쓰는 방식입니다(`uju.analysis.standardfiles`)."""

from __future__ import annotations

import ast
from typing import Annotated

import pytest

from uju import Array, Record, Shape, Uju, return_value
from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.standardfiles import Definitions, name_collisions, names_read, record_uses, repeated
from uju.cli.projectfiles import template

DEFINITIONS = '''\
"""크기입니다. 예시는 정의가 아닙니다.

    NUM_BASES = 11
"""
from uju import Record as R

if True:
    INDENTED = 1

TABLE = {
    "INNER": 1,
}
_CAP = 2
NUM_BASES = 11
NUM_BASES = 12


class Fields(R):
    """필드 설명: 문장 안의 콜론은 필드가 아닙니다."""

    b: float
    a: Annotated[
        Array[float], Shape(NUM_BASES)
    ]
    b: int


class Plain:
    x: int
'''


def test_definitions_are_top_level_statements_not_lines() -> None:
    definitions = Definitions.of(DEFINITIONS)

    assert definitions.constants == ["TABLE", "NUM_BASES", "NUM_BASES"]
    assert definitions.class_names() == ["Fields", "Plain"]
    assert definitions.repeated_members() == [("Fields", "b")]
    assert Definitions.of(template("model/sizes.py").template).constants == []


def test_a_file_that_does_not_parse_names_itself() -> None:
    with pytest.raises(SyntaxError) as raised:
        Definitions.of("X = (\n", "sizes.py")
    assert raised.value.filename == "sizes.py"


def test_repeated_lists_every_later_occurrence() -> None:
    assert repeated(["a", "b", "a", "a"]) == ["a", "a"]


def test_names_defined_twice_across_files() -> None:
    enums = Definitions.of("class Color: ...\nclass Color: ...\n")
    records = Definitions.of("SHADE = 1\nclass Color: ...\nclass SHADE: ...\n")
    assert name_collisions({"enums.py": enums, "records.py": records}) == [
        ("duplicate_class", "Color", ("enums.py", "enums.py")),
        ("duplicate_class", "Color", ("enums.py", "records.py")),
        ("constant_class_conflict", "SHADE", ("records.py", "records.py")),
    ]


def test_names_read_skip_definitions_strings_and_model_attributes() -> None:
    source = """\
from .sizes import RENAMED as LOCAL
WRITTEN = USED + sizes.QUALIFIED
LABEL = "TEXT"
def f(self) -> records.Risk:
    return self.ATTRIBUTE
"""
    assert names_read([ast.parse(source)]) == {"RENAMED", "USED", "sizes", "QUALIFIED", "records", "Risk", "self"}


# =============================================================================
# Record 를 쓰는 방식
# =============================================================================
class _Risk(Record):
    code: float
    flag: float
    index: float
    rate: float
    shape: Annotated[Array[float], Shape(3)]
    count: int
    unread: float
    unused: float


class _RecordModel(Uju):
    @property
    def risk(self) -> _Risk:
        rec = return_value(_Risk)
        rec.code = 1.0
        rec.shape[0] = 1.0
        return rec

    @property
    def out(self) -> float:
        risk = self.risk
        if risk.code == 2 and self.risk.flag > 0 and risk.count == 1:
            return self.risk.rate / 2
        return risk.shape[self.risk.index] + (1.0 if self.risk.rate == 1 else 0.0)

    def later(self, t: int) -> _Risk:
        rec = return_value(_Risk)
        rec.misspelled = 1.0
        rec.unread = 1.0
        return rec

    def total(self, t: int) -> float:
        return self.later(t).absent


@pytest.fixture(scope="module")
def uses():
    attributes = ModelAnalyzer(_RecordModel).attributes
    trees = [info.tree() for info in attributes.values()]
    return record_uses(trees, attributes)


def test_record_fields_are_counted_through_attributes_and_local_names(uses) -> None:
    assert set(uses.names) == {_Risk}
    assert uses.unused_fields(_Risk) == ["unused"]
    assert uses.missing_fields(_Risk) == ["absent", "misspelled"]


def test_only_float_fields_read_as_integers_are_suggested(uses) -> None:
    """`flag` 는 크기를 비교하고, `rate` 는 나누기도 하고, `count` 는 이미 정수입니다."""
    assert uses.integer_fields(_Risk) == ["code", "index"]
