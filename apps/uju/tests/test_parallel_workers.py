"""`uju run --jobs` 의 병렬 실행이 샤드를 나누고 합치고 실패를 다루는 것을 검사합니다.

워커는 가짜 `main.py` 입니다. 실행 입력을 stdin 의 첫 줄로, 샤드를 그 뒤 줄로 받아 산출물과 샤드 기록을 쓰고 stdout 에
결과를 JSON 한 줄로 보냅니다. 부모는 실제 프로세스와 파이프로 이 워커를 다룹니다. 계약의 값은 그 계약의 번호라 합친
결과를 미리 알 수 있습니다.

워커가 느려지거나 끝나거나 실패하는 것은 실행 입력의 `stub` 항목으로 정합니다. 실제 `main.py` 가 같은 기록을 남기는지는
`test_run_jobs_worker_record.py` 가 검사합니다.
"""

from __future__ import annotations

import re
import threading
import time
from argparse import Namespace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from uju import config as uju_config
from uju.cli import merge_cmd
from uju.cli import output as cli_output
from uju.run import launch, pool
from uju.run.manifest import EXIT_PARTIAL, MANIFEST_FILENAME, read_manifest
from uju.run.parallel import WORKER_LOGS_DIRNAME, clear_worker_logs, run_parallel
from uju.run.pool import Worker
from uju.run.workers import WorkerStats

STEM = "P"
SCENARIOS = 2
MONTHS = 3
RUN_ID = 7

STUB_SOURCE = '''
import json
import os
import sys
import time
from dataclasses import asdict
from pathlib import Path

import numpy as np
import pandas as pd

from uju.run.manifest import EXIT_PARTIAL, FailedPolicy, Manifest
from uju.run.slices import plan_shares, policy_files, policy_row_counts
from uju.run.workers import WorkerStats


def write_shard(job, request, record):
    """샤드 하나의 산출물과 기록을 쓰고 실패한 계약의 수를 반환합니다. 집계의 값은 성공한 계약의 수입니다."""
    scenarios, months, run_id = job["num_scenarios"], job["projection_months"], job["run_ids"][0]
    folder = Path(request["out_dir"])
    (folder / str(run_id)).mkdir(parents=True, exist_ok=True)
    shares = plan_shares(policy_row_counts(policy_files(job["policy_dir"])), request["policies"])
    failed = []
    for share in shares:
        ids = np.arange(share.start, share.stop, dtype=np.float64)
        lost = np.isin(ids, job["stub"].get("fail_policies", []))
        failed += [
            FailedPolicy(int(pid), share.stem, "KeyError: x", "table 'T'", run_id, tuple(request["scenarios"]))
            for pid in ids[lost]
        ]
        good = float((~lost).sum())
        outputs = {
            "by_policy": np.where(lost, np.nan, ids),
            "by_scenario": np.full(scenarios, good),
            "by_month": np.full(months, good),
        }
        for kind, values in outputs.items():
            pd.DataFrame({"V": values}).to_parquet(folder / str(run_id) / f"{share.stem}.{kind}.parquet")
    Manifest(
        num_scenarios=scenarios,
        projection_months=months,
        run_ids=(run_id,),
        policies=tuple(request["policies"]),
        scenarios=tuple(request["scenarios"]),
        files=shares,
        build_digest="abc",
        failed=tuple(failed),
        worker=record,
    ).write(folder)
    return len(failed)


worker = int(sys.argv[sys.argv.index("--worker") + 1])
job = json.loads(sys.stdin.readline())
stub = job["stub"]
log = (Path(job["out_dir"]) / "run.log").open("w", encoding="utf-8")
done, first = 0, None
for line in sys.stdin:
    request = json.loads(line)
    index, (start, stop) = request["slice"], request["policies"]
    time.sleep(stub.get("slow", {}).get(str(worker), 0))
    if stub.get("straggle") == index:
        # 처음 맡은 워커만 오래 걸립니다. 같은 샤드를 두 번째로 받은 워커는 표시 파일을 보고 바로 계산합니다.
        marker = Path(job["policy_dir"]) / "straggled"
        if not marker.exists():
            marker.touch()
            time.sleep(20)
    if stub.get("die") == index:
        print("stub worker dies on shard %d" % index, file=sys.stderr, flush=True)
        os._exit(1)
    if stub.get("noise"):
        print("stray line on stdout that is not a reply", flush=True)
    first = start if first is None else first
    done += stop - start
    for policy in range(start, stop):
        print("policy_id=%d done, elapsed=0.500s" % policy, file=log, flush=True)
    # 1번 워커는 CPU 를 거의 받지 못한 기록을 냅니다.
    record = WorkerStats(
        host="NODE%d" % worker,
        pid=1000 + worker,
        wall_seconds=70.0 if worker else 10.0,
        cpu_seconds=9.0,
        policies_done=done,
        first_policy_seconds=4.0,
        median_policy_seconds=0.5,
        max_policy_seconds=4.0,
        max_policy_id=first,
    )
    failed = write_shard(job, request, record)
    print(json.dumps({"slice": index, "failed": failed, "worker": asdict(record)}), flush=True)
'''


@pytest.fixture()
def work(tmp_path):
    """작업 폴더입니다. 워커는 이 폴더에서 실행됩니다."""
    (tmp_path / "uju.toml").write_text("[run]\n", encoding="utf-8")
    (tmp_path / "main.py").write_text(STUB_SOURCE, encoding="utf-8")
    (tmp_path / "policies").mkdir()
    uju_config.set_config_path(tmp_path / "uju.toml")
    return tmp_path


def _run(
    work: Path,
    rows: int,
    workers: int = 2,
    *,
    chunk_size: int = 2,
    keep_parts: bool = False,
    scenarios: tuple[int, int] = (0, SCENARIOS),
    **stub: object,
) -> int:
    """계약 `rows` 개를 병렬로 계산하고 종료 코드를 반환합니다."""
    pd.DataFrame({"X": np.zeros(rows)}).to_parquet(work / "policies" / f"{STEM}.parquet")
    job = {
        "projection_months": MONTHS,
        "num_scenarios": SCENARIOS,
        "run_ids": [RUN_ID],
        "policy_dir": str(work / "policies"),
        "out_dir": str(work / "out"),
        "policies": (0, rows),
        "scenarios": scenarios,
        "stub": stub,
    }
    code = run_parallel(
        work / "main.py",
        workers,
        job,
        keep_parts=keep_parts,
        chunk_size=chunk_size,
        narrate=cli_output.narrate,
        rerun=("uv", "run", "uju", "-C", str(work), "run"),
    )
    assert code is not None, "나누지 않았습니다"
    return code


def _output(out: Path, kind: str) -> np.ndarray:
    return pd.read_parquet(out / str(RUN_ID) / f"{STEM}.{kind}.parquet")["V"].to_numpy()


def _log(work: Path) -> str:
    return (work / "out" / "run.log").read_text(encoding="utf-8")


def _served(log: str) -> list[int]:
    """워커마다 끝낸 샤드의 수입니다."""
    return [int(count) for count in re.findall(r"^  worker \d+: (\d+) shards?, ", log, flags=re.MULTILINE)]


def _shards_under(root: Path) -> list[Path]:
    return sorted(path.parent for path in root.rglob(MANIFEST_FILENAME))


# =============================================================================
# 샤드 나누기
# =============================================================================
def test_slices_flow_to_free_workers_and_merge_to_the_whole(work) -> None:
    """느린 워커는 샤드를 적게 받고, 합친 결과는 전체를 한 번에 계산한 것과 같습니다."""
    assert _run(work, rows=24, workers=3, slow={"2": 0.4}) == 0

    out = work / "out"
    merged = read_manifest(out)
    assert merged.whole and merged.failed == ()
    assert merged.worker is None, "합친 산출물은 프로세스 하나의 결과가 아닙니다"
    assert np.array_equal(_output(out, "by_policy"), np.arange(24.0))
    assert np.array_equal(_output(out, "by_scenario"), np.full(SCENARIOS, 24.0))
    assert not (out / "parts").exists()
    served = _served(_log(work))
    assert sum(served) == 12
    assert served[2] < max(served[0], served[1])


def test_stray_stdout_lines_do_not_break_the_protocol(work) -> None:
    """결과가 아닌 stdout 의 줄은 `run.log` 에 적고 넘어갑니다."""
    assert _run(work, rows=6, noise=True) == 0
    assert "stray line on stdout" in _log(work)


def test_partial_slices_merge_and_exit_with_the_partial_code(work) -> None:
    """실패한 계약이 있어도 합치고, 그 목록을 합친 기록에 적고, 부분 성공의 코드로 끝납니다."""
    assert _run(work, rows=6, fail_policies=[4]) == EXIT_PARTIAL

    merged = read_manifest(work / "out")
    assert merged.whole
    assert [(item.policy_id, item.detail) for item in merged.failed] == [(4, "table 'T'")]
    values = _output(work / "out", "by_policy")
    assert np.isnan(values[4]) and values[3] == 3.0


def test_kept_parts_merge_again_from_the_parts_root(work) -> None:
    """`--keep-parts` 로 남긴 `parts/` 를 `uju merge` 에 그대로 줄 수 있습니다."""
    assert _run(work, rows=10, chunk_size=3, keep_parts=True) == 0

    parts = work / "out" / "parts"
    assert len(_shards_under(parts)) == 4
    again = work / "again"
    assert merge_cmd.run(Namespace(inputs=[str(parts)], out=str(again), policies=None, scenarios=None, json=False)) == 0
    assert np.array_equal(_output(again, "by_policy"), _output(work / "out", "by_policy"))
    assert read_manifest(again).whole


# =============================================================================
# 워커의 시작
# =============================================================================
def _slow_popen(monkeypatch, delays: dict[str, float]) -> dict[str, int]:
    """워커 번호마다 시작에 걸리는 시간을 정하고, 동시에 시작하는 워커의 최대 수를 셉니다."""
    real = launch.subprocess.Popen
    lock = threading.Lock()
    seen = {"active": 0, "peak": 0}

    def popen(args, **kwargs):
        with lock:
            seen["active"] += 1
            seen["peak"] = max(seen["peak"], seen["active"])
        try:
            time.sleep(delays.get(args[args.index("--worker") + 1], 0.0))
            return real(args, **kwargs)
        finally:
            with lock:
                seen["active"] -= 1

    monkeypatch.setattr(launch.subprocess, "Popen", popen)
    return seen


def test_slices_go_to_the_first_worker_while_the_others_are_still_spawning(work, monkeypatch) -> None:
    """먼저 뜬 워커는 다른 워커가 뜨기를 기다리지 않고 샤드를 받습니다."""
    _slow_popen(monkeypatch, {"1": 8.0})

    assert _run(work, rows=6, chunk_size=1) == 0

    assert np.array_equal(_output(work / "out", "by_policy"), np.arange(6.0))
    log = _log(work)
    assert _served(log) == [6, 0]
    assert "may be straggling" not in log and "kill" not in log


def test_workers_spawn_together(work, monkeypatch) -> None:
    seen = _slow_popen(monkeypatch, {str(index): 0.5 for index in range(4)})

    assert _run(work, rows=8, workers=4) == 0
    assert seen["peak"] > 1


def test_a_worker_reads_the_run_inputs_before_its_first_shard(work, monkeypatch) -> None:
    """실행 입력을 보내는 데 오래 걸리는 워커에는 그동안 샤드를 보내지 않습니다."""
    send = Worker.send

    def slow_send(self: Worker, document) -> bool:
        if self.index == 1 and "stub" in document:
            time.sleep(1.0)
        return send(self, document)

    monkeypatch.setattr(Worker, "send", slow_send)

    assert _run(work, rows=12, chunk_size=1, slow={"0": 0.3}) == 0
    assert _served(_log(work))[1] > 0


def test_a_failed_spawn_stops_the_run_and_closes_the_workers_already_up(work, monkeypatch) -> None:
    """워커 하나를 시작하지 못하면 그 오류를 내고, 이미 시작한 워커를 끝냅니다."""
    real = launch.subprocess.Popen
    started = []

    def popen(args, **kwargs):
        if args[args.index("--worker") + 1] == "1":
            raise OSError("cannot spawn")
        started.append(real(args, **kwargs))
        return started[-1]

    monkeypatch.setattr(launch.subprocess, "Popen", popen)

    with pytest.raises(OSError, match="cannot spawn"):
        _run(work, rows=6, chunk_size=1)
    assert started and all(process.poll() is not None for process in started)


# =============================================================================
# 오래 걸리는 샤드
# =============================================================================
def test_straggler_is_duplicated_and_the_first_finisher_wins(work, monkeypatch) -> None:
    """마지막 샤드가 오래 걸리면 쉬는 워커에도 맡기고, 먼저 끝난 쪽의 산출물만 남깁니다."""
    monkeypatch.setattr(pool, "PROGRESS_INTERVAL", 0.0)

    assert _run(work, rows=8, chunk_size=1, keep_parts=True, straggle=7) == 0

    assert np.array_equal(_output(work / "out", "by_policy"), np.arange(8.0))
    log = _log(work)
    assert "shard 7 may be straggling" in log
    assert "killing worker" in log and "; killed during a shard" in log
    shards = _shards_under(work / "out" / "parts")
    assert sorted(folder.name for folder in shards) == [str(index) for index in range(8)]


# =============================================================================
# 끝난 워커
# =============================================================================
def test_a_dead_worker_loses_only_its_slice(work, capsys) -> None:
    """워커가 비정상으로 끝나면 그 샤드만 없습니다. 병합하지 않고, 그 샤드를 다시 계산해 병합하는 명령을 적습니다."""
    assert _run(work, rows=12, die=3) == 1

    out = work / "out"
    assert not (out / MANIFEST_FILENAME).exists()
    assert len(_shards_under(out / "parts")) == 5
    assert not (out / WORKER_LOGS_DIRNAME).exists()
    text = capsys.readouterr().out
    assert "it died holding shard 3 6:8" in text
    assert "stub worker dies on shard 3" in text, "죽은 워커의 stderr 를 보여 줍니다"
    assert "1 shard was lost" in text
    rerun = rf"  uv run uju -C {re.escape(str(work))} run --policies 6:8 --scenarios 0:2 --out (\S+)\n"
    folder = Path(re.search(rerun, text).group(1))
    assert folder.parent.parent == out / "parts" and folder.name == "3"
    assert f"  uv run uju merge {out / 'parts'} --out {out} --policies 0:12 --scenarios 0:2\n" in text


def test_the_rerun_command_keeps_the_axis_that_was_not_split(work, capsys) -> None:
    """나누지 않은 축의 구간도 명령에 넣습니다. 빠지면 시나리오 전체를 계산한 샤드를 `uju merge` 가 받지 않습니다."""
    assert _run(work, rows=12, scenarios=(0, 1), die=3) == 1

    text = capsys.readouterr().out
    assert "run --policies 6:8 --scenarios 0:1 --out " in text
    assert "--policies 0:12 --scenarios 0:1\n" in text


def test_a_rerun_that_loses_a_slice_leaves_no_record_of_the_last_run(work) -> None:
    """같은 폴더에 다시 실행하면 계산하기 전에 이전 실행의 기록을 지웁니다."""
    assert _run(work, rows=12) == 0
    assert (work / "out" / MANIFEST_FILENAME).is_file()

    assert _run(work, rows=12, die=3) == 1
    assert not (work / "out" / MANIFEST_FILENAME).exists()
    assert "Removed the last shard record" in _log(work)


# =============================================================================
# 워커의 로그와 기록
# =============================================================================
def test_worker_logs_survive_the_merge_after_parts_are_removed(work) -> None:
    """계약마다의 로그는 `parts/` 를 지운 뒤에도 `worker-logs/<워커>.log` 에 남습니다."""
    logs = work / "out" / WORKER_LOGS_DIRNAME
    logs.mkdir(parents=True)
    (logs / "7.log").write_text("the last run\n", encoding="utf-8")

    assert _run(work, rows=6, chunk_size=3) == 0

    assert not (work / "out" / "parts").exists()
    assert sorted(path.name for path in logs.iterdir()) == ["0.log", "1.log"], "이전 실행의 로그는 지웁니다"
    lines = (logs / "0.log").read_text(encoding="utf-8") + (logs / "1.log").read_text(encoding="utf-8")
    assert [f"policy_id={index} done" in lines for index in range(6)] == [True] * 6


def test_the_parent_log_carries_each_workers_record_from_its_last_reply(work) -> None:
    """워커마다의 경과 시간, CPU 시간, 오래 걸린 계약을 `run.log` 에 한 줄로 적습니다."""
    assert _run(work, rows=6, chunk_size=3, slow={"0": 0.5, "1": 0.5}) == 0

    log = _log(work)
    assert "  worker 0: 1 shard, wall 10.0s, CPU 9.0s (CPU/wall 0.90), first policy 4.0s" in log
    assert "  worker 1: 1 shard, wall 70.0s, CPU 9.0s (CPU/wall 0.13), first policy 4.0s" in log
    assert "slowest policy 4.0s (policy_id=0), median 0.500s, policies 3, host=NODE0 pid=1000" in log
    assert f"Worker logs kept: {work / 'out' / WORKER_LOGS_DIRNAME} (2 files" in log


def test_keep_parts_copies_the_logs_so_the_parts_stay_whole(work) -> None:
    assert _run(work, rows=6, chunk_size=3, keep_parts=True, slow={"0": 0.5, "1": 0.5}) == 0

    out = work / "out"
    for worker in ("0", "1"):
        assert (out / WORKER_LOGS_DIRNAME / f"{worker}.log").read_bytes() == (
            out / "parts" / worker / "run.log"
        ).read_bytes()
    assert read_manifest(out / "parts" / "1" / "1").worker.host == "NODE1"


def test_clear_worker_logs_refuses_foreign_entries(tmp_path) -> None:
    """`<번호>.log` 가 아닌 파일이 있으면 지우지 않고 오류를 냅니다."""
    logs = tmp_path / WORKER_LOGS_DIRNAME
    logs.mkdir()
    (logs / "notes.txt").write_text("!", encoding="utf-8")

    with pytest.raises(ValueError, match="an entry this command did not create"):
        clear_worker_logs(logs)
    assert (logs / "notes.txt").exists()
    clear_worker_logs(tmp_path / "missing")


def test_a_worker_describes_its_record_or_why_there_is_none(tmp_path) -> None:
    worker = Worker(0, None)
    assert worker.describe() == "no record (ended without a reply)"
    worker.discarded = tmp_path
    assert worker.describe() == "no record (ended without a reply); killed during a shard"

    worker.stats = WorkerStats("N", 7, 20.0, 5.0, 4, 1.0, 0.5, 1.0, 3)
    assert worker.describe() == f"{worker.stats.describe()}; killed during a shard"
    worker.discarded = None
    assert worker.describe() == worker.stats.describe()
