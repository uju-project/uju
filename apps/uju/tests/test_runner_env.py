"""`main.py` 를 실행하는 환경 변수를 검사합니다. 까닭은 :func:`uju.run.launch.runner_env` 에 있습니다."""

from __future__ import annotations

import subprocess
import sys

import pytest

from uju import console
from uju.run.launch import BLAS_THREADS_ENV, runner_env


def test_the_runner_env_pins_openblas_to_one_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(BLAS_THREADS_ENV, raising=False)

    env = runner_env()

    assert env[BLAS_THREADS_ENV] == "1"
    assert env[console.IO_ENCODING_ENV] == console.child_io_env()[console.IO_ENCODING_ENV]


def test_an_operator_value_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(BLAS_THREADS_ENV, "4")

    assert runner_env()[BLAS_THREADS_ENV] == "4"


def test_an_empty_value_counts_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    """OpenBLAS 는 빈 값을 정하지 않은 것으로 읽습니다."""
    monkeypatch.setenv(BLAS_THREADS_ENV, " ")

    assert runner_env()[BLAS_THREADS_ENV] == "1"


def test_the_child_numpy_runs_openblas_with_one_thread(monkeypatch: pytest.MonkeyPatch) -> None:
    """numpy 에 들어 있는 OpenBLAS 가 실제로 쓰는 스레드 수를 확인합니다."""
    monkeypatch.delenv(BLAS_THREADS_ENV, raising=False)
    probe = (
        "import ctypes, glob, os, numpy\n"
        "libs = os.path.join(os.path.dirname(numpy.__file__), os.pardir, 'numpy.libs')\n"
        "names = glob.glob(os.path.join(libs, '*openblas*'))\n"
        "lib = ctypes.CDLL(names[0]) if names else None\n"
        "get = None\n"
        "for name in ('scipy_openblas_get_num_threads64_', 'openblas_get_num_threads64_', 'openblas_get_num_threads'):\n"
        "    get = getattr(lib, name, None) if lib else None\n"
        "    if get: break\n"
        "print(get() if get else 'unknown')\n"
    )

    result = subprocess.run(
        [sys.executable, "-c", probe], env=runner_env(), capture_output=True, text=True, check=True, timeout=120
    )

    answer = result.stdout.strip()
    if answer == "unknown":
        pytest.skip("이 numpy 에는 OpenBLAS 가 들어 있지 않습니다")
    assert answer == "1"
