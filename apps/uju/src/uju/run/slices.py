"""계약과 시나리오를 나누는 구간의 계산입니다.

구간은 0 부터 세는 반열린 구간 `[start, stop)` 입니다. 계약 번호는 `policy_dir` 의 parquet 을 파일 이름 순서로 이어 붙인
전역 번호이고(:func:`policy_files`), 시나리오 번호는 `0` 부터 `num_scenarios` 앞까지입니다.

나눠서 계산한 샤드를 더하면 한 번에 계산한 값과 같습니다. 집계 셋이 모두 덧셈이기 때문입니다.

    by_policy[i]   += 값 / num_scenarios      # 계약마다의 시나리오 평균
    by_scenario[s] += 값                      # 시나리오마다의 계약 합
    by_month[t]    += 값 / num_scenarios      # 달마다의 계약 합, 시나리오 평균

그래서 시나리오를 나누어도 `num_scenarios` 는 전체 수를 씁니다. 모델이 `policy_id` 와 `scenario_id` 를 값으로 읽을 수
있으므로 번호도 샤드마다 다시 매기지 않습니다.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

#: 반열린 구간 `[start, stop)`.
Slice = tuple[int, int]

#: `"1000:"` 처럼 끝을 적지 않은 구간의 `stop`. :func:`resolve_slice` 가 전체 크기로 바꿉니다.
OPEN_END = -1


# =============================================================================
# 구간
# =============================================================================
def parse_slice(text: str, label: str) -> Slice:
    """`START:STOP` 을 읽습니다.

    시작을 비우면 0 이고 끝을 비우면 :data:`OPEN_END` 입니다. `label` 은 오류 메시지에 적을 이름입니다.
    """
    start_text, separator, stop_text = text.partition(":")
    if not separator:
        raise ValueError(f"{label} must be in START:STOP form: {text!r} (for example 0:10000, 10000:, :10000)")
    try:
        start = int(start_text) if start_text.strip() else 0
        stop = int(stop_text) if stop_text.strip() else OPEN_END
    except ValueError:
        raise ValueError(f"{label} has a range value that is not an integer: {text!r}") from None
    if start < 0:
        raise ValueError(f"{label} must start at 0 or above: {start}")
    if stop != OPEN_END and stop <= start:
        raise ValueError(f"{label} is empty: {start}:{stop}")
    return start, stop


def resolve_slice(value: Sequence[int] | None, total: int, label: str) -> Slice:
    """구간을 전체 크기에 맞춥니다. 구간을 주지 않으면 전부입니다.

    전체를 N 등분하는 스크립트의 마지막 구간은 끝이 전체 크기를 넘기 쉬우므로 잘라서 받습니다. 시작이 전체 크기를 넘으면
    계산할 것이 없으므로 `ValueError` 입니다.
    """
    if value is None:
        return 0, total
    start, stop = value
    if stop == OPEN_END:
        stop = total
    if start >= total:
        raise ValueError(f"{label} starts outside the total size: {start}:{stop} (total {total})")
    return start, min(stop, total)


def covers(ranges: Iterable[Slice], whole: Slice) -> bool:
    """구간들이 `whole` 을 빈틈없이 덮는지 봅니다. 서로 겹쳐도 됩니다."""
    covered, stop = whole
    for first, last in sorted(ranges):
        if first > covered:
            return False
        covered = max(covered, last)
    return covered >= stop


def format_slice(value: Slice) -> str:
    return f"{value[0]}:{value[1]}"


# =============================================================================
# 계약 파일
# =============================================================================
def policy_files(policy_dir: str | Path) -> list[Path]:
    """계약 parquet 들을 파일 이름 순서로 반환합니다. 이 순서가 전역 계약 번호를 정합니다."""
    return sorted(Path(policy_dir).glob("*.parquet"))


def parquet_rows(path: str | Path) -> int:
    """parquet 의 행 수입니다. 메타데이터만 읽습니다."""
    from pyarrow import parquet

    return int(parquet.ParquetFile(path).metadata.num_rows)


def policy_row_counts(paths: Sequence[Path]) -> list[tuple[str, int]]:
    """계약 파일마다의 (이름, 행 수)입니다."""
    return [(path.stem, parquet_rows(path)) for path in paths]


def total_rows(files: Iterable[tuple[str, int]]) -> int:
    return sum(rows for _stem, rows in files)


@dataclass(frozen=True)
class FileShare:
    """계약 파일 하나에서 이번 샤드가 계산하는 행 `[start, stop)` 입니다. `rows` 는 파일 전체의 행 수입니다.

    계산하는 행이 없는 파일도 샤드 기록에 남깁니다. 합칠 때 어느 샤드도 계산하지 않은 파일을 찾기 위해서입니다.
    """

    stem: str
    rows: int
    start: int
    stop: int

    @property
    def count(self) -> int:
        return self.stop - self.start

    @property
    def empty(self) -> bool:
        return self.count <= 0


def plan_shares(files: Sequence[tuple[str, int]], policies: Slice) -> tuple[FileShare, ...]:
    """전역 계약 구간을 파일마다의 행 구간으로 나눕니다. `files` 는 파일 이름 순서의 (이름, 행 수)입니다."""
    start, stop = policies
    shares: list[FileShare] = []
    offset = 0
    for stem, rows in files:
        first = min(max(start - offset, 0), rows)
        last = min(max(stop - offset, 0), rows)
        shares.append(FileShare(stem, rows, first, last))
        offset += rows
    return tuple(shares)


def locate(files: Sequence[tuple[str, int]], policy_id: int) -> tuple[str, int]:
    """전역 계약 번호가 어느 파일의 몇 번째 행인지 찾습니다."""
    total = total_rows(files)
    if not 0 <= policy_id < total:
        raise ValueError(
            f"Policy number {policy_id} is outside all {total} policies; the number is the 0-based global number over "
            f"the parquet files of policy_dir joined in file name order (0 to {total - 1})."
        )
    (share,) = (one for one in plan_shares(files, (policy_id, policy_id + 1)) if not one.empty)
    return share.stem, share.start


# =============================================================================
# 샤드로 나누기
# =============================================================================
#: 계약 축을 나눌 때 워커 하나에 돌아가는 샤드 수의 목표입니다. 샤드가 작을수록 느린 워커를 덜 기다리지만, 샤드마다
#: 산출물을 쓰고 계약 상태를 할당하는 비용이 듭니다. 12 이면 수십 분 걸리는 실행에서 샤드 하나가 몇 분입니다.
CHUNKS_PER_WORKER = 12


def split_chunks(base: Slice, count: int) -> list[Slice]:
    """구간을 크기가 같은 `count` 개로 나눕니다."""
    start, stop = base
    span = stop - start
    return [(start + index * span // count, start + (index + 1) * span // count) for index in range(count)]


def chunks_of_size(base: Slice, size: int) -> list[Slice]:
    """구간을 앞에서부터 크기 `size` 로 자릅니다. 마지막 구간은 더 짧을 수 있습니다."""
    start, stop = base
    return [(first, min(first + size, stop)) for first in range(start, stop, size)]


def plan_axis(policies: Slice, scenarios: Slice, workers: int) -> tuple[str, list[Slice]]:
    """나눌 축(`policies` 또는 `scenarios`)을 정하고 그 축을 워커 수로 등분합니다.

    계약이 워커보다 적을 때만 시나리오 축을 나눕니다. 시나리오도 모자라면 시나리오 수만큼만 나눕니다. 두 축을 함께
    나누지 않습니다.
    """
    if policies[1] - policies[0] >= workers:
        return "policies", split_chunks(policies, workers)
    return "scenarios", split_chunks(scenarios, max(1, min(workers, scenarios[1] - scenarios[0])))


def chunk_size(span: int, workers: int, axis: str, explicit: int | None = None) -> int:
    """샤드 하나의 크기입니다. `explicit` 은 `--chunk-size` 입니다.

    계약 축은 워커마다 :data:`CHUNKS_PER_WORKER` 개가 되게 나눕니다. 시나리오 축은 샤드마다 계약 상태를 다시 할당하는
    비용이 계산보다 클 수 있어 워커마다 하나로 나눕니다.
    """
    if explicit is not None:
        if explicit < 1:
            raise ValueError(f"--chunk-size must be 1 or above: {explicit}")
        return explicit
    count = workers * CHUNKS_PER_WORKER if axis == "policies" else workers
    return max(1, -(-span // count))


def plan_chunks(
    policies: Slice, scenarios: Slice, workers: int, explicit: int | None = None
) -> tuple[str, list[Slice], int]:
    """나눌 축, 샤드의 구간들, 실제로 쓸 워커 수를 정합니다. 샤드가 워커보다 적으면 워커를 그만큼만 시작합니다."""
    axis, equal = plan_axis(policies, scenarios, workers)
    start, stop = policies if axis == "policies" else scenarios
    chunks = chunks_of_size((start, stop), chunk_size(stop - start, len(equal), axis, explicit))
    return axis, chunks, min(len(equal), len(chunks))
