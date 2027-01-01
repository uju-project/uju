"""작은 모델을 빌드하고 `uju run --jobs 2` 로 실행해, 생성한 `main.py --worker` 가 워커의 기록을 남기는지 확인합니다.

기록은 샤드 기록의 `worker`(호스트, PID, 실제 시간, CPU 시간, 계약별 시간)와 `worker-logs/<워커>.log` 입니다. 부모
프로세스의 동작은 `test_worker_logs.py` 가 확인합니다. 빌드와 실행은 별도 프로세스입니다.
"""

from __future__ import annotations

import os
import platform

import pytest
from modelfolder import write_work_folder

from uju.run.manifest import read_manifest
from uju.run.parallel import WORKER_LOGS_DIRNAME

MODEL_SOURCE = """from uju import Uju


class Model(Uju):
    @property
    def seed(self) -> float:
        return self.policy_field("SEED", default=0.0)

    def out(self, t: int) -> float:
        return self.seed * 2.0 + t
"""


@pytest.mark.slow
def test_a_parallel_run_records_each_worker_and_keeps_its_log(tmp_path) -> None:
    """워커 둘이 계약 둘씩 샤드 둘을 실행합니다. 샤드 기록의 `worker` 가 워커마다 다르고, 로그는 병합 뒤에도 남습니다.

    처음에는 워커 순서로 배정하므로 샤드 폴더가 `parts/0/0` 과 `parts/1/1` 로 정해집니다.
    """
    work = write_work_folder(
        tmp_path, MODEL_SOURCE, vars={"out": [0]}, policies={"P": {"SEED": [0.5, 1.5, 2.5, 3.5]}}, num_scenarios=2
    )
    out = tmp_path / "out"
    parallel = ("run", "--jobs", "2", "--chunk-size", "2")

    work.uju(*parallel, "--keep-parts")

    # 샤드 기록에 워커의 정체와 시간이 있습니다.
    for index, policies in ((0, (0, 2)), (1, (2, 4))):
        manifest = read_manifest(out / "parts" / str(index) / str(index))
        assert manifest.policies == policies
        stats = manifest.worker
        assert stats is not None
        assert stats.host == platform.node()
        assert stats.pid > 0 and stats.pid != os.getpid()
        assert stats.policies_done == 2
        assert stats.wall_seconds > 0.0 and stats.cpu_seconds > 0.0
        # 계약 시간 셋의 관계는 어느 계약이 느렸는지와 상관없이 성립합니다. 부하가 걸리면 두 번째 계약이 첫
        # 계약보다 느릴 수 있으므로 어느 계약이 최대인지는 고정하지 않습니다.
        # 계약이 둘이라 중앙값은 두 시간의 평균이고, 두 번째 계약의 시간은 중앙값의 두 배에서 첫 계약을 뺀 값입니다.
        first, median, slowest = stats.first_policy_seconds, stats.median_policy_seconds, stats.max_policy_seconds
        second = 2.0 * median - first
        assert first > 0.0 and second > 0.0
        assert slowest == pytest.approx(max(first, second))
        assert slowest >= median
        # 최대 계약 번호는 최대 시간을 기록한 계약입니다. 시간이 같으면 먼저 끝난 계약입니다.
        assert stats.max_policy_id in range(*policies)
        if stats.max_policy_id == policies[0]:
            assert slowest == first
        else:
            assert slowest > first
    # 워커 자신의 로그에도 같은 한 줄이 있습니다.
    assert "worker record: wall" in (out / "parts" / "0" / "run.log").read_text(encoding="utf-8")

    # 부모의 `run.log` 에 워커마다 한 줄이 있고, CPU 시간과 실제 시간의 비가 있습니다.
    text = (out / "run.log").read_text(encoding="utf-8")
    assert "worker 0: 1 shard, wall " in text
    assert "worker 1: 1 shard, wall " in text
    assert text.count("CPU/wall") == 2 and f"host={platform.node()}" in text

    # `--keep-parts` 이므로 로그를 복사한 뒤에도 워커 폴더가 남습니다.
    logs = out / WORKER_LOGS_DIRNAME
    assert sorted(path.name for path in logs.iterdir()) == ["0.log", "1.log"]
    for index, policies in ((0, (0, 2)), (1, (2, 4))):
        log = (logs / f"{index}.log").read_text(encoding="utf-8")
        assert all(f"policy_id={pid} ({pid - policies[0] + 1}/2) done, elapsed=" in log for pid in range(*policies))
    assert (out / "parts" / "1" / "run.log").is_file()
    # 합친 기록은 여전히 읽히고 워커 기록은 없습니다.
    merged = read_manifest(out)
    assert merged.whole and merged.worker is None

    # 기본값으로 다시 실행하면 샤드 폴더를 지우고 로그만 남깁니다. 빌드 캐시가 있어 빠릅니다.
    work.uju(*parallel)
    assert not (out / "parts").exists()
    assert sorted(path.name for path in logs.iterdir()) == ["0.log", "1.log"]
    assert "policy_id=2 (1/2) done, elapsed=" in (logs / "1.log").read_text(encoding="utf-8")
    assert read_manifest(out).whole
