"""`audit` 명령입니다. 관리자가 감사 기록을 봅니다."""

from __future__ import annotations

import argparse

from uju.cli import output
from uju.cli.args import add_json_argument

from .common import client_from, table, when


def register(sub: argparse._SubParsersAction) -> None:
    """`audit` 의 서브파서를 만듭니다."""
    audit = sub.add_parser("audit", help="Audit records (admin)")
    audit.add_argument("--alerts", action="store_true", help="Show only records marked as alerts.")
    audit.add_argument(
        "--limit", type=int, default=100, metavar="N", help="How many recent records to show. Default: 100."
    )
    add_json_argument(audit, "the audit records")


def run(args: argparse.Namespace) -> int:
    """감사 기록을 표나 JSON 으로 출력합니다."""
    rows = client_from(args).get("/api/audit-events", alerts=args.alerts, limit=args.limit)
    if args.json:
        output.emit_json({"audit": rows})
        return 0
    print(
        table(
            ["Time", "Event", "Node", "Owner", "Job", "Detail", "Alert"],
            [
                [
                    when(row["ts"]),
                    row["event"],
                    row["node"] or "-",
                    row["owner"] or row["actor"] or "-",
                    row["job_id"] or "-",
                    row["detail"],
                    "!" if row["alert"] else "",
                ]
                for row in rows
            ],
        )
    )
    return 0
