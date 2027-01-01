"""`retry` 명령입니다. 일부 계약이 실패한 작업에서 그 계약만 다시 계산합니다(노드의 `uju retry`)."""

from __future__ import annotations

import argparse

from .common import add_job_id_argument, post_job_action


def register(sub: argparse._SubParsersAction) -> None:
    """`retry` 의 서브파서를 만듭니다."""
    add_job_id_argument(
        sub.add_parser(
            "retry",
            help="Recompute only the failed policies of a job in which some policies failed (uju retry on the node)",
        )
    )


def run(args: argparse.Namespace) -> int:
    """실패한 계약의 다시 계산을 요청하고 요약을 출력합니다."""
    return post_job_action(args, "retry")
