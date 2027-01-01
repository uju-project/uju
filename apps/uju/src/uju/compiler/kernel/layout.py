"""커널이 쓰는 메모리의 배치입니다. 커널의 C 소스와, 버퍼를 만드는 파이썬이 함께 씁니다."""

from __future__ import annotations

import dataclasses
from typing import NamedTuple

from ..hosttrace import HostTrace
from ..layout import ValueShape

#: 계약마다 커널에 넘기는 실행 인자(`uju_args`)입니다. 모두 정수이고 이 순서로 둡니다. 뒤의 넷은 시간 축의
#: 인덱스입니다(:class:`uju.timeaxis.Span`).
ARGS = (
    "policy_id",
    "valuation_year",
    "valuation_month",
    "projection_months",
    "run_id",
    "axis",
    "origin",
    "full_end",
    "loop_end",
    "num_scenarios",
)


@dataclasses.dataclass(frozen=True)
class Slot:
    """정의 하나의 값을 저장하는 곳입니다."""

    #: 값을 계산하는 프로그램(:data:`~uju.compiler.schedule.CONST`, :data:`~uju.compiler.schedule.LANE`)입니다.
    program: str
    #: `property` 는 값 하나, `window` 는 보존 창, `full` 은 시간 축 전체를 저장합니다.
    form: str
    #: 한 시점의 값이 쓰는 바이트 수입니다.
    size: int
    #: 저장소 안의 바이트 위치입니다. `full` 이면 :attr:`Layout.full` 에서의 위치입니다.
    offset: int
    #: 저장하는 시점의 수입니다. `full` 이면 계약마다 다르므로 0 입니다.
    steps: int


@dataclasses.dataclass(frozen=True)
class HostValue:
    """호스트가 계약마다 한 번 넘기는 값입니다. 호스트 프로퍼티이거나, 인자가 모두 상수인 입력 읽기입니다."""

    name: str
    shape: ValueShape
    #: `H` 안의 바이트 위치입니다. 배열과 Record 는 여기에 값의 주소를 둡니다.
    offset: int
    #: 정의 `name` 의 본문에서 몇 번째 입력 읽기인지입니다. `None` 이면 프로퍼티 `name` 의 값입니다.
    read: int | None = None


@dataclasses.dataclass(frozen=True)
class HostSeries:
    """호스트가 시점마다 넘기는 시간 메서드의 값입니다."""

    name: str
    shape: ValueShape
    #: 한 시점의 값이 쓰는 바이트 수입니다.
    size: int


@dataclasses.dataclass(frozen=True)
class HostText:
    """호스트 프로퍼티가 돌려주는 Record 의 문자 필드입니다. 호스트가 문자를 코드로 바꿔 넘깁니다."""

    record: str
    field: str
    #: `H` 안의 바이트 위치입니다.
    offset: int


class Site(NamedTuple):
    """커널이 실패할 수 있는 곳입니다."""

    definition: str
    line: int
    detail: str
    #: 호스트가 계산하지 못한 값을 읽는 곳이면 그 값의 종류(`value`, `series`, `trace`)와 번호입니다. 번호는 배치의 목록
    #: (:attr:`Layout.host`, :attr:`Layout.series`, :attr:`Layout.traces`)에서의 위치입니다.
    source: tuple[str, int] | None = None


@dataclasses.dataclass
class Layout:
    """커널 하나의 배치입니다. 크기는 모두 바이트입니다."""

    #: 벡터 하나로 묶는 시나리오 수입니다.
    lanes: int
    #: 계약 상수와 레인 정의의 저장소입니다. 시간 축 전체를 저장하는 정의는 들지 않습니다.
    const_size: int = 0
    lane_size: int = 0
    #: 지역 배열을 두는 작업 공간입니다.
    scratch_size: int = 0
    #: 계산하지 않은 시점의 값으로 읽는, 0 으로 채운 공간입니다.
    zero_size: int = 8
    #: 호스트가 넘기는 값을 두는 버퍼 `H` 입니다.
    host_size: int = 0
    #: 커널이 계산하는 정의마다의 저장소입니다.
    slots: dict[str, Slot] = dataclasses.field(default_factory=dict)
    #: 시간 축 전체를 저장하는 정의입니다.
    full: list[str] = dataclasses.field(default_factory=list)
    #: 시간 메서드마다, 계산이 끝나는 실행 인자(`full_end`, `loop_end`)입니다. 저장소를 계약마다 비우지 않으므로, 그
    #: 뒤의 시점은 읽는 쪽이 0 으로 봅니다.
    ends: dict[str, str] = dataclasses.field(default_factory=dict)
    #: 커널이 계산하거나 읽는 정의마다의 모양입니다.
    shapes: dict[str, ValueShape] = dataclasses.field(default_factory=dict)
    host: list[HostValue] = dataclasses.field(default_factory=list)
    series: list[HostSeries] = dataclasses.field(default_factory=list)
    texts: list[HostText] = dataclasses.field(default_factory=list)
    #: 레인 정의 안에서 호스트가 계산하는 식입니다.
    traces: list[HostTrace] = dataclasses.field(default_factory=list)
    #: 문자 상수의 코드입니다. 빈 문자열이 0 입니다.
    strings: dict[str, int] = dataclasses.field(default_factory=lambda: {"": 0})
    sites: list[Site] = dataclasses.field(default_factory=list)
    #: 커널이 시나리오마다 다른 표의 값을 읽는지입니다. 그러면 호스트가 표의 값을 모은 배열을 넘깁니다.
    uses_grid: bool = False
    #: 계산할 수 있는 시간 축 길이의 상한입니다. 없으면 `None` 입니다(:attr:`uju.compiler.plan.Plan.unreachable_t`).
    unreachable_t: int | None = None
    #: 계측 빌드에서 시간을 재는 곳의 이름입니다. 계측하지 않는 빌드에서는 비어 있습니다.
    profile: list[str] = dataclasses.field(default_factory=list)
