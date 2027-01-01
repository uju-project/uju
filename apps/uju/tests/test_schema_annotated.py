"""반환 주석 `Annotated[Array[...], Shape(...)]` 와 `return_value()` 를 확인합니다."""

from typing import Annotated

import numpy as np
import pytest

from uju.core import Uju
from uju.definitions import return_value
from uju.schema import (
    Array,
    Record,
    Shape,
    parse_annotated_type,
)

M, N = 3, 4


class SampleRecord(Record):
    x: float
    y: int


class DefaultRecord(Record):
    x: float
    y: int
    name: str


class SampleModel(Uju):
    @property
    def scalar_prop(self) -> float:
        return 1.5

    @property
    def record_prop(self) -> SampleRecord:
        rec = return_value(SampleRecord)
        rec.x = 2.5
        rec.y = 10
        return rec

    @property
    def fresh_record(self) -> DefaultRecord:
        return return_value(DefaultRecord)

    @property
    def record_without_class(self) -> SampleRecord:
        return return_value()

    @property
    def record_of_other_class(self) -> SampleRecord:
        return return_value(DefaultRecord)

    @property
    def array_with_class(self) -> Annotated[Array[float], Shape(M)]:
        return return_value(SampleRecord)

    @property
    def array_annotated(self) -> Annotated[Array[float], Shape(M, N)]:
        arr = return_value()
        arr[0, 0] = 1.0
        return arr

    @property
    def return_none_broadcasts(self) -> Annotated[Array[int], Shape(5)]:
        return None  # type: ignore

    @property
    def return_scalar_broadcasts(self) -> Annotated[Array[float], Shape(2, 3)]:
        return 99.0

    def time_method_zeros(self, t: int) -> Annotated[Array[float], Shape(M)]:
        arr = return_value()
        arr[0] = float(t)
        return arr

    def time_method_none(self, t: int) -> Annotated[Array[float], Shape(2)]:
        return None  # type: ignore


class TestShape:
    def test_shape_creation(self):
        s = Shape(3, 4, 5)
        assert s.dims == (3, 4, 5)

    def test_shape_repr(self):
        s = Shape(10, 20)
        assert repr(s) == "Shape(10, 20)"


class TestDefaultDtypes:
    """파이썬 기본 타입의 자료형입니다. 생성한 커널의 `data` dtype 이 이 값을 씁니다."""

    def test_record_fields_take_the_default_dtypes(self):
        assert DefaultRecord._dtype["x"] == np.dtype(np.float64)
        assert DefaultRecord._dtype["y"] == np.dtype(np.int64)
        assert DefaultRecord._dtype["name"] == np.dtype("U64")

    def test_an_array_without_a_dtype_is_float64(self):
        assert parse_annotated_type(Annotated[Array, Shape(2)]) == ((2,), np.dtype(np.float64))


class _TextRecord(Record):
    name: str
    codes: Annotated[Array[str], Shape(2)]


class TestTextWidth:
    """문자 필드는 고정폭(64자)입니다. numpy 는 넘치는 글자를 버리지만 uju 는 중단합니다."""

    def test_fits_exactly(self):
        rec = _TextRecord()
        rec.name = "x" * 64
        rec.codes = ["a" * 64, "b"]
        assert rec.name == "x" * 64
        assert list(rec.codes) == ["a" * 64, "b"]

    def test_overflow_raises_instead_of_truncating(self):
        rec = _TextRecord()
        with pytest.raises(ValueError, match="longer than the field width of 64 characters"):
            rec.name = "x" * 65
        with pytest.raises(ValueError, match="codes"):
            rec.codes = ["ok", "y" * 65]
        # 실패한 대입은 값을 남기지 않습니다.
        assert rec.name == ""
        assert list(rec.codes) == ["", ""]


class TestParseAnnotatedType:
    def test_parse_annotated_array_with_shape(self):
        shape, dtype = parse_annotated_type(Annotated[Array[float], Shape(3, 4)])
        assert shape == (3, 4)
        assert dtype == np.dtype(np.float64)

    def test_parse_annotated_array_int(self):
        shape, dtype = parse_annotated_type(Annotated[Array[int], Shape(5)])
        assert shape == (5,)
        assert dtype == np.dtype(np.int64)


class TestReturnValue:
    def test_outside_a_definition_raises(self):
        with pytest.raises(RuntimeError, match="only inside a Uju definition \\(a property or a time method\\)"):
            return_value()
        with pytest.raises(RuntimeError, match="only inside"):
            return_value(SampleRecord)

    def test_a_record_is_the_zero_value_of_the_annotated_class(self):
        """Record 를 반환하면 반환 주석의 클래스로 만든 0 인 값입니다. 생성자가 만드는 값과 같습니다."""
        m = SampleModel(valuation_year=2025, valuation_month=1)
        rec = m.fresh_record
        assert type(rec) is DefaultRecord
        assert repr(rec) == repr(DefaultRecord())

    def test_a_record_definition_needs_its_class(self):
        m = SampleModel(valuation_year=2025, valuation_month=1)
        with pytest.raises(TypeError, match=r"return_value\(SampleRecord\)"):
            _ = m.record_without_class

    def test_the_class_must_be_the_annotated_record(self):
        m = SampleModel(valuation_year=2025, valuation_month=1)
        with pytest.raises(TypeError, match="the Record of the return annotation is SampleRecord"):
            _ = m.record_of_other_class

    def test_an_array_definition_takes_no_class(self):
        m = SampleModel(valuation_year=2025, valuation_month=1)
        with pytest.raises(TypeError, match="this definition does not return a Record"):
            _ = m.array_with_class


class TestRecord:
    def test_scalar_defaults_use_numpy_zero_values(self):
        rec = DefaultRecord()

        assert rec.x == 0.0
        assert rec.y == 0
        assert rec.name == ""


class TestModelWithAnnotated:
    def test_record_prop(self):
        m = SampleModel(valuation_year=2025, valuation_month=1)
        rec = m.record_prop
        assert rec.x == 2.5
        assert rec.y == 10

    def test_array_annotated_zeros(self):
        m = SampleModel(valuation_year=2025, valuation_month=1)
        arr = m.array_annotated
        assert arr.shape == (M, N)
        assert arr.dtype == np.float64
        assert arr[0, 0] == 1.0
        assert arr[1, 1] == 0.0

    def test_return_none_broadcasts_to_zeros(self):
        m = SampleModel(valuation_year=2025, valuation_month=1)
        arr = m.return_none_broadcasts
        assert arr.shape == (5,)
        assert arr.dtype == np.int64
        assert np.all(arr == 0)

    def test_return_scalar_broadcasts_to_full(self):
        m = SampleModel(valuation_year=2025, valuation_month=1)
        arr = m.return_scalar_broadcasts
        assert arr.shape == (2, 3)
        assert arr.dtype == np.float64
        assert np.all(arr == 99.0)

    def test_time_method_zeros(self):
        m = SampleModel(valuation_year=2025, valuation_month=1, projection_months=3)
        arr_t0 = m.time_method_zeros(0)
        assert arr_t0.shape == (M,)
        assert arr_t0[0] == 0.0

        arr_t2 = m.time_method_zeros(2)
        assert arr_t2[0] == 2.0

    def test_time_method_none_broadcasts(self):
        m = SampleModel(valuation_year=2025, valuation_month=1, projection_months=2)
        arr = m.time_method_none(0)
        assert arr.shape == (2,)
        assert np.all(arr == 0.0)
