"""`modify` 명령입니다. 끝나지 않은 작업의 우선순위를 바꿉니다(HPC Pack 의 job modify)."""

from __future__ import annotations

import argparse

from uju.cli import output

from ..states import PRIORITY_NAMES
from .common import add_job_id_argument, client_from, job_summary


def register(sub: argparse._SubParsersAction) -> None:
    """`modify` 의 서브파서를 만듭니다."""
    modify = sub.add_parser("modify", help="Change the priority of an unfinished job (job modify in HPC Pack)")
    add_job_id_argument(modify)
    modify.add_argument(
        "--priority",
        metavar="NAME",
        required=True,
        help=f"New priority ({', '.join(PRIORITY_NAMES)}). It applies from the remaining tasks on.",
    )


def run(args: argparse.Namespace) -> int:
    """작업의 우선순위를 바꾸고 요약과 새 우선순위를 출력합니다."""
    job = client_from(args).put(f"/api/jobs/{args.job_id}/priority", {"priority": args.priority})
    output.done(f"{job_summary(job)}, priority {job['priority']}")
    return 0
