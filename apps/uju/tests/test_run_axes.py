"""실행이 폭을 정하는 배열 차원(`uju.axes`)입니다."""

# Record 는 클래스를 만들 때 필드의 주석을 값으로 읽으므로 `from __future__ import annotations` 를 쓰지 않습니다.
import copy
import pickle
from types import SimpleNamespace
from typing import Annotated

import pytest

from uju.axes import AxisWidth, current_axes, resolve_axes, run_axis, set_axes
from uju.compute import record_dtype
from uju.definitions import DefinitionKind
from uju.schema import Array, Record, Shape


def test_a_width_is_an_int_with_a_name() -> None:
    width = run_axis("NUM_FUNDS", 8)
    assert width == 8 and hash(width) == hash(8) and repr(width) == "8"
    assert (width.name, width.default) == ("NUM_FUNDS", 8)
    assert type(width + 1) is int


def test_pickling_and_copying_keep_the_name() -> None:
    width = run_axis("NUM_FUNDS", 8)
    for again in (pickle.loads(pickle.dumps(width)), copy.deepcopy(width)):
        assert isinstance(again, AxisWidth)
        assert (again, again.name, again.default) == (8, "NUM_FUNDS", 8)


# =============================================================================
# 축의 길이를 선언하고, 정하고, 읽기
# =============================================================================
def test_the_default_is_the_declared_value() -> None:
    """정하지 않으면 모델이 선언한 기본값입니다. 정적 분석의 결과는 길이와 무관합니다."""
    width = run_axis("NUM_FUNDS", 8)
    assert width == 8 and width.default == 8
    assert current_axes() == {"NUM_FUNDS": 8}


def test_set_before_import_then_read() -> None:
    set_axes({"NUM_FUNDS": 3})
    width = run_axis("NUM_FUNDS", 8)
    assert width == 3 and isinstance(width, AxisWidth)
    assert current_axes() == {"NUM_FUNDS": 3} and width.default == 8


def test_a_consumed_axis_cannot_change() -> None:
    """모델이 길이를 읽은 뒤에 다른 값으로 정하면 중단합니다. 배열을 이미 앞의 길이로 만들었습니다."""
    set_axes({"NUM_FUNDS": 3})
    run_axis("NUM_FUNDS", 8)
    with pytest.raises(RuntimeError, match="already fixed"):
        set_axes({"NUM_FUNDS": 2})
    set_axes({"NUM_FUNDS": 3})  # 같은 값으로는 다시 정할 수 있습니다. 실행기와 `load_model` 이 각각 부릅니다


def test_a_default_that_was_read_is_frozen_too() -> None:
    run_axis("NUM_FUNDS", 8)
    with pytest.raises(RuntimeError, match="8"):
        set_axes({"NUM_FUNDS": 3})


def test_before_consumption_the_value_may_change() -> None:
    set_axes({"A": 2})
    set_axes({"A": 5})
    assert current_axes()["A"] == 5


@pytest.mark.parametrize("bad", [0, -1, True, 2.0, "2"])
def test_a_width_must_be_a_positive_int(bad) -> None:
    with pytest.raises(ValueError, match="1 or more"):
        set_axes({"A": bad})
    with pytest.raises(ValueError, match="1 or more"):
        run_axis("A", bad)


def test_an_axis_name_must_be_an_identifier() -> None:
    """이름이 커널 파라미터가 됩니다."""
    with pytest.raises(ValueError, match="identifier"):
        run_axis("FUND-COUNT", 1)
    with pytest.raises(ValueError, match="identifier"):
        set_axes({"1x": 1})


def test_two_different_defaults_for_one_name_stop() -> None:
    run_axis("A", 3)
    with pytest.raises(ValueError, match="twice"):
        run_axis("A", 4)
    assert run_axis("A", 3) == 3  # 같은 선언은 됩니다


# =============================================================================
# 실행 입력의 축을 모델의 선언과 비교하기
# =============================================================================
def test_resolve_axes_fills_defaults_and_rejects_unknown_names() -> None:
    defaults = {"NUM_FUNDS": 8, "OTHER": 3}
    assert resolve_axes({"NUM_FUNDS": 3}, defaults) == {"NUM_FUNDS": 3, "OTHER": 3}
    assert resolve_axes(None, defaults) == defaults
    with pytest.raises(ValueError, match="does not declare"):
        resolve_axes({"NOPE": 1}, defaults)
    with pytest.raises(ValueError, match="1 or more"):
        resolve_axes({"NUM_FUNDS": 0}, defaults)


# =============================================================================
# 결과 레코드의 dtype
# =============================================================================
def test_the_dtype_uses_the_axis_value_plus_its_offset() -> None:
    set_axes({"NUM_FUNDS": 2})
    NUM_FUNDS = run_axis("NUM_FUNDS", 8)

    class Rec(Record):
        VAL: Annotated[Array[float], Shape(NUM_FUNDS + 1)]
        FLAT: Annotated[Array[float], Shape(3)]

    attributes = {
        "X": SimpleNamespace(
            return_type=Annotated[Array[float], Shape(NUM_FUNDS + 1)], kind=DefinitionKind.TIME_METHOD
        ),
        "R": SimpleNamespace(return_type=Rec, kind=DefinitionKind.PROPERTY),
    }
    dtype = record_dtype(attributes, 5)
    assert dtype["X"].shape == (5, 3)
    assert dtype["R"]["VAL"].shape == (3,)
    assert dtype["R"]["FLAT"].shape == (3,)
