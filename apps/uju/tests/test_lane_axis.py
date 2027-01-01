"""시나리오 축의 길이(`uju.lanes`)와, 그 길이로 만드는 결과 레코드의 dtype 을 확인합니다.

모델은 `SCENARIO_LANES = lane_axis()` 로 길이를 받습니다. 실행은 모델을 import 하기 전에 `set_lane_axis(num_scenarios)`
를 부릅니다. `Uju.compute` 의 결과도 이 길이로 만듭니다(`uju.compute.record_dtype`).
"""

# Record 는 클래스를 만들 때 주석을 값으로 읽습니다. 주석이 문자열이 되면 필드를 찾지 못하므로
# `from __future__ import annotations` 를 쓰지 않습니다.
import textwrap
from types import SimpleNamespace
from typing import Annotated

import numpy as np
import pytest

from uju import axes, lanes
from uju.compute import record_dtype
from uju.definitions import DefinitionKind, parse_return_type
from uju.lanes import LaneWidth, current_lanes, lane_axis, set_lane_axis
from uju.schema import Array, Record, Shape


# =============================================================================
# 축의 길이
# =============================================================================
def test_the_default_width_is_one() -> None:
    """정하지 않으면 1 입니다. 정적 분석은 길이와 무관합니다."""
    assert lane_axis() == 1
    assert isinstance(lane_axis(), LaneWidth)


def test_set_before_import_then_read() -> None:
    set_lane_axis(1000)
    assert current_lanes() == 1000
    width = lane_axis()
    assert width == 1000 and isinstance(width, LaneWidth) and isinstance(width, int)


def test_a_consumed_width_cannot_change() -> None:
    """모델이 읽은 뒤에는 다른 길이로 바꿀 수 없습니다. 이미 만든 배열의 길이가 다르게 됩니다."""
    set_lane_axis(2)
    lane_axis()
    with pytest.raises(RuntimeError, match="already fixed"):
        set_lane_axis(3)
    set_lane_axis(2)  # 같은 길이로는 다시 정할 수 있습니다


def test_before_consumption_the_width_may_change() -> None:
    set_lane_axis(2)
    set_lane_axis(5)
    assert current_lanes() == 5


@pytest.mark.parametrize("bad", [0, -1, True, 2.0, "2"])
def test_a_width_must_be_a_positive_int(bad) -> None:
    with pytest.raises(ValueError):
        set_lane_axis(bad)


def test_arithmetic_on_the_width_is_a_plain_int() -> None:
    """`SCENARIO_LANES + 1` 은 평범한 정수입니다. 축의 길이라는 표시는 원래 상수에만 있습니다."""
    set_lane_axis(4)
    assert not isinstance(lane_axis() + 1, LaneWidth)


# =============================================================================
# 결과 레코드의 dtype
# =============================================================================
def _info(return_type, kind=DefinitionKind.PROPERTY) -> SimpleNamespace:
    """`record_dtype` 이 읽는 `AttributeInfo` 의 두 값입니다."""
    return SimpleNamespace(return_type=return_type, kind=kind)


def test_the_dtype_fills_lane_dims_with_the_current_width() -> None:
    set_lane_axis(4)
    S = lane_axis()

    class Grid(Record):
        VAL: Annotated[Array[float], Shape(S, 3)]
        NAME: str
        FLAT: Annotated[Array[float], Shape(3)]

    attributes = {
        "X": _info(Annotated[Array[float], Shape(S)], DefinitionKind.TIME_METHOD),
        "G": _info(Grid),
        "K": _info(Annotated[Array[float], Shape(4)]),
    }
    dtype = record_dtype(attributes, 12)
    assert dtype["X"].shape == (12, 4)
    assert dtype["G"]["VAL"].shape == (4, 3)
    assert dtype["G"]["NAME"] == Grid._dtype["NAME"]  # Record 의 문자 필드는 그 Record 의 dtype 과 같습니다
    assert dtype["G"]["FLAT"].shape == (3,)
    assert dtype["K"].shape == (4,)


def test_text_definitions_get_object_slots() -> None:
    """문자를 반환하는 정의의 dtype 은 object 입니다. 고정 폭 문자 dtype 은 긴 글자를 자릅니다."""
    set_lane_axis(3)
    attributes = {
        "LABEL": _info(str),
        "STATE": _info(str, DefinitionKind.TIME_METHOD),
        "CODES": _info(Annotated[Array[str], Shape(lane_axis())]),
    }
    dtype = record_dtype(attributes, 4)
    assert dtype["LABEL"] == np.dtype(object)
    assert dtype["STATE"].base == np.dtype(object) and dtype["STATE"].shape == (4,)
    assert dtype["CODES"].base == np.dtype(object) and dtype["CODES"].shape == (3,)


def test_lane_dims_follow_the_process_width_like_return_value() -> None:
    """시나리오 차원의 길이는 dtype 을 만들 때의 길이입니다. `return_value()` 와 같은 규칙입니다."""
    set_lane_axis(2)
    annotation = Annotated[Array[float], Shape(lane_axis())]
    attributes = {"X": _info(annotation)}
    assert record_dtype(attributes, 1)["X"].shape == (2,)
    lanes.reset_lane_axis()
    set_lane_axis(5)
    assert record_dtype(attributes, 1)["X"].shape == (5,)
    assert parse_return_type(annotation).shape == (5,)


def test_the_dtype_rejects_a_zero_time_length() -> None:
    with pytest.raises(ValueError, match="time axis"):
        record_dtype({}, 0)


# =============================================================================
# Uju.compute 의 결과
# =============================================================================

SIZES = textwrap.dedent(
    """
    from uju import lane_axis, run_axis

    SCENARIO_LANES = lane_axis()
    NUM_FUNDS = run_axis("NUM_FUNDS", 8)
    """
)

RECORDS = textwrap.dedent(
    """
    from typing import Annotated

    from uju import Array, Record, Shape

    from . import sizes


    class Grid(Record):
        VAL: Annotated[Array[float], Shape(sizes.SCENARIO_LANES)]
        N: float
    """
)

MODEL = textwrap.dedent(
    """
    from typing import Annotated

    from uju import Array, ModelSpec, Shape, Uju, return_value

    from . import records, sizes


    class Model(Uju):
        uju_spec = ModelSpec(calc_end_max=2)

        @property
        def lanes(self) -> Annotated[Array[float], Shape(sizes.SCENARIO_LANES)]:
            out = return_value()
            out += 1.0
            return out

        def by_time(self, t: int) -> Annotated[Array[float], Shape(sizes.SCENARIO_LANES)]:
            out = return_value()
            out += self.lanes * (t + 1)
            return out

        @property
        def grid(self) -> records.Grid:
            rec = return_value(records.Grid)
            rec.VAL += self.lanes * 2.0
            rec.N = 1.0
            return rec

        @property
        def fund_slots(self) -> Annotated[Array[float], Shape(sizes.NUM_FUNDS + 1)]:
            out = return_value()
            out += 1.0
            return out
    """
)


@pytest.fixture()
def lane_model(load_package):
    """레인 폭 3, 축 `NUM_FUNDS` 2 로 import 한 `Model` 입니다."""
    set_lane_axis(3)
    axes.set_axes({"NUM_FUNDS": 2})
    _module, model_cls = load_package("lanemodel", {"__init__.py": MODEL, "records.py": RECORDS, "sizes.py": SIZES})
    return model_cls


def test_compute_fills_lane_dimensions_at_the_current_width(lane_model) -> None:
    """길이가 3 이면 시나리오 차원이 있는 정의의 결과도 길이가 3 입니다."""
    model = lane_model(valuation_year=2026, valuation_month=1, projection_months=2)
    out = model.compute()

    assert out.dtype["lanes"].shape == (3,)
    np.testing.assert_array_equal(out["lanes"], [1.0, 1.0, 1.0])
    # 시간 × 레인
    assert out.dtype["by_time"].shape == (2, 3)
    np.testing.assert_array_equal(out["by_time"], [[1.0, 1.0, 1.0], [2.0, 2.0, 2.0]])
    # Record 안의 시나리오 차원
    assert out.dtype["grid"]["VAL"].shape == (3,)
    np.testing.assert_array_equal(out["grid"]["VAL"], [2.0, 2.0, 2.0])
    assert float(out["grid"]["N"]) == 1.0
    # 이름 있는 축은 실행이 정한 값에 오프셋을 더한 폭입니다.
    assert out.dtype["fund_slots"].shape == (3,)
    np.testing.assert_array_equal(out["fund_slots"], [1.0, 1.0, 1.0])
