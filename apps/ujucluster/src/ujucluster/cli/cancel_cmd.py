"""`cancel` 명령입니다. 작업을 취소합니다(HPC Pack 의 job cancel)."""

from __future__ import annotations

import argparse

from .common import add_job_id_argument, post_job_action


def register(sub: argparse._SubParsersAction) -> None:
    """`cancel` 의 서브파서를 만듭니다."""
    add_job_id_argument(sub.add_parser("cancel", help="Cancel a job (job cancel in HPC Pack)"))


def run(args: argparse.Namespace) -> int:
    """작업의 취소를 요청하고 요약을 출력합니다."""
    return post_job_action(args, "cancel")
