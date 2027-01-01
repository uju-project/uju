"""`node` 명령입니다. 관리자가 노드의 상태를 바꾸고, 승인하고, 지웁니다."""

from __future__ import annotations

import argparse
import time

from uju.cli import output
from uju.cli.args import split_names
from uju.plural import counted

from ..client import Client
from ..states import NodeAdminState, NodeStatus
from .common import client_from

#: 노드의 상태를 바꾸는 동작과 그 상태입니다.
STATES = {
    "online": NodeAdminState.ONLINE,
    "drain": NodeAdminState.DRAINING,
    "offline": NodeAdminState.OFFLINE,
}

#: `node drain --wait` 가 노드의 상태를 조회하는 간격(초)입니다.
WAIT_INTERVAL = 10.0


def register(sub: argparse._SubParsersAction) -> None:
    """`node` 와 하위 동작의 서브파서를 만듭니다."""
    node = sub.add_parser("node", help="Manage nodes (admin)")
    actions = node.add_subparsers(dest="action", required=True, metavar="ACTION")
    for name, text in (
        ("online", "Let the node take new tasks"),
        ("drain", "Take the node offline once its running task ends (before updates and reboots)"),
        ("offline", "Stop the node from taking new tasks. A running task runs to the end"),
        ("approve", "Approve the node key the agent uploaded. Only approved nodes get tasks"),
        (
            "remove",
            "Remove the node from the list, along with the ciphertexts for it. A running agent asks for approval again",
        ),
    ):
        parser = actions.add_parser(name, help=text)
        parser.add_argument("names", metavar="NAME[,NAME]", help="Node names (comma-separated)")
        if name == "drain":
            parser.add_argument(
                "--wait",
                action="store_true",
                help="Wait until all the nodes are offline (until running tasks end). Use it before redeploying uju.",
            )


def run(args: argparse.Namespace) -> int:
    """동작을 노드마다 하나씩 조정자에 요청합니다."""
    client = client_from(args)
    names = [name.upper() for name in split_names(args.names)]
    for name in names:
        output.done(_change(client, name, args.action))
    if args.action == "drain" and args.wait:
        try:
            _wait_offline(client, names)
        except KeyboardInterrupt:
            output.fail(
                "Stopped waiting on Ctrl-C. Drained nodes go offline once their running tasks end.\n"
                "  → Check the state with `ujucluster nodes`."
            )
            return output.EXIT_INTERRUPTED
    return 0


def _change(client: Client, name: str, action: str) -> str:
    """노드 하나에 동작을 요청하고 그 결과를 한 줄로 반환합니다."""
    path = f"/api/nodes/{name}"
    if action == "remove":
        client.delete(path)
        return f"Removed node {name}."
    if action == "approve":
        node = client.post(f"{path}/approve")
    else:
        node = client.put(f"{path}/state", {"state": STATES[action]})
    return f"Node {node['name']}: {node['label']}"


def _wait_offline(client: Client, names: list[str]) -> None:
    """드레인한 노드가 모두 오프라인이 될 때까지 기다립니다. 연결이 끊기거나 지워진 노드도 끝난 것으로 봅니다."""
    ended = {NodeStatus.OFFLINE, NodeStatus.UNREACHABLE}
    pending = sorted(set(names))
    while True:
        status = {node["name"]: node["status"] for node in client.get("/api/nodes")}
        for name in pending:
            if status.get(name, NodeStatus.OFFLINE) in ended:
                output.info(f"The task of node {name} has ended.")
        pending = [name for name in pending if status.get(name, NodeStatus.OFFLINE) not in ended]
        if not pending:
            break
        output.narrate(f"Waiting for running tasks: {', '.join(pending)}")
        time.sleep(WAIT_INTERVAL)
    output.done(
        f"{counted(len(names), 'node is', 'nodes are')} offline. After redeploying, bring them back with `ujucluster "
        f"node online`."
    )
