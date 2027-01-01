"""준비 프로그램이 쓰는 메모리의 배치입니다. C 소스와, 버퍼를 만드는 파이썬이 함께 씁니다."""

from __future__ import annotations

import dataclasses

from ..layout import ValueShape

#: 정의가 `self.<이름>` 으로 읽을 수 있는 실행 인자입니다. 이 순서로 C 에 넘깁니다. `policy_file_stem` 은 문자입니다.
RUN_SCALARS = ("policy_id", "valuation_year", "valuation_month", "projection_months", "run_id", "policy_file_stem")


@dataclasses.dataclass(frozen=True)
class PrepEntry:
    """C 가 계산하는 정의 하나입니다."""

    name: str
    is_time_method: bool
    #: 값의 바이트 위치입니다. 프로퍼티는 프로퍼티의 버퍼에서, 시간 메서드는 한 시점의 값을 모은 구간에서의 위치입니다.
    offset: int
    shape: ValueShape
    #: 길이에 제한이 없는 문자 배열(`text_array`)을 돌려주는지입니다. 그러면 파이썬 값은 객체 배열입니다.
    unbounded: bool = False

    @property
    def size(self) -> int:
        """값이 쓰는 바이트 수입니다."""
        return self.shape.leaves * 8


@dataclasses.dataclass(frozen=True)
class InputSite:
    """호스트가 읽어 C 에 넘기는 입력 읽기 하나입니다."""

    definition: str
    #: 정의의 본문에서 몇 번째 입력 읽기인지입니다.
    position: int
    #: 값의 스칼라 종류입니다.
    kind: str
    #: 필드의 이름을 C 가 만드는지입니다. `policy_field(f"X({i})")` 가 그렇습니다. 그러면 호스트가 이름마다 읽습니다.
    named: bool = False


@dataclasses.dataclass
class PrepLayout:
    """준비 프로그램 하나의 배치입니다."""

    #: 프로퍼티가 앞에 있고 시간 메서드가 뒤에 있습니다. 목록에서의 위치가 정의의 번호입니다.
    entries: list[PrepEntry] = dataclasses.field(default_factory=list)
    #: 프로퍼티의 값을 저장하는 버퍼의 바이트 수입니다.
    values_size: int = 0
    #: 시간 메서드의 값을 저장하는 버퍼에서 한 시점이 쓰는 바이트 수입니다.
    step_size: int = 0
    #: 모든 정의의 지역 배열을 한꺼번에 둘 수 있는 워드 수입니다.
    stack_words: int = 0
    inputs: list[InputSite] = dataclasses.field(default_factory=list)
    #: 소스에 있는 문자 상수입니다. 목록에서의 위치가 코드입니다. 앞부분은 커널의 문자 상수와 같습니다.
    strings: list[str] = dataclasses.field(default_factory=list)
    #: 해석기가 계산하는 정의와 그 이유입니다.
    interpreted: dict[str, str] = dataclasses.field(default_factory=dict)
    #: 표를 읽는지입니다. 그러면 호스트가 표 풀을 넘깁니다.
    uses_tables: bool = False

    @property
    def time_methods(self) -> int:
        """시간 메서드의 수입니다."""
        return sum(entry.is_time_method for entry in self.entries)

    @property
    def properties(self) -> int:
        """프로퍼티의 수입니다."""
        return len(self.entries) - self.time_methods
