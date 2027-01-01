"""시간 축 위의 점과, C 엔진과 파이썬 경로가 함께 쓰는 계산 구간입니다.

**점.** uju 의 결과는 평가 시점이 기준입니다. 모델의 시간 축이 계약 발행 시점처럼 다른 때에 시작하면 평가 시점이 그 축의
몇 번째인지, 계산을 어디에서 끝내는지 모델이 선언합니다.

    uju_spec = ModelSpec(
        calc_origin="months_since_issue",   # 평가 시점의 시간 축 인덱스
        calc_end="term_months",             # 계산이 끝나는 시간 축 인덱스
    )

인덱스는 계약마다 다르므로 값이 아니라 프로퍼티의 이름을 적습니다. 이름 하나에 정수 하나를 더하거나 뺄 수 있고
(:data:`GRAMMAR`) 그 이상은 받지 않습니다. 더 복잡한 식이 필요하면 모델에 프로퍼티를 만듭니다. 그래야 틀린 식의 위치를
모델 소스에서 가리킬 수 있습니다.

**구간.** 시간 축의 길이는 `calc_end_max` 이고, 없으면 `[run] projection_months` 입니다. 계산은 `calc_end` 에서 끝나고,
그 뒤의 값은 0 입니다(:func:`end_index`). C 엔진의 루프는 평가 시점부터 `projection_months` 달이 지나면 더 일찍 끝날 수
있습니다(:class:`Span`).

파이썬 경로는 그 이른 끝을 쓰지 않습니다. 엔진도 뒤에서 더 먼 시점을 읽는 정의는 `calc_end` 까지 계산하는데
(`uju.compiler.schedule`), 파이썬 경로는 어느 정의가 그런지 모르기 때문입니다. 0 으로 두면 틀린 값이 되므로 계산합니다.
"""

from __future__ import annotations

import enum
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .valueforms import IDENTIFIER

#: 모델 정의의 이름을 값으로 바꾸는 함수입니다.
Read = Callable[[str], Any]


class Direction(enum.IntEnum):
    """시간 메서드를 계산하는 방향입니다.

    다른 시점을 읽지 않으면 `NONE` 입니다. 계산 순서가 앞인 방향이 작은 값입니다.
    """

    NONE = 0
    FORWARD = 1
    BACKWARD = 2


# =============================================================================
# 축 위의 점
# =============================================================================

GRAMMAR = "<name> | <name> + <integer> | <name> - <integer> | <integer>"

_POINT_RE = re.compile(
    rf"^(?:(?P<name>{IDENTIFIER})"
    r"(?:\s*(?P<sign>[+-])\s*(?P<offset>\d+))?"
    r"|(?P<const>\d+))$"
)


@dataclass(frozen=True)
class AxisPoint:
    """시간 축 위의 점 하나입니다. 이름이 비어 있으면 상수입니다."""

    text: str
    name: str = ""
    offset: int = 0

    @property
    def is_constant(self) -> bool:
        return not self.name

    def index(self, read: Read) -> int:
        """이 점의 시간 축 인덱스입니다. 음수면 0 입니다."""
        value = 0 if self.is_constant else int(read(self.name))
        return max(value + self.offset, 0)

    def __str__(self) -> str:
        return self.text


def parse_axis_point(value: object, *, context: str) -> AxisPoint | None:
    """선언 문자열을 점으로 바꿉니다. 비어 있으면 `None` 입니다.

    ``context`` 는 오류 메시지에 적을 선언의 이름입니다(``"ModelSpec.calc_origin"``).
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{context} must be a string: {value!r}; the grammar is {GRAMMAR}")
    text = " ".join(value.split())
    if not text:
        return None
    match = _POINT_RE.match(text)
    if match is None:
        raise ValueError(f"{context} cannot be read: {value!r}; the grammar is {GRAMMAR}")
    if match["const"] is not None:
        return AxisPoint(text, offset=int(match["const"]))
    offset = int(match["offset"] or 0)
    return AxisPoint(text, match["name"], -offset if match["sign"] == "-" else offset)


def names_read(*points: AxisPoint | None) -> list[str]:
    """점들이 읽는 프로퍼티 이름을 겹치지 않게 반환합니다. 상수 점과 `None` 은 이름이 없습니다."""
    return list(dict.fromkeys(point.name for point in points if point is not None and not point.is_constant))


def validate_axis_point(point: AxisPoint, attributes, *, context: str) -> None:
    """점의 이름이 시나리오와 무관한 프로퍼티인지 확인합니다. 아니면 ``ValueError`` 입니다.

    인덱스는 시간 루프를 시작하기 전에 정해져야 합니다. 시간 메서드의 값은 루프 안에서 나오므로 쓸 수 없습니다.
    ``attributes`` 는 분석기가 센 이름마다의 속성 정보(`ModelAnalyzer.attributes`)입니다.
    """
    # `uju.definitions` 가 이 모듈을 import 하므로 함수 안에서 import 합니다.
    from .definitions import DefinitionKind

    if point.is_constant:
        return
    info = attributes.get(point.name)
    if info is None:
        raise ValueError(f"{context} names a variable the model does not have: {point.name}")
    if info.kind is not DefinitionKind.PROPERTY:
        raise ValueError(
            f"{point.name} in {context} is a time method; this time axis index must be fixed before the time loop "
            "starts, so it has to be a @property. Write a property that returns the same value."
        )
    if info.is_scenario_dependent:
        raise ValueError(
            f"{point.name} in {context} depends on the scenario; "
            f"if the computation range differs by scenario, it is a computation, not a range."
        )


def validate_axis_span(origin: AxisPoint | None, end: AxisPoint | None) -> None:
    """두 상수 점이 빈 구간을 만들면 ``ValueError`` 입니다. 이름이 있는 점은 계약마다 값이 달라 확인하지 않습니다."""
    if origin is None or end is None or not (origin.is_constant and end.is_constant):
        return
    if origin.offset >= end.offset:
        raise ValueError(
            f"ModelSpec.calc_origin({origin}) must be before calc_end({end}); "
            f"an empty range means no time of any policy is computed."
        )


def describe_span(origin: AxisPoint | None, end: AxisPoint | None) -> str:
    """선언한 구간을 `[시작, 끝)` 으로 적습니다."""
    return f"[{origin or 0}, {end or 'projection_months'})"


# =============================================================================
# 계산 구간
# =============================================================================


def axis_length(calc_end_max: int | None, projection_months: int | None) -> int | None:
    """시간 축의 길이입니다. 둘 다 없으면 `None` 입니다."""
    return projection_months if calc_end_max is None else calc_end_max


def end_index(end: AxisPoint | None, read: Read, length: int) -> int:
    """길이가 ``length`` 인 시간 축에서 계산이 끝나는 인덱스입니다. 이 인덱스부터는 값이 0 입니다."""
    return length if end is None else min(end.index(read), length)


@dataclass(frozen=True)
class Span:
    """계약 하나의 계산 구간입니다. 모두 시간 축 인덱스입니다."""

    #: 시간 축의 길이입니다.
    length: int
    #: 평가 시점입니다.
    origin: int
    #: `calc_end` 입니다. 축의 길이로 자르지 않으며, 선언이 없으면 -1 입니다.
    calc_end: int
    #: `calc_end` 를 축의 길이로 자른 값입니다. 뒤에서 먼 시점을 읽는 정의는 여기까지 계산합니다.
    full_end: int
    #: 그 밖의 정의가 끝나는 인덱스입니다.
    loop_end: int

    @classmethod
    def measure(cls, spec: Any, read: Read, projection_months: int) -> Span:
        """모델 계약 ``spec`` 의 구간을 계약 하나의 값으로 셉니다."""
        length = axis_length(spec.calc_end_max, projection_months)
        origin = 0 if spec.origin_point is None else spec.origin_point.index(read)
        calc_end = -1 if spec.end_point is None else spec.end_point.index(read)
        full_end = length if calc_end < 0 else min(calc_end, length)
        # `calc_end_max` 가 없으면 축의 길이가 이미 `projection_months` 입니다. `calc_origin` 이 있으면 축이 구간보다
        # 먼저 끝나고, 축 밖의 저장 시점은 실행기가 `axis_cut` 으로 셉니다(`uju.run.runner`).
        loop_end = full_end if spec.calc_end_max is None else min(full_end, origin + projection_months)
        return cls(length, origin, calc_end, full_end, loop_end)
