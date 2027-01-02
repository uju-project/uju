"""`-j/--jobs` 의 자동값과 병렬 실행을 고르는 것을 검사합니다.

자동값은 코어 수와 `사용 가능한 메모리 × 0.9 / 워커의 메모리` 가운데 작은 쪽입니다.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from uju import machine as uju_machine
from uju.build.layout import BuildFacts
from uju.cli import args as cli_args
from uju.cli import gate, run_cmd
from uju.cli import output as cli_output
from uju.run import parallel, preflight
from uju.run.parallel import command_line

GIB = 1024**3


@pytest.fixture
def machine(monkeypatch):
    """코어 수와 사용 가능한 메모리를 정합니다."""

    def _set(cores: int, available: int | None):
        monkeypatch.setattr(os, "cpu_count", lambda: cores)
        monkeypatch.setattr(uju_machine, "available_memory_bytes", lambda: available)

    return _set


def test_big_node_uses_its_cores(machine, capsys):
    """코어 64개, 200 GiB 이면 코어 수가 정합니다."""
    machine(cores=64, available=200 * GIB)

    assert cli_args.resolve_jobs(0) == 64
    assert "limited by cores" in capsys.readouterr().out


def test_small_machine_is_bound_by_memory(machine, capsys):
    """코어 12개, 4 GiB 이면 4 × 0.9 / 1 = 3개입니다."""
    machine(cores=12, available=4 * GIB)

    assert cli_args.resolve_jobs(0) == 3
    assert "limited by memory" in capsys.readouterr().out


def test_memory_never_yields_zero_workers(machine):
    """메모리가 아무리 적어도 하나입니다."""
    machine(cores=12, available=1)

    assert cli_args.resolve_jobs(0) == 1


def test_unreadable_memory_falls_back_to_a_constant(machine, capsys):
    """사용 가능한 메모리를 읽지 못하면 상수가 상한입니다."""
    machine(cores=64, available=None)

    assert cli_args.resolve_jobs(0) == uju_machine.MAX_DEFAULT_JOBS
    assert "cannot be read" in capsys.readouterr().out


def test_explicit_jobs_are_never_trimmed(machine, capsys):
    """직접 준 수는 줄이지 않고, 메모리가 모자랄 것 같으면 경고합니다."""
    machine(cores=12, available=4 * GIB)

    assert cli_args.resolve_jobs(32) == 32

    captured = capsys.readouterr()
    assert captured.out == "", "직접 준 수에는 자동값의 설명을 내지 않습니다"
    assert cli_output.WARN in captured.err


def test_explicit_jobs_within_budget_say_nothing(machine, capsys):
    machine(cores=64, available=200 * GIB)

    assert cli_args.resolve_jobs(4) == 4

    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""


def test_available_memory_is_readable_here():
    """이 컴퓨터에서 실제로 읽을 수 있어야 합니다."""
    available = uju_machine.available_memory_bytes()

    assert available is not None and available > 0


@pytest.mark.parametrize(
    "meminfo", [None, "MemTotal: 16384 kB\nMemFree: 8192 kB\n"], ids=["no file", "no MemAvailable"]
)
def test_unreadable_memory_is_not_an_error(meminfo, tmp_path, monkeypatch):
    path = tmp_path / "meminfo"
    if meminfo is not None:
        path.write_text(meminfo, encoding="ascii")
    monkeypatch.setattr(uju_machine.sys, "platform", "linux")
    monkeypatch.setattr(uju_machine, "Path", lambda _: path)
    assert uju_machine.available_memory_bytes() is None


_VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                3000.
Pages active:                            400000.
Pages inactive:                          390000.
Pages speculative:                         7000.
Pages wired down:                        120000.
"Translation faults":                 123456789.
"""


@pytest.mark.parametrize(("output", "pages"), [(_VM_STAT, 400_000), ("", None)], ids=["pages", "no pages"])
def test_macos_memory_is_read_from_vm_stat(output, pages, monkeypatch):
    """빈 페이지와 최근에 쓰지 않은 페이지를 더합니다."""
    sizes = {"SC_PAGE_SIZE": 16384, "SC_PHYS_PAGES": 1_048_576}
    monkeypatch.setattr(uju_machine.sys, "platform", "darwin")
    monkeypatch.setattr(uju_machine.os, "sysconf", sizes.__getitem__, raising=False)
    monkeypatch.setattr(
        uju_machine.subprocess, "run", lambda command, **_: subprocess.CompletedProcess(command, 0, output)
    )

    memory = uju_machine.physical_memory()

    assert memory == (None if pages is None else (16 * 1024**3, pages * 16384))


# =============================================================================
# 나누지 않는 실행과 나누는 실행
# =============================================================================
@pytest.fixture
def launched(monkeypatch, tmp_path):
    """`run` 이 시작한 실행을 적습니다. 프로세스 하나로 실행하면 `"serial"`, 나누어 실행하면 워커의 수입니다."""
    seen: list[object] = []
    # `run` 은 출력 폴더 `out` 을 만듭니다. 저장소에 남지 않게 임시 폴더에서 실행합니다.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(run_cmd, "runner_script", lambda build_dir: Path("main.py"))
    monkeypatch.setattr(run_cmd, "assemble_job", lambda build_dir, overrides: {"out_dir": "out", "table_dirs": []})
    monkeypatch.setattr(run_cmd, "launch_runner", lambda script, job: seen.append("serial") or 0)
    monkeypatch.setattr(run_cmd, "_report_outputs", lambda out_dir, table_dirs, started: None)
    monkeypatch.setattr(gate, "gate", lambda job, facts: None)
    monkeypatch.setattr(preflight, "worker_bytes", lambda job, facts: 0)
    monkeypatch.setattr(cli_args, "resolve_jobs", lambda jobs, data_bytes: jobs or 4)
    monkeypatch.setattr(parallel, "run_parallel", lambda script, workers, job, **options: seen.append(workers) or 0)
    return seen


def test_run_without_the_flag_stays_serial(launched):
    assert run_cmd.run_build("build/dir") == 0
    assert launched == ["serial"]


def test_run_with_a_bare_flag_goes_parallel(launched):
    """`-j` 에 값을 주지 않으면 0 으로 들어오고 워커의 수를 자동으로 정합니다."""
    assert run_cmd.run_build("build/dir", jobs=0) == 0
    assert launched == [4]


def test_a_run_that_cannot_be_split_goes_serial(launched, monkeypatch):
    monkeypatch.setattr(parallel, "run_parallel", lambda script, workers, job, **options: None)

    assert run_cmd.run_build("build/dir", jobs=2) == 0
    assert launched == ["serial"]


# =============================================================================
# 워커 하나의 메모리
# =============================================================================
def test_the_data_record_size_lowers_the_budget(machine, capsys):
    """`data` 한 계약이 1.68 GiB 이면 워커마다 약 2.4 GiB 로 계산합니다. 10.8 / 2.38 이라 4개입니다."""
    machine(cores=12, available=12 * GIB)

    assert cli_args.resolve_jobs(0, data_bytes=int(1.68 * GIB)) == 4
    assert "data 1.68" in capsys.readouterr().out


def test_unknown_data_size_is_estimated_as_one_gib(machine):
    machine(cores=12, available=4 * GIB)

    assert uju_machine.bytes_per_job(None) == GIB
    assert cli_args.resolve_jobs(0) == 3


def test_worker_bytes_adds_the_engine_state_and_the_aggregate_arrays(tmp_path):
    """엔진의 상태에 집계 배열 둘을 더합니다. 집계 배열은 그룹마다 하나씩 있습니다."""
    # import 하면 끝나는 파일이라, 파싱만 해서 읽는다는 것도 함께 확인합니다.
    (tmp_path / "main.py").write_text(
        'import sys\n\nsys.exit("import 하면 안 됩니다")\n\nENGINE_STATE = {"fixed": 16, "per_step": 8000}\n',
        encoding="utf-8",
    )
    facts = BuildFacts.of(tmp_path)
    # `by_scenario` 는 기록 변수의 (이름, 시점)마다, `by_month` 는 이름마다 산출물의 셀이 하나입니다.
    job = {"projection_months": 3, "num_scenarios": 1000, "vars": [["X", 0], ["X", 1]]}
    groups = {"group_by": ["PLAN_CODE"], "groups": [[1], [2], [3]]}

    state, arrays = 16 + 3 * 8000, (1000 * 2 + 3 * 1) * 8
    assert preflight.worker_bytes(job, facts) == state + arrays
    assert preflight.worker_bytes({**job, **groups}, facts) == state + 3 * arrays


# =============================================================================
# 잃은 샤드를 다시 계산할 명령
# =============================================================================
def test_the_rerun_words_carry_the_work_folder_and_the_target_options(tmp_path, monkeypatch):
    """작업 폴더와 대상을 고르는 인자가 빠지면 다른 모델이나 설정으로 계산합니다."""
    from argparse import Namespace

    from uju import config as uju_config

    work = tmp_path / "작업 폴더"
    work.mkdir()
    (work / "uju.toml").write_text("[run]\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    uju_config.set_app_root(work)
    args = Namespace(model_dir="model", build_dir=None, vars="LIABILITY@0", cache_dir="cache")
    words = run_cmd.rerun_words(args)

    assert words == (
        "uv",
        "run",
        "uju",
        "-C",
        str(work.resolve()),
        "--model",
        str(tmp_path.resolve() / "model"),
        "run",
        "--vars",
        "LIABILITY@0",
        "--cache-dir",
        str(tmp_path.resolve() / "cache"),
    )
    # 공백이나 한글이 있는 경로는 큰따옴표로 감쌉니다.
    assert command_line(words[3:5]) == f'-C "{work.resolve()}"'
