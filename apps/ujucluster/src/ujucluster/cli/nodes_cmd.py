"""`nodes` 명령입니다. 노드 현황을 출력합니다(HPC Pack 의 node list)."""

from __future__ import annotations

import argparse

from uju.cli import output
from uju.cli.args import add_json_argument

from .common import client_from, table, when


def register(sub: argparse._SubParsersAction) -> None:
    """`nodes` 의 서브파서를 만듭니다."""
    nodes = sub.add_parser("nodes", help="Node status (node list in HPC Pack)")
    add_json_argument(nodes, "the node list")


def run(args: argparse.Namespace) -> int:
    """노드 목록을 표나 JSON 으로 출력합니다."""
    rows = client_from(args).get("/api/nodes")
    if args.json:
        output.emit_json({"nodes": rows})
        return 0
    if not rows:
        output.skip("No nodes are enrolled.")
        return 0
    print(
        table(
            ["Node", "State", "Cores", "Memory GiB (free/total)", "uju", "Agent", "Key", "Running", "Last seen"],
            [
                [
                    node["name"],
                    node["label"],
                    node["cores"] or "-",
                    f"{_gib(node['memory_available'])}/{_gib(node['memory_total'])}",
                    node["uju_version"] or "-",
                    node["agent_version"] or "-",
                    node["key_storage"] or "-",
                    f"job {node['job_id']} {node['task']} ({node['job_owner']})" if node["job_id"] else "-",
                    when(node["last_seen"]),
                ]
                for node in rows
            ],
        )
    )
    return 0


def _gib(size: int | None) -> str:
    return f"{size / 1024**3:.0f}" if size else "-"
