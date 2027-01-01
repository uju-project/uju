"""`show` 명령입니다. 작업의 상세와 태스크마다의 상태를 출력합니다(HPC Pack 의 job view)."""

from __future__ import annotations

import argparse

from uju.cli import output
from uju.cli.args import add_json_argument

from .common import add_job_id_argument, client_from, job_summary, table, when


def register(sub: argparse._SubParsersAction) -> None:
    """`show` 의 서브파서를 만듭니다."""
    show = sub.add_parser("show", help="Job details and the state of each task (job view in HPC Pack)")
    add_job_id_argument(show)
    show.add_argument("--log", action="store_true", help="Also show the tail of each task's output.")
    add_json_argument(show, "the job details")


def run(args: argparse.Namespace) -> int:
    """작업의 상세와 태스크의 표를 출력합니다. `--log` 이면 태스크마다 출력의 끝부분도 출력합니다."""
    job = client_from(args).get(f"/api/jobs/{args.job_id}")
    if args.json:
        output.emit_json({"job": job})
        return 0
    print(job_summary(job))
    notify = ", mail when done" if job["notify"] else ""
    print(f"  owner {job['owner']}, priority {job['priority']}, uju {job['uju_version'] or '-'}{notify}")
    print(f"  work folder {job['work_dir']}")
    print(f"  outputs     {job['out_dir']}")
    if job["build_dir"]:
        print(f"  build       {job['build_dir']}  (the build plan chose for this job)")
    if job["message"]:
        print(f"  {job['message']}")
    print(
        table(
            ["Task", "Piece", "Node", "State", "Attempt", "Exit code", "Started", "Ended", "Message"],
            [
                [
                    f"{task['kind']} {task['index']}",
                    "-" if task["slice"] is None else f"{task['slice'][0]}:{task['slice'][1]}",
                    task["node"] or "-",
                    task["label"],
                    task["attempt"],
                    "-" if task["exit_code"] is None else task["exit_code"],
                    when(task["started_at"]),
                    when(task["ended_at"]),
                    task["message"],
                ]
                for task in job["tasks"]
            ],
        )
    )
    if args.log:
        for task in job["tasks"]:
            if task["log_tail"]:
                print(f"\n--- {task['kind']} {task['index']} ({task['node']}) ---")
                print(task["log_tail"].rstrip())
    return 0
