"""`ujucluster` 실행 파일의 진입점입니다.

설정 파일 `ujucluster.toml` 은 `-C` 로 지정한 폴더에서 읽습니다. 생략하면 실행 위치에서 위로 올라가며 찾고, 없으면
사용자 설정 폴더에서 찾습니다. 명령마다 모듈 하나(`cli/<명령>_cmd.py`)가 서브파서를 만드는 `register(commands)` 와
명령을 실행하는 `run(args)` 를 정의합니다.
"""

from __future__ import annotations

import argparse

from uju import console
from uju.cli import args as cli_args
from uju.cli import output as cli_output

from .. import __version__
from ..errors import ClusterError
from ..settings import CONFIG_NAME
from . import (
    agent_cmd,
    audit_cmd,
    cancel_cmd,
    config_cmd,
    creds_cmd,
    jobs_cmd,
    modify_cmd,
    node_cmd,
    nodes_cmd,
    requeue_cmd,
    resubmit_cmd,
    retry_cmd,
    serve_cmd,
    show_cmd,
    submit_cmd,
)

#: 명령 이름과 그 모듈입니다. `ujucluster --help` 가 이 순서로 보여 줍니다.
COMMANDS = {
    "submit": submit_cmd,
    "jobs": jobs_cmd,
    "show": show_cmd,
    "cancel": cancel_cmd,
    "requeue": requeue_cmd,
    "retry": retry_cmd,
    "resubmit": resubmit_cmd,
    "modify": modify_cmd,
    "nodes": nodes_cmd,
    "node": node_cmd,
    "audit": audit_cmd,
    "creds": creds_cmd,
    "config": config_cmd,
    "serve": serve_cmd,
    "agent": agent_cmd,
}


def build_parser() -> argparse.ArgumentParser:
    """`ujucluster` 의 파서를 만듭니다. 전역 옵션은 서브커맨드의 앞과 뒤 어디에 적어도 됩니다."""
    parser = cli_args.CommandParser(
        prog="ujucluster",
        description="Job scheduler that spreads uju runs over compute nodes (configured in ujucluster.toml)",
    )
    cli_args.add_version_argument(parser, __version__)
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    for module in COMMANDS.values():
        module.register(commands)
    cli_args.add_directory_argument(
        parser,
        f"Folder that holds {CONFIG_NAME}. Default: search upward from the current folder, then the user config "
        f"folder.",
        # `submit` 의 WORK_DIR 은 uju 의 작업 폴더라 이름을 다르게 적습니다.
        metavar="APP_DIR",
    )
    cli_args.add_verbosity_argument(parser)
    return parser


def main(argv: list[str] | None = None) -> int:
    """`ujucluster` 를 실행하고 종료 코드를 반환합니다."""
    console.configure_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    cli_args.resolve_directory(parser, args)
    cli_args.resolve_verbosity(parser, args)
    return cli_output.exit_code(lambda: COMMANDS[args.command].run(args), errors=(ClusterError,))


if __name__ == "__main__":
    raise SystemExit(main())
