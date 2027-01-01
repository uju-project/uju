"""`requeue` 명령입니다. 실패하거나 취소된 태스크만 다시 실행합니다(HPC Pack 의 job requeue)."""

from __future__ import annotations

import argparse

from .common import add_job_id_argument, post_job_action


def register(sub: argparse._SubParsersAction) -> None:
    """`requeue` 의 서브파서를 만듭니다."""
    add_job_id_argument(
        sub.add_parser("requeue", help="Run only the failed and canceled tasks again (job requeue in HPC Pack)")
    )


def run(args: argparse.Namespace) -> int:
    """실패하거나 취소된 태스크를 대기열에 다시 넣고 요약을 출력합니다."""
    return post_job_action(args, "requeue")
