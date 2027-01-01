"""`uju` 실행 파일의 진입점입니다.

명령마다 모듈 하나(`cli/<명령>_cmd.py`)가 서브파서를 만드는 `register(commands)` 와 명령을 실행하는 `run(args)` 를
정의합니다. 이 모듈은 파서를 만들고 전역 옵션을 반영한 뒤 명령 모듈을 부릅니다.

설정과 모델은 따로 정합니다. 설정은 작업 폴더의 `uju.toml` 이고, 작업 폴더는 `-C` 로 지정하거나 실행 위치에서 위로
올라가며 찾습니다. 모델 폴더를 고르는 순서는 :mod:`uju.build.target` 에 있습니다.
"""

from __future__ import annotations

import argparse

from .. import __version__
from ..config import CONFIG_FILENAME, set_app_root, set_model_dir
from ..console import configure_console
from . import args as cli_args
from . import (
    build_cmd,
    cache_cmd,
    check_cmd,
    compare_cmd,
    config_cmd,
    data_cmd,
    doctor_cmd,
    export_cmd,
    format_cmd,
    index_cmd,
    init_cmd,
    inspect_cmd,
    merge_cmd,
    publish_cmd,
    retry_cmd,
    run_cmd,
)
from . import output as cli_output

#: 명령 이름과 그 모듈입니다. `uju --help` 가 이 순서로 보여 줍니다.
COMMANDS = {
    "init": init_cmd,
    "build": build_cmd,
    "index": index_cmd,
    "run": run_cmd,
    "retry": retry_cmd,
    "merge": merge_cmd,
    "compare": compare_cmd,
    "export": export_cmd,
    "data": data_cmd,
    "check": check_cmd,
    "inspect": inspect_cmd,
    "format": format_cmd,
    "config": config_cmd,
    "cache": cache_cmd,
    "doctor": doctor_cmd,
    "publish": publish_cmd,
}


def build_parser() -> argparse.ArgumentParser:
    """`uju` 의 파서를 만듭니다. 전역 옵션은 서브커맨드의 앞과 뒤 어디에 적어도 됩니다."""
    parser = cli_args.CommandParser(prog="uju", description="uju model tool")
    cli_args.add_version_argument(parser, __version__)
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    for module in COMMANDS.values():
        module.register(commands)
    cli_args.add_directory_argument(
        parser,
        f"Work folder (the folder that holds the config {CONFIG_FILENAME}). Relative paths in the config are resolved "
        "from this folder too. Works the same before or after the subcommand; two different folders are a usage "
        "error. Default: search upward from the current folder.",
    )
    cli_args.add_model_argument(parser, f"{cli_args.MODEL_HELP} publish and format do not read [model] path.")
    cli_args.add_verbosity_argument(parser)
    return parser


def main(argv: list[str] | None = None) -> int:
    """`uju` 를 실행하고 종료 코드를 반환합니다."""
    configure_console()
    parser = build_parser()
    args = parser.parse_args(argv)
    cli_args.resolve_directory(parser, args)
    cli_args.resolve_model(parser, args)
    cli_args.resolve_verbosity(parser, args)
    with cli_output.json_output(getattr(args, "json", False)):
        return cli_output.exit_code(lambda: _run(args))


def _run(args: argparse.Namespace) -> int:
    if args.app_dir is not None:
        set_app_root(args.app_dir)
    # `--model` 을 생략했어도 부릅니다. 한 프로세스가 `main()` 을 여러 번 부를 때 앞 호출의 폴더가 남지 않게 합니다.
    set_model_dir(args.model_dir)
    return COMMANDS[args.command].run(args)
