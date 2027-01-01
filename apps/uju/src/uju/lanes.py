"""시나리오 축의 폭입니다. 모델이 시나리오마다 하나씩 계산하는 배열의 길이이고, 실행이 정합니다.

모델은 `sizes.py` 에서 폭을 받기만 합니다.

    SCENARIO_LANES = lane_axis()

실행은 모델을 임포트하기 전에 `set_lane_axis(num_scenarios)` 를 부릅니다. 그러면 `Shape(sizes.SCENARIO_LANES)` 와 Record
의 dtype 이 임포트할 때 이번 실행의 폭으로 정해집니다. 폭은 `[run] num_scenarios` 이고 표에 있는 시나리오 수가 아닙니다.
C 엔진은 폭을 컴파일에 넣으므로 값마다 따로 빌드합니다. 폭을 정하지 않은 프로세스에서는 1 입니다.

모델이 `lane_axis()` 로 읽은 폭은 바꿀 수 없습니다. 이미 만든 배열 모양이 앞의 값을 쓰기 때문입니다.
"""

from __future__ import annotations

from .valueforms import is_positive_int

#: 폭을 정하지 않았을 때의 값입니다.
DEFAULT_LANES = 1


class LaneWidth(int):
    """시나리오 축의 폭입니다. 배열 모양에서 시나리오 축을 알아보려고 보통 정수와 구별합니다.

    `return_value()` 와 해석기와 `Uju.compute` 는 모양에 든 이 값을 이 프로세스의 폭(:func:`current_lanes`)으로
    바꿉니다. 더하거나 곱한 결과는 보통 정수입니다. `repr` 도 정수의 것입니다. 빌드 키와 생성한 코드가 그 표기를 수로
    읽습니다.
    """

    __slots__ = ()


_width: int | None = None
#: 모델이 폭을 읽었는지입니다.
_read = False


def set_lane_axis(lanes: int) -> None:
    """이 프로세스가 쓸 폭을 정합니다. 모델을 임포트하기 전에 부릅니다.

    모델이 이미 읽은 폭을 다른 값으로 바꾸면 `RuntimeError` 입니다.
    """
    global _width
    if not is_positive_int(lanes):
        raise ValueError(f"The lane width must be an integer of 1 or more: {lanes!r}")
    if _read and _width is not None and lanes != _width:
        raise RuntimeError(
            f"The lane width is already fixed at {_width}. To change it to {lanes}, set it before the model is "
            f"imported."
        )
    _width = int(lanes)


def lane_axis() -> LaneWidth:
    """Declares the scenario axis in the model source: ``SCENARIO_LANES = lane_axis()``. Without a run it is 1."""
    global _read
    _read = True
    return LaneWidth(current_lanes())


def current_lanes() -> int:
    """이 프로세스의 폭입니다."""
    return DEFAULT_LANES if _width is None else _width


def reset_lane_axis() -> None:
    """정한 폭을 지웁니다."""
    global _width, _read
    _width = None
    _read = False
