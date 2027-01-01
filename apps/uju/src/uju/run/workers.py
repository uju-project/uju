"""워커 프로세스의 기록입니다. 어느 컴퓨터에서 얼마나 걸렸는지를 샤드 기록과 `run.log` 에 적습니다."""

from __future__ import annotations

import os
import platform
import statistics
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Self


@dataclass(frozen=True)
class WorkerStats:
    """프로세스 하나가 시작한 뒤 지금까지의 누적 기록입니다. 산출물을 합칠 때는 비교하지 않습니다.

    느린 워커를 조사하는 데 씁니다. CPU 시간이 경과 시간보다 훨씬 짧으면 프로세스가 CPU 를 받지 못했고, 비슷하면 계산이
    오래 걸렸습니다. CPU 시간은 모든 스레드의 합이라 경과 시간보다 조금 길 수 있습니다. 첫 계약의 시간에는 엔진을 여는
    시간이 들어갑니다.
    """

    host: str
    pid: int
    wall_seconds: float
    cpu_seconds: float
    policies_done: int
    first_policy_seconds: float
    median_policy_seconds: float
    max_policy_seconds: float
    #: 가장 오래 걸린 계약의 번호. 끝낸 계약이 없으면 `None`.
    max_policy_id: int | None

    @classmethod
    def measure(cls, wall_seconds: float, samples: Sequence[tuple[int, float]]) -> Self:
        """이 프로세스의 기록을 만듭니다. `samples` 는 끝낸 순서로 적은 (계약 번호, 걸린 초)입니다."""
        times = os.times()
        seconds = [elapsed for _policy_id, elapsed in samples]
        slowest_id, slowest = max(samples, key=lambda sample: sample[1], default=(None, 0.0))
        return cls(
            host=platform.node(),
            pid=os.getpid(),
            wall_seconds=wall_seconds,
            cpu_seconds=times.user + times.system,
            policies_done=len(samples),
            first_policy_seconds=seconds[0] if seconds else 0.0,
            median_policy_seconds=statistics.median(seconds) if seconds else 0.0,
            max_policy_seconds=slowest,
            max_policy_id=slowest_id,
        )

    @property
    def cpu_ratio(self) -> float:
        """경과 시간에 대한 CPU 시간의 비율입니다."""
        return self.cpu_seconds / self.wall_seconds if self.wall_seconds > 0 else 0.0

    def describe(self) -> str:
        slowest = f"slowest policy {self.max_policy_seconds:.1f}s"
        if self.max_policy_id is not None:
            slowest += f" (policy_id={self.max_policy_id})"
        return (
            f"wall {self.wall_seconds:.1f}s, CPU {self.cpu_seconds:.1f}s (CPU/wall {self.cpu_ratio:.2f}), "
            f"first policy {self.first_policy_seconds:.1f}s, {slowest}, median {self.median_policy_seconds:.3f}s, "
            f"policies {self.policies_done}, host={self.host} pid={self.pid}"
        )
