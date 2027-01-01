"""`resubmit` 명령입니다. 같은 설정으로 새 작업을 제출합니다."""

from __future__ import annotations

import argparse

from uju.cli import output

from .common import add_job_id_argument, client_from, with_out_dir


def register(sub: argparse._SubParsersAction) -> None:
    """`resubmit` 의 서브파서를 만듭니다."""
    resubmit = sub.add_parser("resubmit", help="Submit a new job with the same settings")
    add_job_id_argument(resubmit, "ID of the job to take the settings from")
    resubmit.add_argument(
        "--out", metavar="OUT_DIR", default="", help="Output root. Default: the same as the original job."
    )
    resubmit.add_argument("--force", action="store_true", help="Proceed even if the output folder is not empty.")


def run(args: argparse.Namespace) -> int:
    """원래 작업의 설정으로 새 작업을 제출하고 그 요약을 출력합니다."""
    job = client_from(args).post(f"/api/jobs/{args.job_id}/resubmit", {"out_dir": args.out, "force": args.force})
    output.done(with_out_dir(job))
    return 0
