"""Record 는 선언한 필드만 읽고 쓸 수 있습니다. 없는 이름은 `AttributeError` 입니다."""

import pytest

from uju.schema import Record


class SampleRecord(Record):
    x: float
    y: int


def test_a_declared_field_reads_back() -> None:
    rec = SampleRecord()
    rec.x = 1.5
    rec["y"] = 3
    assert (rec.x, rec["x"], rec.y) == (1.5, 1.5, 3)


def test_an_unknown_name_stops() -> None:
    rec = SampleRecord()
    with pytest.raises(AttributeError, match="no attribute 'NO_SUCH_FIELD'"):
        _ = rec.NO_SUCH_FIELD
    with pytest.raises(AttributeError, match="no attribute 'NO_SUCH_FIELD'"):
        rec.NO_SUCH_FIELD = 1.0
    with pytest.raises(AttributeError, match="no attribute 'NO_SUCH_FIELD'"):
        rec["NO_SUCH_FIELD"] = 1.0


def test_type_checkers_see_one_definition_per_field() -> None:
    """`__getattr__` 이 있으면 편집기가 필드의 정의를 둘(선언한 필드와 `__getattr__`)로 보여 줍니다."""
    assert "__getattr__" not in vars(Record)
