"""워커 하나가 쓰는 메모리를 셉니다.

집계 그룹이 너무 많은 실행을 막고, `uju run --jobs` 가 워커 수를 정하는 근거입니다.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Self

from uju import machine
from uju.build.layout import BuildFacts
from uju.build.vars import record_names

from ..groups import GroupTable

#: 집계 배열의 원소 하나(float64)의 크기입니다.
_CELL_BYTES = 8


@dataclass(frozen=True)
class GroupMemory:
    """워커 하나의 집계 배열입니다. 그룹마다 `by_scenario` 와 `by_month` 배열이 하나씩 있습니다."""

    groups: GroupTable
    num_scenarios: int
    projection_months: int
    #: 기록 변수 `(이름, 시점)`. `by_scenario` 는 이 항목마다, `by_month` 는 이름마다 원소가 하나입니다.
    outputs: Sequence[tuple[str, int]]

    @classmethod
    def of(cls, job: Mapping[str, Any]) -> Self:
        """실행 입력으로 만듭니다.

        그룹의 목록은 부모가 실행 입력에 넣어 둔 것입니다(:func:`uju.run.job.assemble_job`).
        """
        return cls(GroupTable.from_job(job), job["num_scenarios"], job["projection_months"], job["vars"])

    @property
    def size(self) -> int:
        """집계 배열의 크기(바이트)입니다."""
        month_fields = len(record_names(self.outputs))
        cells = self.num_scenarios * len(self.outputs) + self.projection_months * month_fields
        return self.groups.count * cells * _CELL_BYTES

    @property
    def problem(self) -> str | None:
        """집계 배열이 가용 메모리를 넘으면 그 문제입니다. 가용 메모리를 모르면 판정하지 않습니다.

        계약마다 값이 다른 컬럼을 `[run] group_by` 에 적었을 때 걸립니다.
        """
        available = machine.available_memory_bytes()
        if not self.groups.columns or available is None or self.size <= available * machine.MEMORY_HEADROOM:
            return None
        return (
            f"The aggregation arrays per worker for groups {self.groups.describe()}, {machine.human_bytes(self.size)}, "
            f"exceed the available memory {machine.human_bytes(available)}: groups x (scenarios {self.num_scenarios} x "
            f"by_scenario fields {len(self.outputs)} + horizon {self.projection_months} x by_month fields "
            f"{len(record_names(self.outputs))}) x 8 bytes. by_policy already covers columns with nearly as many "
            "groups as policies; list columns with few groups in [run] group_by."
        )


def worker_bytes(job: Mapping[str, Any], facts: BuildFacts) -> int:
    """워커 하나가 계약 수와 상관없이 쓰는 메모리(바이트)입니다. 엔진의 상태와 집계 배열을 더합니다."""
    state = facts.engine_state
    time_axis = facts.time_axis or job["projection_months"]
    return state["fixed"] + state["per_step"] * time_axis + GroupMemory.of(job).size
