"""`uju run` 이 종료 신호나 Ctrl-C 를 받으면 하위 프로세스도 끝내고, traceback 대신 한 줄을 출력하는 것을 검사합니다.

하위 프로세스가 남으면 사용자가 취소한 실행이 같은 `--out` 폴더에 계속 씁니다. `kill` 은 `uju` 프로세스에만 신호를
보내고, 터미널의 Ctrl-C 는 프로세스 그룹 전체에 보냅니다.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from pathlib import Path

import pytest

posix_only = pytest.mark.skipif(
    sys.platform == "win32", reason="프로세스 그룹에 신호를 보내는 기능은 POSIX 에만 있습니다"
)

#: 실행 입력을 읽고 자기 pid 의 이름으로 파일을 만든 뒤 오래 기다리는 가짜 `main.py` 입니다.
FAKE_RUNNER = """\
import os, sys, time
from pathlib import Path

from uju.run.runner import end_on_interrupt

end_on_interrupt()
if "--worker" in sys.argv:
    sys.stdin.readline()
    sys.stdin.readline()
else:
    sys.stdin.read()
Path(f"{os.getpid()}.pid").touch()
time.sleep(120)
"""

#: `uju` 의 진입점에서 가짜 `main.py` 를 실행합니다. 첫 인자는 `serial` 이나 `parallel` 입니다.
DRIVER = """\
import sys
from pathlib import Path

from uju.cli import main as cli
from uju.cli.run_cmd import launch_runner
from uju.run.parallel import run_parallel

script = Path("main.py").resolve()


def serial(_args):
    return launch_runner(script, {})


def parallel(_args):
    job = {"out_dir": "out", "policies": (0, 4), "scenarios": (0, 1)}
    return run_parallel(script, 2, job, keep_parts=False, chunk_size=1, narrate=print, rerun=())


cli._run = globals()[sys.argv[1]]
sys.exit(cli.main(["check"]))
"""

#: 프로세스 하나로 실행하는 것과 워커 둘로 실행하는 것, 그리고 하위 프로세스의 수입니다.
MODES = pytest.mark.parametrize(("mode", "children"), [("serial", 1), ("parallel", 2)])


@pytest.fixture()
def work(tmp_path: Path) -> Path:
    (tmp_path / "uju.toml").write_text("", encoding="utf-8")
    (tmp_path / "main.py").write_text(FAKE_RUNNER, encoding="utf-8")
    (tmp_path / "driver.py").write_text(DRIVER, encoding="utf-8")
    return tmp_path


@contextmanager
def _started(work: Path, *argv: str) -> Iterator[subprocess.Popen]:
    """파이썬 프로세스를 새 프로세스 그룹으로 시작합니다. 블록이 끝나면 그룹에 남은 프로세스를 모두 끝냅니다."""
    parent = subprocess.Popen(
        [sys.executable, *argv], cwd=work, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True
    )
    try:
        yield parent
    finally:
        with suppress(ProcessLookupError):
            os.killpg(parent.pid, signal.SIGKILL)
        parent.communicate()


def _children(work: Path, parent: subprocess.Popen, count: int) -> list[int]:
    """하위 프로세스들이 시작하기를 기다리고 그 pid 를 반환합니다."""
    deadline = time.monotonic() + 60
    while len(found := list(work.glob("*.pid"))) < count:
        assert parent.poll() is None, parent.communicate()[0].decode("utf-8", "replace")
        assert time.monotonic() < deadline, "하위 프로세스가 시작하지 않았습니다"
        time.sleep(0.05)
    return [int(path.stem) for path in found]


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _assert_ended(pids: list[int]) -> None:
    deadline = time.monotonic() + 5
    while any(map(_alive, pids)) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not any(map(_alive, pids)), "uju run 이 끝난 뒤에도 하위 프로세스가 남아 있습니다"


@posix_only
@MODES
def test_sigterm_also_stops_the_children(work: Path, mode: str, children: int) -> None:
    with _started(work, "driver.py", mode) as parent:
        pids = _children(work, parent, children)

        parent.send_signal(signal.SIGTERM)

        assert parent.wait(timeout=30) == 128 + signal.SIGTERM
        _assert_ended(pids)


@posix_only
@MODES
def test_ctrl_c_prints_no_traceback(work: Path, mode: str, children: int) -> None:
    with _started(work, "driver.py", mode) as parent:
        pids = _children(work, parent, children)

        os.killpg(parent.pid, signal.SIGINT)
        output = parent.communicate(timeout=30)[0].decode("utf-8", "replace")

        assert parent.returncode == 128 + signal.SIGINT, output
        assert "Traceback" not in output
        assert "[failed] Interrupted by Ctrl-C" in output
        _assert_ended(pids)


@posix_only
def test_an_inherited_sigint_ignore_keeps_the_run_going(work: Path) -> None:
    """SIGINT 를 무시하는 셸에서 `uju run … &` 로 시작한 실행은 Ctrl-C 를 받아도 계속합니다."""
    ignore = (
        "import os, signal, sys; signal.signal(signal.SIGINT, signal.SIG_IGN); "
        "os.execv(sys.executable, [sys.executable, *sys.argv[1:]])"
    )
    with _started(work, "-c", ignore, "driver.py", "serial") as parent:
        [child] = _children(work, parent, 1)

        os.killpg(parent.pid, signal.SIGINT)
        time.sleep(1.0)

        assert parent.poll() is None and _alive(child)


def test_ctrl_c_is_one_fail_line_and_exit_code_130(monkeypatch, capsys) -> None:
    from uju.cli import main as cli_main

    def interrupted(_args: object) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(cli_main, "_run", interrupted)

    assert cli_main.main(["check"]) == 130
    err = capsys.readouterr().err
    assert "[failed] Interrupted by Ctrl-C" in err
    assert "Traceback" not in err


def test_the_runner_ends_on_ctrl_c_like_sigterm(tmp_path: Path) -> None:
    """`main.py` 는 먼저 SIGINT 를 기본 동작으로 바꾸므로, Ctrl-C 를 받으면 traceback 없이 끝납니다."""
    probe = (
        "import signal\n"
        "from pathlib import Path\n"
        "from uju.run import runner\n"
        "signal.signal(signal.SIGINT, signal.default_int_handler)\n"
        "try:\n"
        "    runner.main(Path('.'), {}, [])\n"
        "except BaseException:\n"
        "    pass\n"
        "print(signal.getsignal(signal.SIGINT) is signal.SIG_DFL)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        encoding="utf-8",
        cwd=tmp_path,
        timeout=120,
        check=False,
    )
    assert result.stdout.strip().splitlines()[-1:] == ["True"], result.stderr


# =============================================================================
# 캐시에 없는 빌드를 만드는 하위 프로세스
# =============================================================================
#: 하위 프로세스가 임포트하면 오래 기다리는 모델입니다. 부모는 지문을 계산할 때 모델을 임포트하지 않습니다.
SLOW_IMPORT_MODEL = """\
import os, time
from pathlib import Path

from uju import Uju

Path(__file__).parents[2].joinpath(f"{os.getpid()}.pid").touch()
time.sleep(120)


class Model(Uju):
    def factor(self, t: int) -> float:
        return 1.0
"""

BUILD_DRIVER = """\
import sys
from pathlib import Path

from uju.build import target as buildtarget
from uju.cli import main as cli
from uju.cli import target

model_root = Path("deploy").resolve()


def build(_args):
    target._run_build(model_root, model_root / "staging", buildtarget.build_key(model_root, ["factor"]))


cli._run = build
sys.exit(cli.main(["check"]))
"""


@posix_only
def test_ctrl_c_during_the_build_prints_no_traceback(work: Path) -> None:
    package = work / "deploy" / "slowmodel"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(SLOW_IMPORT_MODEL, encoding="utf-8")
    (work / "driver.py").write_text(BUILD_DRIVER, encoding="utf-8")

    with _started(work, "driver.py") as parent:
        pids = _children(work, parent, 1)

        os.killpg(parent.pid, signal.SIGINT)
        output = parent.communicate(timeout=30)[0].decode("utf-8", "replace")

        assert parent.returncode == 128 + signal.SIGINT, output
        assert "Traceback" not in output and "KeyboardInterrupt" not in output, output
        assert "[failed] Interrupted by Ctrl-C" in output
        _assert_ended(pids)
