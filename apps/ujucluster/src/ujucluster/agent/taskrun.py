"""노드에서 사용자의 신원으로 실행하는 래퍼입니다(`python -m ujucluster.agent.taskrun`).

에이전트는 LocalSystem 이라 사용자의 UNC 폴더에 쓸 수 없습니다. 그래서 사용자의 토큰으로는 언제나 이 래퍼를 실행하고,
래퍼가 실제 명령을 실행합니다. 명령행은 :mod:`ujucluster.agent.commands` 가 만듭니다.

- `exec` 는 명령 하나를 실행하면서 그 출력을 작업 폴더의 로그 파일과 에이전트에 함께 씁니다.
- `plan` 은 작업을 구간으로 나누고(:mod:`ujucluster.agent.plan`) 결과를 `UJUCLUSTER-RESULT {json}` 한 줄로 출력합니다.
  실패하면 `uju` 처럼 `[failed]` 로 시작하는 이유를 출력하고, 조정자가 그 이유를 태스크의 메시지로 씁니다.

에이전트가 표준 입출력을 UTF-8 로 정한 환경에서 실행하므로 인코딩을 바꾸지 않습니다.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from uju import __version__ as agent_uju
from uju.cli import output
from uju.console import child_io_env

from ..errors import ClusterError
from .facts import read_uju_version

#: `plan` 의 결과를 출력하는 줄의 머리입니다.
RESULT_PREFIX = "UJUCLUSTER-RESULT "


def main(argv: list[str] | None = None) -> int:
    """`exec` 나 `plan` 을 실행하고 종료 코드를 반환합니다."""
    args = _build_parser().parse_args(argv)
    if args.action == "exec":
        command = args.command[1:] if args.command[0] == "--" else args.command
        return run_logged(command, args.log)
    # 빌드는 몇 분이 걸리므로, 진행 상황을 줄마다 에이전트에 보냅니다.
    sys.stdout.reconfigure(line_buffering=True)
    return output.exit_code(lambda: _run_plan(args), errors=(*output.EXPECTED_ERRORS, ClusterError, OSError))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m ujucluster.agent.taskrun", allow_abbrev=False)
    actions = parser.add_subparsers(dest="action", required=True)
    execute = actions.add_parser(
        "exec", allow_abbrev=False, help="Run a command and also write its output to a log file"
    )
    execute.add_argument("--log", required=True, metavar="FILE", type=Path, help="Log file to write the output to")
    execute.add_argument("command", nargs=argparse.REMAINDER, help="Command to run, after --")
    plan = actions.add_parser("plan", allow_abbrev=False, help="Split the policies of the work folder into pieces")
    plan.add_argument("work_dir", metavar="WORK_DIR", type=Path, help="Work folder that holds uju.toml")
    plan.add_argument("--out", required=True, metavar="OUT_DIR", type=Path, help="Output root")
    plan.add_argument("--pieces", required=True, type=int, metavar="N", help="Number of pieces")
    plan.add_argument("--uju-exe", required=True, metavar="UJU", help="uju of the node, which the run tasks call")
    plan.add_argument("--job", required=True, type=int, metavar="ID", help="Job id")
    plan.add_argument("--force", action="store_true", help="Proceed even if the output folder is not empty")
    return parser


# =============================================================================
# exec
# =============================================================================


def run_logged(command: list[str], log: Path) -> int:
    """명령을 실행하면서 출력을 `log` 와 표준 출력에 함께 쓰고, 명령의 종료 코드를 반환합니다."""
    try:
        log.parent.mkdir(parents=True, exist_ok=True)
        file = log.open("wb", buffering=0)
    except OSError as error:
        print(f"{output.FAIL} Cannot open the log file: {log} ({error})\n  → Check that the work folder is writable.")
        return 1
    with file:
        copies = _OutputCopies(file.fileno())
        try:
            process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                env=child_io_env(),
            )
        except OSError as error:
            copies.write(f"{output.FAIL} Cannot run the command: {command[0]} ({error})\n")
            return 1
        for line in process.stdout:
            copies.write(line.decode("utf-8", errors="replace"))
        return process.wait()


class _OutputCopies:
    """명령의 출력을 로그 파일과 에이전트의 파이프에 함께 씁니다.

    한쪽에 쓰지 못하게 되면 그쪽만 그만둡니다. 계산 결과는 작업 폴더에 남으므로, 출력을 쓰지 못하는 것 때문에 명령을
    중단하지 않습니다. 파이썬의 버퍼를 거치지 않습니다. 버퍼에 남은 내용이 있으면 종료할 때 다시 쓰다가 오류로 끝납니다.
    """

    def __init__(self, log_fd: int) -> None:
        self._log_fd: int | None = log_fd
        self._agent_fd: int | None = sys.stdout.fileno()

    def write(self, text: str) -> None:
        data = text.encode("utf-8")
        if self._log_fd is not None:
            try:
                _write_all(self._log_fd, data)
            except OSError as error:
                self._log_fd = None
                self.write(
                    f"{output.WARN} Cannot write to the log file any more ({error})\n"
                    "  → Check the share connection and free space of the work folder. The computation continues.\n"
                )
        if self._agent_fd is not None:
            try:
                _write_all(self._agent_fd, data)
            except OSError:
                self._agent_fd = None


def _write_all(fd: int, data: bytes) -> None:
    rest = memoryview(data)
    while rest:
        rest = rest[os.write(fd, rest) :]


# =============================================================================
# plan
# =============================================================================


def _run_plan(args: argparse.Namespace) -> int:
    _require_same_uju(args.uju_exe)
    # 이 모듈은 uju 의 여러 모듈을 임포트합니다. 버전이 다르면 임포트부터 실패할 수 있으므로 확인한 뒤에 임포트합니다.
    from .plan import plan

    result = plan(args.work_dir, args.out, pieces=args.pieces, job_id=args.job, force=args.force)
    print(RESULT_PREFIX + json.dumps(result))
    return 0


def _require_same_uju(uju_exe: str) -> None:
    """에이전트의 uju 와 노드의 uju 가 같은 버전인지 확인합니다.

    빌드는 에이전트의 가상환경에 있는 uju 가 만들고, 실행 태스크에서는 노드의 uju 가 읽습니다. `uju run --build-dir` 는
    다른 버전의 uju 가 만든 빌드를 받지 않습니다.
    """
    node_uju = read_uju_version(uju_exe)
    if node_uju != agent_uju:
        raise ClusterError(
            f"uju {agent_uju} in the agent's virtual environment differs from the node's uju "
            f"{node_uju or '(version unreadable)'}: {uju_exe}\n"
            "  A run task does not accept the build that plan made (a build by another uju version).\n"
            "  → Deploy ujucluster to this node again so both virtual environments have the same uju version."
        )


if __name__ == "__main__":
    sys.exit(main())
