"""산출물을 쓰기 전에 이전 실행의 기록(`shard.json`)을 지우는지 확인합니다.

기록은 산출물을 모두 쓴 뒤에 씁니다. 같은 폴더에 다시 실행하다 중간에 끝나면 새 parquet 과 이전 parquet 이 섞입니다.
이전 기록이 남아 있으면 그 폴더가 완성된 샤드로 읽힙니다.

- (a) 계산하다 끝난 실행의 폴더에는 기록이 없습니다.
- (b) 입력을 확인하다 중단한 실행은 이전 기록을 지우지 않습니다.
- (c) 재시도(`policy_rows`)는 고칠 폴더의 기록을 지우지 않습니다.
- (d) 끝까지 실행하면 새 기록을 씁니다.

`uju merge --out` 도 같습니다. `uju run --jobs` 의 부모는 `test_parallel_workers.py` 가 확인합니다.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from argparse import Namespace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from modelfolder import write_work_folder

from uju.cli import merge_cmd
from uju.run.manifest import MANIFEST_FILENAME, Manifest, clear_manifest, read_manifest
from uju.run.slices import Slice, plan_shares


# =============================================================================
# 도우미
# =============================================================================
def test_clear_manifest_removes_only_the_record(tmp_path) -> None:
    (tmp_path / MANIFEST_FILENAME).write_text("{}", encoding="utf-8")
    (tmp_path / "run.log").write_text("x", encoding="utf-8")

    assert clear_manifest(tmp_path) is True
    assert not (tmp_path / MANIFEST_FILENAME).exists()
    assert (tmp_path / "run.log").is_file()
    assert clear_manifest(tmp_path) is False  # 없으면 할 일이 없습니다
    assert clear_manifest(tmp_path / "missing") is False


# =============================================================================
# uju merge --out
# =============================================================================
STEM = "P"
ROWS = 6
SCENARIOS = 2
MONTHS = 3
RUN_ID = 7


def _write_part(out_dir: Path, policies: Slice) -> None:
    """샤드의 산출물을 씁니다. by_policy 는 샤드의 크기, by_scenario 와 by_month 는 전체의 크기이고, 기록도 있습니다."""
    target = out_dir / str(RUN_ID)
    target.mkdir(parents=True, exist_ok=True)
    count = float(policies[1] - policies[0])
    pd.DataFrame({"V": np.arange(policies[0], policies[1], dtype=np.float64)}).to_parquet(
        target / f"{STEM}.by_policy.parquet"
    )
    pd.DataFrame({"V": np.full(SCENARIOS, count)}).to_parquet(target / f"{STEM}.by_scenario.parquet")
    pd.DataFrame({"V": np.full(MONTHS, count)}).to_parquet(target / f"{STEM}.by_month.parquet")
    Manifest(
        num_scenarios=SCENARIOS,
        projection_months=MONTHS,
        run_ids=(RUN_ID,),
        policies=policies,
        scenarios=(0, SCENARIOS),
        files=plan_shares([(STEM, ROWS)], policies),
        build_digest="abc",
    ).write(out_dir)


def _merge(tmp_path: Path, *names: str) -> int:
    inputs = [str(tmp_path / name) for name in names]
    return merge_cmd.run(Namespace(inputs=inputs, out=str(tmp_path / "all"), policies=None, scenarios=None, json=False))


def test_merge_that_stops_at_planning_leaves_the_last_result(tmp_path) -> None:
    _write_part(tmp_path / "all", (0, ROWS))  # 지난 병합의 결과
    before = (tmp_path / "all" / MANIFEST_FILENAME).read_bytes()
    _write_part(tmp_path / "a", (0, 3))
    _write_part(tmp_path / "b", (2, ROWS))  # 겹칩니다

    with pytest.raises(ValueError):
        _merge(tmp_path, "a", "b")

    assert (tmp_path / "all" / MANIFEST_FILENAME).read_bytes() == before


def test_merge_that_dies_while_writing_leaves_no_record(tmp_path) -> None:
    _write_part(tmp_path / "all", (0, ROWS))
    _write_part(tmp_path / "a", (0, 3))
    _write_part(tmp_path / "b", (3, ROWS))
    (tmp_path / "b" / str(RUN_ID) / f"{STEM}.by_month.parquet").unlink()  # 합치다 중단합니다

    with pytest.raises(FileNotFoundError, match="An output of a shard is missing"):
        _merge(tmp_path, "a", "b")

    assert not (tmp_path / "all" / MANIFEST_FILENAME).exists()
    with pytest.raises(ValueError, match="Shard record not found"):
        read_manifest(tmp_path / "all")


def test_merge_that_finishes_writes_a_new_record(tmp_path) -> None:
    _write_part(tmp_path / "all", (0, 3))  # 이전 병합은 앞의 절반뿐입니다
    _write_part(tmp_path / "a", (0, 3))
    _write_part(tmp_path / "b", (3, ROWS))

    assert _merge(tmp_path, "a", "b") == 0

    assert read_manifest(tmp_path / "all").policies == (0, ROWS)


# =============================================================================
# 빌드한 모델을 같은 산출물 폴더에 다시 실행하기
# =============================================================================
MODEL_SOURCE = """from uju import Uju


class Model(Uju):
    @property
    def key(self) -> int:
        return self.policy_field("KEY", default=0)

    @property
    def rate(self) -> float:
        return self.table_lookup("RATES", self.key, "RATE")

    def out(self, t: int) -> float:
        return self.rate * 100.0 + t
"""


@pytest.fixture()
def work(tmp_path):
    """계약 파일이 둘(A, B)인 작업 폴더입니다. 파일 이름 순서로 A 를 먼저 쓰고 B 를 씁니다."""
    rates = pd.DataFrame({"KEY": [1, 2, 3], "RATE": [0.1, 0.2, 0.3]}).set_index("KEY")
    return write_work_folder(
        tmp_path,
        MODEL_SOURCE,
        vars={"out": [0]},
        policies={"A": {"KEY": [1, 2]}, "B": {"KEY": [3]}},
        tables={"RATES": rates},
        num_scenarios=2,
    )


def _block_output(out: Path, stem: str) -> Path:
    """by_policy 의 경로에 폴더를 만듭니다. 계산을 마친 프로세스가 산출물을 쓰다 실패합니다."""
    blocker = out / "1" / f"{stem}.by_policy.parquet"
    blocker.unlink(missing_ok=True)  # 지난 실행이 쓴 산출물 경로입니다
    blocker.mkdir(parents=True)
    return blocker


def _launch_runner(root: Path, job: dict) -> subprocess.CompletedProcess:
    """생성한 `main.py` 를 `uju run` 처럼 실행합니다. 실행 입력을 stdin 으로 넘기고 작업 폴더를 cwd 로 합니다."""
    return subprocess.run(
        [sys.executable, str(root / "build" / "main.py")],
        input=json.dumps(job),
        capture_output=True,
        encoding="utf-8",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        cwd=root,
        timeout=900,
        check=False,
    )


@pytest.mark.slow
def test_a_rerun_that_dies_leaves_no_record_but_a_stopped_one_keeps_the_last(work) -> None:
    """기록은 산출물을 쓰다 끝난 실행에서만 없어집니다. 그 폴더는 `uju merge` 가 거절합니다."""
    root = work.root
    out = root / "out"
    record = out / MANIFEST_FILENAME
    build = ("--build-dir", str(root / "build"))
    work.uju("build")

    # (d) 끝까지 실행하면 전체 계약의 기록이 있습니다.
    work.uju("run", *build)
    assert read_manifest(out).whole
    before = record.read_bytes()

    # (b) 모델이 읽는 표가 없어 실행 전 점검이 중단합니다.
    (root / "tables" / "RATES.parquet").rename(root / "RATES.parquet")
    stopped = work.uju("run", *build, code=1)
    (root / "RATES.parquet").rename(root / "tables" / "RATES.parquet")
    assert "[failed]" in stopped.stderr, stopped.stderr
    assert record.read_bytes() == before

    # (b) 계약 구간이 전체 계약의 밖이어서 `main.py` 가 중단합니다.
    outside = work.uju("run", *build, "--policies", "100:", code=1)
    assert "outside the total size" in outside.stdout + outside.stderr
    assert record.read_bytes() == before

    # (c) 재시도가 산출물을 쓰다 실패해도 기록이 남습니다.
    blocker = _block_output(out, "B")
    job = {
        "valuation_year": 2026,
        "valuation_month": 1,
        "projection_months": 12,
        "num_scenarios": 2,
        "run_ids": [1],
        "policy_dir": str(root / "policies"),
        "table_dirs": [str(root / "tables")],
        "out_dir": str(out),
        "policy_rows": {"B": [0]},
    }
    retried = _launch_runner(root, job)
    assert retried.returncode == 1, retried.stdout + retried.stderr
    assert record.read_bytes() == before
    shutil.rmtree(blocker)

    # (a) 다시 실행한 프로세스가 A 를 쓴 뒤 B 를 쓰다 실패합니다.
    _block_output(out, "B")
    work.uju("run", *build, code=1)
    assert (out / "1" / "A.by_policy.parquet").is_file()
    assert not record.exists()
    merged = work.uju("merge", str(out), "--out", str(root / "merged"), code=1)
    assert "Shard record not found" in merged.stdout + merged.stderr
