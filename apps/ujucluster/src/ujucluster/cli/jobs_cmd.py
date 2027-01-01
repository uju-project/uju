"""`jobs` 명령입니다. 작업 목록을 출력합니다(HPC Pack 의 job list)."""

from __future__ import annotations

import argparse

from uju.cli import output
from uju.cli.args import add_json_argument

from ..states import JobState
from .common import client_from, progress_text, table, when


def register(sub: argparse._SubParsersAction) -> None:
    """`jobs` 의 서브파서를 만듭니다."""
    jobs = sub.add_parser("jobs", help="List jobs (job list in HPC Pack)")
    jobs.add_argument("--all", action="store_true", help="Show everyone's jobs. Default: only your own.")
    jobs.add_argument(
        "--state",
        metavar="STATE[,STATE]",
        default="",
        help=f"Show only jobs in this state ({', '.join(JobState)}). Default: all states.",
    )
    add_json_argument(jobs, "the job list")


def run(args: argparse.Namespace) -> int:
    """작업 목록을 표나 JSON 으로 출력합니다."""
    client = client_from(args)
    rows = client.get("/api/jobs", mine=not args.all, state=args.state)
    if args.json:
        output.emit_json({"jobs": rows})
        return 0
    if not rows:
        output.skip("No jobs.")
        return 0
    print(
        table(
            ["ID", "Name", "Owner", "State", "Pieces", "Priority", "Submitted", "Ended"],
            [
                [
                    job["id"],
                    job["name"],
                    job["owner"],
                    job["label"],
                    progress_text(job),
                    job["priority"],
                    when(job["created_at"]),
                    when(job["ended_at"]),
                ]
                for job in rows
            ],
        )
    )
    return 0
