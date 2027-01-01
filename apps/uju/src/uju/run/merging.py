"""나눠 계산한 샤드의 산출물을 합칩니다.

`by_scenario` 와 `by_month` 는 샤드마다 자기 계약의 합이라 모두 더합니다. `by_policy` 는 시나리오를 나눈 샤드끼리
더하고, 계약을 나눈 샤드끼리는 계약 순서로 잇습니다. 무엇을 더하고 이을지는 :func:`uju.run.plan.plan_merge` 의 계획이
정합니다.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import pandas as pd

from uju.tables.files import read_parquet_frame

from .outputs import BY_POLICY, PARTS, output_path
from .plan import MergePlan, StemPlan
from .slices import format_slice


def merge(folders: Sequence[Path], plan: MergePlan, out_dir: Path, narrate: Callable[[str], None]) -> int:
    """계획대로 합쳐 `out_dir` 에 쓰고 파일의 수를 반환합니다. 기록은 쓰지 않습니다."""
    written = 0
    for run_id in plan.manifest.run_ids:
        for stem in plan.stems:
            if not stem.groups:
                narrate(f"  [{run_id}] {stem.stem}: no policies assigned, skipped")
                continue
            for part in PARTS:
                write_output(_merge_part(folders, stem, run_id, part), output_path(out_dir, run_id, stem.stem, part))
                written += 1
            narrate(f"  [{run_id}] {stem.stem}: policies {format_slice(stem.share)}/{stem.rows} rows")
    return written


def _merge_part(folders: Sequence[Path], stem: StemPlan, run_id: int, part: str) -> pd.DataFrame:
    label = f"{stem.stem}.{part}"

    def total(sources: Sequence[int]) -> pd.DataFrame:
        return sum_frames([read_output(folders[index], run_id, stem.stem, part) for index in sources], label)

    if part != BY_POLICY:
        return total(stem.sources)
    merged = pd.concat([total(group.sources) for group in stem.groups])
    expected = stem.share[1] - stem.share[0]
    if len(merged) != expected:
        raise ValueError(
            f"The row count of the merged {label} differs from the target share: "
            f"{len(merged)} != {expected} (share {format_slice(stem.share)})"
        )
    return merged


def sum_frames(frames: Sequence[pd.DataFrame], label: str) -> pd.DataFrame:
    """표들을 더합니다. 컬럼이나 인덱스가 다르면 `ValueError` 입니다.

    pandas 는 인덱스가 다른 표도 더하면서 짝이 없는 행을 NaN 으로 채우므로 먼저 비교합니다.
    """
    head, *others = frames
    for other in others:
        require_same_columns(head, other, label)
        if not other.index.equals(head.index):
            raise ValueError(
                f"The index of {label} differs between shards; they are not outputs of the same aggregation groups."
            )
    total = head.copy()
    for other in others:
        total += other
    return total


def require_same_columns(one: pd.DataFrame, other: pd.DataFrame, label: str) -> None:
    if list(one.columns) != list(other.columns):
        raise ValueError(
            f"The columns of {label} differ; they are not outputs of the same build.\n"
            f"  {list(one.columns)}\n  {list(other.columns)}"
        )


def read_output(folder: Path, run_id: int, stem: str, part: str) -> pd.DataFrame:
    path = output_path(folder, run_id, stem, part)
    if not path.is_file():
        raise FileNotFoundError(
            f"An output of a shard is missing: {path}\n  → The run of that shard did not finish. Run it again, "
            "then merge."
        )
    return read_parquet_frame(path)


def write_output(frame: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(path)
