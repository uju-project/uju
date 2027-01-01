"""`uju run --jobs N` 의 병렬 실행입니다. 구간을 샤드로 나눠 워커 풀에서 계산하고 산출물을 합칩니다.

샤드의 산출물은 `parts/<워커>/<샤드>` 에 쓰고, 합친 뒤 지웁니다. 워커마다의 로그는 `worker-logs/<워커>.log` 로 남깁니다.
계약마다 걸린 시간이 이 로그에만 있어 느린 워커를 조사할 때 필요합니다.
"""

from __future__ import annotations

import re
import shutil
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from uju.plural import counted

from . import merging
from .launch import termination_as_exit
from .manifest import EXIT_PARTIAL, MANIFEST_FILENAME, clear_manifest, read_manifest
from .outputs import clear_owned
from .plan import plan_merge
from .pool import Journal, Pool, Task
from .slices import Slice, format_slice, plan_chunks

PARTS_DIRNAME = "parts"
WORKER_LOGS_DIRNAME = "worker-logs"

#: bash, PowerShell, cmd 에서 따옴표 없이 쓸 수 있는 인자입니다.
_PLAIN_WORD = re.compile(r"[A-Za-z0-9_@%+=:,./\\-]+")


def run_parallel(
    script: Path,
    workers: int,
    job: Mapping[str, Any],
    *,
    keep_parts: bool,
    chunk_size: int | None,
    narrate: Callable[[str], None],
    rerun: Sequence[str],
) -> int | None:
    """빌드의 `main.py` 를 워커로 띄워 나눠 계산하고 종료 코드를 반환합니다. 나눌 수 없으면 계산하지 않고 `None` 을
    반환합니다.

    계산하지 못한 샤드가 있으면 합치지 않고, 그 샤드만 다시 계산할 명령을 적습니다. `rerun` 은 그 명령의 앞부분입니다.
    이번 실행과 같은 작업 폴더, 모델, 빌드를 가리켜야 합니다.
    """
    policies, scenarios = job["policies"], job["scenarios"]
    axis, chunks, count = plan_chunks(policies, scenarios, workers, chunk_size)
    if axis == "scenarios":
        narrate(
            f"{counted(policies[1] - policies[0], 'policy')} < {counted(workers, 'worker')}; "
            f"splitting on the scenario axis ({counted(len(chunks), 'shard')})"
        )
    if len(chunks) < 2:
        narrate("Nothing to split; running serially.")
        return None
    tasks = [
        Task(
            index,
            policies=chunk if axis == "policies" else policies,
            scenarios=chunk if axis == "scenarios" else scenarios,
            label=format_slice(chunk),
        )
        for index, chunk in enumerate(chunks)
    ]

    out_root = Path(job["out_dir"])
    parts_root = out_root / PARTS_DIRNAME
    clear_parts(parts_root)
    clear_worker_logs(out_root / WORKER_LOGS_DIRNAME)
    out_root.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    with termination_as_exit(), (out_root / "run.log").open("w", encoding="utf-8") as file:
        journal = Journal(file, narrate)
        if clear_manifest(out_root):
            journal.record(
                f"Removed the last shard record; a new one is written after the merge: {out_root / MANIFEST_FILENAME}"
            )
        journal.note(
            f"Parallel run: {counted(count, 'worker')}, {counted(len(tasks), 'shard')} ({chunks[0][1] - chunks[0][0]} "
            f"{axis} per shard), policies {format_slice(policies)}, scenarios {format_slice(scenarios)}"
        )
        with Pool(script, job, parts_root, journal) as pool:
            pool.run(tasks, count)
        for worker in pool.workers:
            journal.note(f"  worker {worker.index}: {counted(worker.served, 'shard')}, {worker.describe()}")
        if any(task.done is None for task in tasks):
            _note_lost(journal, tasks, job, parts_root, rerun)
            return 1
        failed = _merge(journal, [task.done for task in tasks], job, out_root)
        kept = _keep_worker_logs(parts_root, out_root / WORKER_LOGS_DIRNAME)
        journal.note(
            f"Worker logs kept: {out_root / WORKER_LOGS_DIRNAME} ({counted(kept, 'file')}; per-policy elapsed times "
            "are here)"
        )
        if keep_parts:
            journal.note(f"Shards kept: {parts_root} (--keep-parts)")
        else:
            shutil.rmtree(parts_root)
        journal.note(
            f"All done: {counted(count, 'worker')}, {counted(len(tasks), 'shard')}, "
            f"{time.perf_counter() - started:.1f}s"
        )
    return EXIT_PARTIAL if failed else 0


def _merge(journal: Journal, folders: Sequence[Path], job: Mapping[str, Any], out_root: Path) -> bool:
    """샤드들을 산출물 폴더에 합칩니다. 실패한 계약이 있었는지 반환합니다."""
    started = time.perf_counter()
    plan = plan_merge(
        [read_manifest(folder) for folder in folders], policies=job["policies"], scenarios=job["scenarios"]
    )
    written = merging.merge(folders, plan, out_root, journal.narrate)
    plan.manifest.write(out_root)
    journal.note(
        f"Merged {counted(written, 'file')} ({counted(len(folders), 'shard')}, "
        f"{time.perf_counter() - started:.1f}s) → {out_root}"
    )
    return bool(plan.manifest.failed)


def _note_lost(
    journal: Journal, tasks: Sequence[Task], job: Mapping[str, Any], parts_root: Path, rerun: Sequence[str]
) -> None:
    """끝나지 못한 샤드를 다시 계산하고 합칠 명령을 적습니다."""
    lost = [task for task in tasks if task.done is None]
    journal.note(
        f"{counted(len(lost), 'shard was', 'shards were')} lost; nothing is merged and the shards are kept. Rerun "
        "only the lost shards, then merge:"
    )
    for task in lost:
        folder = task.lost or parts_root / "0" / str(task.index)
        words = [*rerun, *_range_words(task.policies, task.scenarios), "--out", str(folder)]
        journal.note(f"  {command_line(words)}")
    merge = ["uv", "run", "uju", "merge", str(parts_root), "--out", job["out_dir"]]
    journal.note(f"  {command_line([*merge, *_range_words(job['policies'], job['scenarios'])])}")


def _range_words(policies: Slice, scenarios: Slice) -> list[str]:
    return ["--policies", format_slice(policies), "--scenarios", format_slice(scenarios)]


def command_line(words: Sequence[str]) -> str:
    """명령을 셸에 붙여 넣을 수 있는 한 줄로 만듭니다. 공백이나 한글이 있는 인자는 큰따옴표로 감쌉니다."""
    return " ".join(word if _PLAIN_WORD.fullmatch(word) else f'"{word}"' for word in words)


# =============================================================================
# 이전 실행의 폴더와 로그
# =============================================================================
def clear_parts(parts_root: Path) -> None:
    """이전 실행의 샤드 폴더를 지웁니다.

    워커 폴더에는 `worker.log` 가, 그 샤드를 다시 계산한 폴더에는 샤드 기록이 있습니다.
    """
    clear_owned(parts_root, _is_part, "The shard folder")


def _is_part(child: Path) -> bool:
    return child.is_dir() and (
        (child / MANIFEST_FILENAME).is_file() or (child / "worker.log").is_file() or not any(child.iterdir())
    )


def clear_worker_logs(logs_root: Path) -> None:
    """이전 실행의 워커 로그를 지웁니다. 지우지 않으면 워커를 줄인 실행 뒤에 이전 워커의 로그가 남습니다."""
    clear_owned(logs_root, _is_worker_log, "The worker log folder")


def _is_worker_log(child: Path) -> bool:
    return child.is_file() and child.suffix == ".log" and child.stem.isdigit()


def _keep_worker_logs(parts_root: Path, logs_root: Path) -> int:
    """워커마다의 `run.log` 를 `worker-logs/<워커>.log` 로 복사하고 그 수를 반환합니다."""
    logs_root.mkdir(parents=True, exist_ok=True)
    logs = list(parts_root.glob("*/run.log"))
    for log in logs:
        shutil.copy2(log, logs_root / f"{log.parent.name}.log")
    return len(logs)
