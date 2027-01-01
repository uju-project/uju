"""워커 여럿에 샤드를 하나씩 맡기는 풀입니다. 워커는 빌드 폴더의 `main.py --worker <번호>` 입니다.

워커는 stdin 의 첫 줄로 실행 입력을, 그 뒤로 샤드를 한 줄씩 받고, 샤드를 끝낼 때마다 stdout 에 결과를 JSON 한 줄로
보냅니다. 풀은 결과를 받는 대로 다음 샤드를 주므로 느린 워커는 샤드를 적게 받습니다. 남은 샤드가 없는데 오래 걸리는
샤드가 있으면 쉬는 워커에도 맡기고 먼저 끝난 쪽을 씁니다.
"""

from __future__ import annotations

import json
import queue
import shutil
import statistics
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from itertools import takewhile
from pathlib import Path
from typing import Any, Self, TextIO

from uju.plural import counted

from .launch import STOP_SECONDS, start_runner
from .manifest import EXIT_PARTIAL, MANIFEST_FILENAME
from .slices import Slice
from .workers import WorkerStats

#: 끝난 샤드의 소요 시간의 중앙값에 이 배수를 곱한 시간보다 오래 걸리는 샤드를 쉬는 워커에도 맡깁니다.
STRAGGLER_FACTOR = 2.0

#: 오래 걸리는 샤드를 찾기 시작하는, 끝난 샤드의 수입니다.
STRAGGLER_MIN_SAMPLES = 4

#: 콘솔에 진행 상황을 내는 간격(초)입니다.
PROGRESS_INTERVAL = 5.0

#: 동시에 시작하는 워커의 수입니다. 하나를 시작하는 데 몇 초씩 걸리는 컴퓨터가 있습니다.
SPAWN_CONCURRENCY = 8

#: 할 일이 없는 워커가 스스로 끝나기를 기다리는 시간(초)입니다.
EXIT_SECONDS = 30.0


@dataclass(frozen=True)
class Journal:
    """진행 상황을 콘솔과 산출물 폴더의 `run.log` 에 적습니다."""

    file: TextIO
    #: 콘솔에만 적습니다.
    narrate: Callable[[str], None]

    def record(self, text: str) -> None:
        """`run.log` 에만 적습니다."""
        self.file.write(text + "\n")
        self.file.flush()

    def note(self, text: str) -> None:
        self.narrate(text)
        self.record(text)


@dataclass
class Task:
    """샤드 하나입니다."""

    index: int
    policies: Slice
    scenarios: Slice
    #: 로그에 적을 구간입니다.
    label: str
    #: 끝난 산출물의 폴더입니다. 이 값이 없으면 끝나지 않은 샤드입니다.
    done: Path | None = None
    #: 계산하던 워커가 실패했을 때 그 산출물 폴더입니다.
    lost: Path | None = None
    #: 두 번째 워커에도 맡겼는지입니다.
    duplicated: bool = False


@dataclass(frozen=True)
class Attempt:
    """워커 하나가 샤드 하나를 계산하는 일입니다."""

    task: Task
    folder: Path
    started: float


class Worker:
    """워커 프로세스 하나의 상태입니다."""

    def __init__(self, index: int, process: subprocess.Popen) -> None:
        self.index = index
        self.process = process
        #: 지금 계산하는 샤드입니다.
        self.current: Attempt | None = None
        #: 끝낸 샤드의 수입니다.
        self.served = 0
        #: 샤드를 더 받을 수 없는지입니다. 프로세스가 끝났거나 풀이 끝낸 워커입니다.
        self.closed = False
        #: 풀이 이 워커를 끝냈을 때 계산하던 샤드의 폴더입니다. 산출물이 완전하지 않아 지웁니다.
        self.discarded: Path | None = None
        #: 마지막으로 받은 누적 기록입니다.
        self.stats: WorkerStats | None = None

    @property
    def idle(self) -> bool:
        return self.current is None and not self.closed

    def send(self, document: Mapping[str, Any]) -> bool:
        """JSON 한 줄을 보냅니다. 프로세스가 이미 끝났으면 거짓입니다."""
        try:
            self.process.stdin.write(json.dumps(document, ensure_ascii=False).encode("utf-8") + b"\n")
            self.process.stdin.flush()
        except OSError:
            return False
        return True

    def describe(self) -> str:
        """`run.log` 에 적을 이 워커의 기록입니다."""
        record = "no record (ended without a reply)" if self.stats is None else self.stats.describe()
        return record if self.discarded is None else f"{record}; killed during a shard"


def straggler_chunks(running: Mapping[int, float], durations: Sequence[float], now: float) -> list[int]:
    """오래 걸리는 샤드의 번호를 오래 걸린 순서로 반환합니다. `running` 은 샤드 번호마다의 시작 시각입니다.

    워커의 첫 샤드에는 엔진을 여는 시간이 들어가므로, 끝난 샤드가 :data:`STRAGGLER_MIN_SAMPLES` 보다 적으면 판정하지
    않습니다.
    """
    if len(durations) < STRAGGLER_MIN_SAMPLES:
        return []
    threshold = STRAGGLER_FACTOR * statistics.median(durations)
    return sorted((index for index, started in running.items() if now - started > threshold), key=running.__getitem__)


class Pool:
    """워커들을 시작하고 샤드를 나누어 줍니다. `with` 블록이 끝나면 워커들도 끝냅니다.

    워커를 시작하는 스레드와 워커의 출력을 읽는 스레드는 할 일을 :attr:`_events` 에 넣기만 합니다. 상태는 :meth:`run` 을
    부른 스레드만 바꿉니다.
    """

    def __init__(self, script: Path, job: Mapping[str, Any], parts_root: Path, journal: Journal) -> None:
        self.script = script
        self.job = job
        self.parts_root = parts_root
        self.journal = journal
        #: 번호 순서의 워커들입니다. 아직 시작하지 않은 워커는 `None` 입니다.
        self.workers: list[Worker | None] = []
        self._events: queue.Queue[Callable[[], None]] = queue.Queue()
        self._executor = ThreadPoolExecutor(SPAWN_CONCURRENCY)
        #: 워커를 시작하는 일들입니다. 번호 순서입니다.
        self._starts: list[Future[Worker]] = []
        self._starting = 0
        self._todo: deque[Task] = deque()
        #: 끝난 샤드마다의 소요 시간(초)입니다.
        self._durations: list[float] = []

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, *_error: object) -> None:
        self._close(stop=kind is not None)

    # ---- 시작과 끝 -------------------------------------------------------------------------------
    def _start(self, index: int) -> Worker:
        """워커를 시작하고 실행 입력을 보냅니다. 워커의 로그(stderr)는 `parts/<번호>/worker.log` 에 적습니다.

        워커는 첫 줄을 실행 입력으로 읽습니다. 그래서 풀은 이 함수가 끝난 뒤에 워커를 :attr:`workers` 에 넣습니다.
        """
        folder = self.parts_root / str(index)
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / "worker.log").open("wb") as log:
            process = start_runner(self.script, "--worker", str(index), stdout=subprocess.PIPE, stderr=log)
        worker = Worker(index, process)
        worker.send({**self.job, "out_dir": str(folder)})
        return worker

    def _on_started(self, start: Future[Worker]) -> None:
        self._starting -= 1
        worker = start.result()  # 시작하지 못했으면 그 예외를 다시 냅니다.
        self.workers[worker.index] = worker
        threading.Thread(target=self._listen, args=(worker,), daemon=True).start()

    def _listen(self, worker: Worker) -> None:
        for line in worker.process.stdout:
            text = line.decode("utf-8", errors="replace").rstrip("\r\n")
            self._events.put(partial(self._on_line, worker, text))
        self._events.put(partial(self._on_exit, worker, worker.process.wait()))

    def _kill(self, worker: Worker, why: str) -> None:
        self.journal.note(f"  killing worker {worker.index}: {why}")
        worker.discarded, worker.current, worker.closed = worker.current.folder, None, True
        worker.process.kill()

    def _close(self, *, stop: bool) -> None:
        """워커들을 끝냅니다.

        샤드를 모두 끝냈으면 stdin 을 닫아 스스로 끝나게 합니다. 실행이 중단되면(`stop`) 계산 중인 샤드를 기다리지 않고
        종료를 요청합니다. 기다리면 이 프로세스가 끝난 뒤에도 워커가 계산을 계속합니다.
        """
        self._executor.shutdown(cancel_futures=True)
        started = [start.result() for start in self._starts if not (start.cancelled() or start.exception())]
        for worker in started:
            if stop:
                worker.process.terminate()
            with suppress(OSError):
                worker.process.stdin.close()
        limit = STOP_SECONDS if stop else EXIT_SECONDS
        deadline = time.perf_counter() + limit
        for worker in started:
            try:
                worker.process.wait(timeout=max(0.0, deadline - time.perf_counter()))
            except subprocess.TimeoutExpired:
                self.journal.note(f"  worker {worker.index} did not end within {limit:.0f}s and is killed")
                worker.process.kill()
                worker.process.wait()
            if worker.discarded is not None:
                # 남겨 두면 `uju merge parts/` 가 같은 구간의 샤드 둘로 읽습니다.
                shutil.rmtree(worker.discarded, ignore_errors=True)

    # ---- 워커가 보낸 것 --------------------------------------------------------------------------
    def _on_line(self, worker: Worker, text: str) -> None:
        reply, attempt = _parse_reply(text), worker.current
        if reply is None or attempt is None:
            # 모델이 출력한 줄이거나, 중단시킨 워커가 끝나기 전에 보낸 결과입니다.
            self.journal.record(f"  worker {worker.index} output: {text}")
            return
        if reply["slice"] != attempt.task.index:
            attempt.task.lost = attempt.folder
            self._kill(
                worker,
                f"the shard number in the reply differs from the one assigned ({reply['slice']!r} != "
                f"{attempt.task.index})",
            )
            return
        worker.stats = WorkerStats(**reply["worker"])
        elapsed = time.perf_counter() - attempt.started
        self._durations.append(elapsed)
        failed = f", {reply['failed']} failed policies" if reply["failed"] else ""
        self.journal.record(f"  shard {attempt.task.index} done: worker {worker.index}, {elapsed:.1f}s{failed}")
        self._finish(worker, attempt)

    def _on_exit(self, worker: Worker, code: int) -> None:
        attempt, worker.current, worker.closed = worker.current, None, True
        finished = counted(worker.served, "shard")
        if worker.discarded is not None:
            self.journal.record(f"  worker {worker.index} ended (killed), {finished} finished")
        elif attempt is None and code in (0, EXIT_PARTIAL):
            self.journal.record(f"  worker {worker.index} ended, {finished} finished")
        elif attempt is None:
            self.journal.note(
                f"  worker {worker.index} ended with code {code}; it held no shard, and the {finished} it finished "
                "are valid"
            )
            self._show_tail(worker)
        elif (attempt.folder / MANIFEST_FILENAME).is_file():
            # 샤드 기록은 산출물을 모두 쓴 뒤에 씁니다. 결과를 보내지 못하고 끝났어도 이 샤드는 완전합니다.
            self.journal.note(
                f"  worker {worker.index} ended (code {code}); shard {attempt.task.index} has a record and counts as "
                "done"
            )
            self._finish(worker, attempt)
        else:
            attempt.task.lost = attempt.folder
            self.journal.note(
                f"  worker {worker.index} failed (code {code}); it died holding shard {attempt.task.index} "
                f"{attempt.task.label}"
            )
            self._show_tail(worker)

    def _finish(self, worker: Worker, attempt: Attempt) -> None:
        """샤드를 끝난 것으로 적고, 같은 샤드를 계산하는 다른 워커를 끝냅니다."""
        task = attempt.task
        worker.current, worker.served, task.done = None, worker.served + 1, attempt.folder
        for other in self._ready():
            if other.current is not None and other.current.task is task:
                self._kill(other, f"shard {task.index} finished first on worker {worker.index} (the duplicate)")

    def _show_tail(self, worker: Worker) -> None:
        output = (self.parts_root / str(worker.index) / "worker.log").read_bytes()
        self.journal.note(f"--- end of worker {worker.index} output ---")
        self.journal.note(output[-800:].decode("utf-8", errors="replace"))

    # ---- 샤드 나누기 -----------------------------------------------------------------------------
    def _ready(self) -> list[Worker]:
        """앞 번호가 모두 뜬 워커들입니다. 번호 순서로 샤드를 주면 실행마다 같은 워커가 같은 첫 샤드를 받습니다."""
        return list(takewhile(lambda worker: worker is not None, self.workers))

    def _assign(self, worker: Worker, task: Task) -> bool:
        """샤드를 워커에 맡깁니다. 산출물은 `parts/<워커>/<샤드>` 에 씁니다. 워커가 이미 끝났으면 거짓입니다."""
        folder = self.parts_root / str(worker.index) / str(task.index)
        folder.mkdir(parents=True, exist_ok=True)
        request = {
            "slice": task.index,
            "policies": task.policies,
            "scenarios": task.scenarios,
            "out_dir": str(folder),
        }
        if not worker.send(request):
            worker.closed = True
            return False
        worker.current = Attempt(task, folder, time.perf_counter())
        self.journal.record(f"  shard {task.index} {task.label} → worker {worker.index}")
        return True

    def _dispatch(self) -> None:
        """쉬는 워커에 남은 샤드를 줍니다. 남은 샤드가 없으면 오래 걸리는 샤드를 줍니다."""
        ready = self._ready()
        idle = deque(worker for worker in ready if worker.idle)
        while idle and self._todo:
            if self._assign(idle.popleft(), self._todo[0]):
                self._todo.popleft()
        if self._todo or not idle:
            return
        now = time.perf_counter()
        running = {
            worker.current.task.index: worker
            for worker in ready
            if worker.current is not None and not worker.current.task.duplicated
        }
        starts = {index: worker.current.started for index, worker in running.items()}
        for index, spare in zip(straggler_chunks(starts, self._durations, now), idle, strict=False):
            owner = running[index]
            self.journal.note(
                f"  shard {index} may be straggling: {now - starts[index]:.0f}s on worker {owner.index} "
                f"(median of finished shards {statistics.median(self._durations):.0f}s) → also given to worker "
                f"{spare.index}"
            )
            owner.current.task.duplicated = True
            self._assign(spare, owner.current.task)

    def _finished(self) -> bool:
        """계산 중인 샤드가 없고, 남은 샤드가 없거나 받을 워커가 없으면 참입니다."""
        if self._starting or any(worker.current is not None for worker in self._ready()):
            return False
        return not self._todo or not any(worker.idle for worker in self._ready())

    def run(self, tasks: Sequence[Task], count: int) -> None:
        """워커 `count` 개로 샤드를 계산합니다. 끝나지 못한 샤드는 :attr:`Task.done` 이 `None` 입니다.

        워커가 모두 준비되기를 기다리지 않고 먼저 준비된 워커부터 샤드를 줍니다. 워커를 시작하지 못하면 그 예외를
        냅니다.
        """
        self.workers = [None] * count
        self._starting = count
        self._todo.extend(tasks)
        for index in range(count):
            start = self._executor.submit(self._start, index)
            start.add_done_callback(lambda start: self._events.put(partial(self._on_started, start)))
            self._starts.append(start)
        started = reported_at = time.perf_counter()
        reported = 0
        while not self._finished():
            # 1초마다 깨어나 오래 걸리는 샤드가 있는지 봅니다.
            with suppress(queue.Empty):
                self._events.get(timeout=1.0)()
            self._dispatch()
            now, done = time.perf_counter(), sum(task.done is not None for task in tasks)
            if done != reported and now - reported_at >= PROGRESS_INTERVAL:
                active = sum(not worker.closed for worker in self._ready())
                self.journal.narrate(
                    f"  progress: {done}/{len(tasks)} shards done, {active} workers active, {now - started:.0f}s"
                )
                reported, reported_at = done, now


def _parse_reply(text: str) -> dict[str, Any] | None:
    """워커의 결과 한 줄을 읽습니다. 결과가 아닌 줄이면 `None` 입니다."""
    try:
        reply = json.loads(text)
    except ValueError:
        return None
    return reply if isinstance(reply, dict) and "slice" in reply else None
