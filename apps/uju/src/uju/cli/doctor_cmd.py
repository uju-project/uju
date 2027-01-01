"""`uju doctor` 입니다. 이 머신에서 uju 를 실행할 수 있는지 점검합니다.

점검은 :mod:`uju.doctor` 가 하고, 이 모듈은 결과를 출력합니다.
"""

from __future__ import annotations

import argparse
import sys

from uju.plural import counted

from .. import doctor
from . import args as cli_args
from . import output as cli_output


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "doctor",
        help="Check that this machine is ready to run uju (no config or model needed)",
        description=(
            "Checks in one go which precedence entry gave the cache root, whether it is writable, whether paths can "
            "exceed Windows MAX_PATH, whether the compiler that builds the engine (ziglang) is there, and the "
            "automatic -j the available memory can carry. Neither the config nor the model is opened, so it "
            "works without uju.toml. It reports rather than gates: only what surely stops the machine from "
            "working (a cache root that cannot be written) is [error] with exit code 1; what only prevents "
            "building or slows things down (no compiler, little memory, little MAX_PATH headroom) is [warning] "
            "or [info] with exit code 0."
        ),
    )
    cli_args.add_cache_dir_argument(parser)
    cli_args.add_json_argument(
        parser,
        "the name, status, message and location of each check item and the collected facts (versions, cache root, "
        "compiler, memory, disk)",
    )


def run(args: argparse.Namespace) -> int:
    report = doctor.report(args.cache_dir)
    for check in report.checks:
        stream = sys.stderr if check.status in cli_output.TO_STDERR else None
        print(f"{cli_output.TAGS[check.status]} {check.message}", file=stream)

    failed = report.count(doctor.ERROR)
    summary = (
        f"{counted(len(report.checks), 'check')}: {report.count(doctor.OK)} ok, {report.count(doctor.INFO)} info, "
        f"{report.count(doctor.WARNING)} warning, {failed} failed"
    )
    if failed:
        cli_output.fail(f"{summary}; this machine cannot run uju now")
    else:
        cli_output.done(summary)
    if args.json:
        cli_output.emit_json(
            {
                "passed": not failed,
                "exit_code": report.exit_code,
                "items": [check.as_dict() for check in report.checks],
                "facts": report.facts,
            }
        )
    return report.exit_code
