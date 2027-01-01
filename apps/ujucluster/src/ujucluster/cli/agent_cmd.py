"""`agent` 명령입니다. 연산 노드의 에이전트를 실행합니다. 보통 Windows 예약 작업으로 등록해 실행합니다."""

from __future__ import annotations

import argparse
from pathlib import Path

from uju.cli import output

from ..settings import CONFIG_NAME, load
from .service import log_to, logging_failure

#: 로그 파일의 이름입니다. `[agent] state_dir` 에 씁니다.
LOG_NAME = "agent.log"


def register(sub: argparse._SubParsersAction) -> None:
    """`agent` 의 서브파서를 만듭니다."""
    sub.add_parser(
        "agent",
        help="Run the node agent (a service on a compute node)",
        description=(
            f"Runs the agent of this compute node. It reads the [agent] section of {CONFIG_NAME} (coordinator url, "
            "uju_exe, logon_type, node key), enrolls the node key with the coordinator, then sends heartbeats and runs "
            "the tasks it is assigned under the user's identity. It does not return until it ends and is usually "
            f"started as a SYSTEM scheduled task. Logs also go to {LOG_NAME} in [agent] state_dir."
        ),
    )


def run(args: argparse.Namespace) -> int:
    """에이전트가 끝날 때까지 반환하지 않습니다. 끝나면 실행 중인 태스크를 모두 종료합니다."""
    from ..agent.keys import open_node_key
    from ..agent.launcher import make_launcher
    from ..agent.node import Agent
    from ..client import Client

    settings = load(args.app_dir)
    options = settings.agent
    log_to(Path(options.state_dir, LOG_NAME))
    with logging_failure("agent"):
        key = open_node_key(options)
        client = Client(options.url, auth=options.auth, user=options.header_user())
        # UNC 경로만 받는 규칙은 조정자의 것입니다. `[agent]` 만 적은 노드의 설정이면 기본값인 참입니다.
        agent = Agent(options, client, key, make_launcher(options), require_unc=settings.coordinator.require_unc)
    output.narrate(f"Starting the agent: {agent.node} → {options.url} (key {key.storage}, logon {options.logon_type})")
    try:
        agent.run_forever()
    finally:
        agent.kill_all()
