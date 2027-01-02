"""계약마다 계산한 값을 세 산출물에 더하고 parquet 으로 저장합니다.

- `by_policy`: 계약마다 한 행입니다. 저장 시점의 값을 시나리오 수로 나눠 더합니다.
- `by_scenario`: 시나리오마다 한 행입니다. 저장 시점의 값을 더합니다.
- `by_month`: 평가 시점부터 시점마다 한 행입니다. 값을 시나리오 수로 나눠 더합니다.

더하는 순서는 계약 순서이고, 계약 안에서는 시나리오 순서입니다. numpy 로 여러 시나리오를 한 번에 더할 때도 이 순서를
지킵니다(:func:`running_sum`). 그래야 시나리오를 몇 개씩 묶어 더하든 같은 값이 나오고, 계약으로 나누는 방법이 달라도
`by_policy` 가 비트까지 같습니다. `by_scenario` 와 `by_month` 는 샤드마다 0 에서 시작해 더한 뒤 샤드의 합을 더하므로,
나누는 방법이 다르면 반올림만큼 다릅니다.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import numpy as np
import pandas as pd

from uju.build.vars import OutputSpec
from uju.compiler.kernel.artifact import Artifact
from uju.compiler.kernel.host import Frame
from uju.compiler.schedule import LANE

from .groups import GroupTable
from .outputs import PARTS

logger = logging.getLogger(__name__)

#: `by_month` 의 값을 더하기 전에 모아 두는 버퍼의 상한(바이트)입니다. 시나리오를 모두 모으면 워커마다 수백 MB 가 될 수
#: 있고, 시나리오 묶음마다 더하면 numpy 호출이 많아집니다.
MONTH_BUFFER_BYTES = 16 * 2**20
#: 계약 하나의 저장 시점 값을 더할 때 한 번에 더하는 크기의 상한(바이트)입니다. 더하는 동안 이 크기의 배열을 몇 개 더
#: 만듭니다. 시나리오와 저장 시점이 모두 많은 실행에서 모든 시점을 한 번에 더하면 그 배열이 수백 MB 가 됩니다.
SNAPSHOT_BLOCK_BYTES = 4 * 2**20


@dataclass(frozen=True)
class Selection:
    """이번 실행이 기록하는 변수와 시점입니다."""

    #: `by_policy` 와 `by_scenario` 에 저장하는 변수와 시점입니다.
    snapshots: tuple[OutputSpec, ...]
    #: `by_month` 에 저장하는 변수입니다.
    month_names: tuple[str, ...]
    num_scenarios: int
    projection_months: int

    @cached_property
    def names(self) -> tuple[str, ...]:
        """기록하는 변수의 이름을 정렬해 반환합니다."""
        return tuple(sorted({spec.name for spec in self.snapshots} | set(self.month_names)))

    @cached_property
    def times(self) -> dict[str, np.ndarray]:
        """변수마다의 저장 시점입니다. 평가 시점부터 센 번호이고 작은 것부터 적습니다."""
        found: dict[str, set[int]] = {}
        for spec in self.snapshots:
            found.setdefault(spec.name, set()).add(spec.time_index)
        return {name: np.array(sorted(times), dtype=np.int64) for name, times in found.items()}

    @cached_property
    def time_indices(self) -> tuple[int, ...]:
        """모든 변수의 저장 시점을 한 번씩 반환합니다."""
        return tuple(sorted({spec.time_index for spec in self.snapshots}))


class Totals:
    """계약 파일 하나의 세 산출물입니다. 값은 모두 float64 이고, 배열 변수는 그 모양을 그대로 둡니다."""

    def __init__(self, selection: Selection, shapes: dict[str, tuple[int, ...]], policies: int, groups: int) -> None:
        self._selection = selection
        #: 계약의 수입니다.
        self.policies = policies
        #: 변수마다 (계약, 저장 시점, *모양) 배열입니다. 저장 시점의 순서는 `Selection.times` 와 같습니다. 시점마다 배열을
        #: 따로 두면, 저장 시점이 많은 실행이 계약마다 시점의 수만큼 numpy 를 부릅니다.
        self.by_policy = _saved_values(selection, shapes, policies)
        #: 변수마다 (그룹과 시나리오, 저장 시점, *모양) 배열입니다.
        self.by_scenario = _saved_values(selection, shapes, groups * selection.num_scenarios)
        months = np.dtype([(name, np.float64, shapes[name]) for name in selection.month_names])
        self.by_month = np.zeros(groups * selection.projection_months, dtype=months)

    def is_finite(self, row: int) -> bool:
        """계약 하나의 값에 무한대와 NaN 이 없는지 반환합니다."""
        return all(np.isfinite(values[row]).all() for values in self.by_policy.values())

    def mark_failed(self, row: int) -> None:
        """실패한 계약의 행을 NaN 으로 채웁니다."""
        for values in self.by_policy.values():
            values[row] = np.nan

    def write(self, folder: Path, stem: str, grouping: GroupTable, policy_index: pd.Index) -> None:
        """세 산출물을 `<folder>/<stem>.<산출물>.parquet` 으로 씁니다. `policy_index` 는 `by_policy` 의 인덱스입니다."""
        folder.mkdir(parents=True, exist_ok=True)
        by_month = {name: self.by_month[name] for name in self._selection.month_names}
        frames = (
            _flat_frame(self._columns(self.by_policy), policy_index),
            _flat_frame(
                self._columns(self.by_scenario),
                grouping.aggregate_index(self._selection.num_scenarios, "scenario_id"),
            ),
            _flat_frame(by_month, grouping.aggregate_index(len(self.by_month) // grouping.count, "month")),
        )
        for part, frame in zip(PARTS, frames, strict=True):
            path = folder / f"{stem}.{part}.parquet"
            frame.to_parquet(path)
            logger.info('result saved: path="%s" shape=%s', path.resolve(), frame.shape)

    def _columns(self, saved: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
        """산출물의 컬럼 이름마다의 값입니다. 기록 변수를 적은 순서입니다."""
        times = self._selection.times
        return {
            spec.label: saved[spec.name][:, np.searchsorted(times[spec.name], spec.time_index)]
            for spec in self._selection.snapshots
        }


def _saved_values(selection: Selection, shapes: dict[str, tuple[int, ...]], rows: int) -> dict[str, np.ndarray]:
    """변수마다 저장 시점의 값을 담을, 0 으로 채운 (행, 저장 시점, *모양) 배열입니다."""
    return {name: np.zeros((rows, len(times), *shapes[name])) for name, times in selection.times.items()}


class Aggregator:
    """상품 하나의 아티팩트를 계약마다 실행해 기록 변수를 :class:`Totals` 에 더합니다."""

    def __init__(self, artifact: Artifact, selection: Selection) -> None:
        layout = artifact.layout
        self.artifact = artifact
        self.selection = selection
        self.shapes = {name: layout.shapes[name].shape for name in selection.names}
        #: 시나리오마다 값이 다른 변수입니다. 나머지는 계약마다 값이 하나이고 모든 시나리오가 함께 씁니다.
        self.per_scenario = {name for name in selection.names if layout.slots[name].program == LANE}

    def totals(self, policies: int, groups: int) -> Totals:
        return Totals(self.selection, self.shapes, policies, groups)

    def add_policy(self, frame: Frame, scenarios: Sequence[int], totals: Totals, row: int, group: int) -> None:
        """계약 하나를 계산해 더합니다. 커널이 실패하면 `KernelError` 를 내고 `totals` 는 바꾸지 않습니다."""
        selection = self.selection
        first_month = group * selection.projection_months
        values = _PolicyValues(self, frame, len(scenarios), totals.by_month[first_month:])
        for batch in self.artifact.run(frame, scenarios):
            values.collect(batch)
        values.finish()

        positions = group * selection.num_scenarios + np.asarray(scenarios, dtype=np.int64)
        for name, saved in values.snapshots.items():
            by_policy, by_scenario = totals.by_policy[name][row], totals.by_scenario[name]
            times = saved.shape[1]
            block = max(SNAPSHOT_BLOCK_BYTES * times // max(saved.nbytes, 1), 1)
            for start in range(0, times, block):
                part = slice(start, start + block)
                found = saved[:, part]
                by_policy[part] = running_sum(by_policy[part], found / selection.num_scenarios)
                by_scenario[positions, part] += found


class _PolicyValues:
    """계약 하나를 계산하는 동안 시나리오 묶음마다 기록 변수를 모읍니다."""

    def __init__(self, aggregator: Aggregator, frame: Frame, scenarios: int, by_month: np.ndarray) -> None:
        selection, shapes = aggregator.selection, aggregator.shapes
        layout, span = aggregator.artifact.layout, frame.span
        self._aggregator = aggregator
        self._span = slice(span.origin, span.loop_end)
        #: 이름마다 루프가 계산하는 시점의 끝입니다. 그 뒤의 시점은 0 입니다.
        self._stops = {name: getattr(span, layout.ends[name]) for name in selection.names}
        #: 변수마다 (시나리오, 저장 시점, *모양) 배열입니다.
        self.snapshots = _saved_values(selection, shapes, scenarios)
        self._filled = 0

        months = max(span.loop_end - span.origin, 0)
        scenario_bytes = 8 * months * sum(math.prod(shapes[name]) for name in selection.month_names)
        self._capacity = min(scenarios, max(layout.lanes, MONTH_BUFFER_BYTES // max(scenario_bytes, 1)))
        self._by_month = by_month[:months]
        self._month_sums = {name: self._by_month[name] for name in selection.month_names}
        self._month_buffer = {name: np.zeros((self._capacity, months, *shapes[name])) for name in selection.month_names}
        self._buffered = 0

    def collect(self, scenarios: Sequence[int]) -> None:
        """커널이 방금 계산한 시나리오 묶음의 값을 읽습니다."""
        width = len(scenarios)
        if self._buffered + width > self._capacity:
            self._add_months()
        rows = slice(self._filled, self._filled + width)
        buffer_rows = slice(self._buffered, self._buffered + width)
        origin = self._span.start
        aggregator = self._aggregator
        stored = {}
        for name, stop in self._stops.items():
            lanes = slice(0, width if name in aggregator.per_scenario else 1)
            stored[name] = aggregator.artifact.values(name, stop)[:, :, lanes]
        for name, target in self.snapshots.items():
            values, times = stored[name], origin + aggregator.selection.times[name]
            # 계산이 끝난 뒤의 저장 시점은 0 으로 남깁니다.
            times = times[: np.searchsorted(times, len(values))]
            found = values[times].transpose(2, 0, 1)
            target[rows, : len(times)] = found.reshape(*found.shape[:2], *target.shape[2:])
        for name, buffer in self._month_buffer.items():
            values = stored[name][self._span]
            target = buffer[buffer_rows]
            # 남은 달이 없는 계약은 `values` 가 비어 있어, 시나리오 수를 `-1` 로 두면 NumPy 가 정하지 못합니다.
            lanes = values.shape[2]
            target[:, : len(values)] = values.transpose(2, 0, 1).reshape(lanes, len(values), *target.shape[2:])
            target[:, len(values) :] = 0.0
        self._filled += width
        self._buffered += width

    def _add_months(self) -> None:
        count = self._aggregator.selection.num_scenarios
        for name, buffer in self._month_buffer.items():
            self._month_sums[name] = running_sum(self._month_sums[name], buffer[: self._buffered] / count)
        self._buffered = 0

    def finish(self) -> None:
        """남은 버퍼를 더하고 `by_month` 에 씁니다."""
        self._add_months()
        for name, total in self._month_sums.items():
            self._by_month[name] = total


def running_sum(start: np.ndarray, values: np.ndarray) -> np.ndarray:
    """`start` 에 `values` 를 첫 축의 순서대로 더합니다. 하나씩 `+=` 한 것과 비트까지 같습니다.

    `np.add.accumulate` 는 앞의 합에 다음 값을 차례로 더합니다. 둘씩 묶어 더하는 `np.sum` 은 마지막 비트가 다를 수
    있습니다.
    """
    stacked = np.concatenate([np.asarray(start, dtype=np.float64)[np.newaxis], values])
    return np.add.accumulate(stacked, axis=0)[-1]


def _flat_frame(named: dict[str, np.ndarray], index: pd.Index) -> pd.DataFrame:
    """이름마다의 값을 표로 바꿉니다. 배열은 원소마다 한 컬럼(`VAR(0, 1)`)이 됩니다."""
    columns: dict[str, np.ndarray] = {}
    for name, values in named.items():
        if values.ndim == 1:
            columns[name] = values
            continue
        for position in np.ndindex(values.shape[1:]):
            columns[f"{name}({', '.join(map(str, position))})"] = values[(slice(None), *position)]
    return pd.DataFrame(columns, index=index)
