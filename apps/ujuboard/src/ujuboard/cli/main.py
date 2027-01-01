"""`ujuboard` 실행 파일의 진입점입니다.

보드의 설정 파일은 따로 없습니다. 열 모델은 보기 파일이나 `--model`, 작업 폴더 `uju.toml` 의 `[model] path` 에서 정하고,
실행 입력은 그 `uju.toml` 의 `[run]` 에서 읽습니다. `uju build` 의 산출물은 읽지 않습니다. 모델을 사용자 캐시에 복사해
그 사본을 파이썬으로 계산합니다.

서브커맨드는 서버를 실행하는 `serve` 와 값을 CSV 로 쓰는 `export` 이고, 생략하면 `serve` 입니다. 명령마다 모듈
하나(`cli/<명령>_cmd.py`)가 서브파서를 만드는 `register(commands)` 와 명령을 실행하는 `run(args)` 를 정의합니다.
"""

from __future__ import annotations

import argparse
import sys

from uju import console
from uju.cli import args as cli_args
from uju.cli import output as cli_output
from uju.config import set_model_dir

from .. import __version__
from .. import settings as board_settings
from ..errors import BoardError
from . import export_cmd, serve_cmd

#: 명령 이름과 그 모듈입니다. `ujuboard --help` 가 이 순서로 보여 줍니다.
COMMANDS = {
    "serve": serve_cmd,
    "export": export_cmd,
}

#: 서브커맨드를 생략했을 때 실행하는 명령입니다.
DEFAULT_COMMAND = "serve"

VERBOSE_HELP = (
    "Verbose: also print the traceback of an error that ends in [failed]. Can be repeated (-vv); commands with "
    "nothing more to print are unchanged. Cannot be combined with -q. Default: normal output."
)


def with_default_command(parser: argparse.ArgumentParser, argv: list[str]) -> list[str]:
    """서브커맨드를 생략했으면 맨 앞에 :data:`DEFAULT_COMMAND` 를 넣습니다. 도움말과 버전 요청은 그대로 둡니다.

    `ujuboard -C export` 의 `export` 는 폴더 이름입니다. 옵션의 값을 서브커맨드로 읽지 않도록 첫 위치 인자를 찾아서
    봅니다.
    """
    index = cli_args.first_positional(parser, argv)
    if (index is not None and argv[index] in COMMANDS) or {"-h", "--help", "--version"} & set(argv):
        return argv
    return [DEFAULT_COMMAND, *argv]


def build_parser() -> argparse.ArgumentParser:
    """`ujuboard` 의 파서를 만듭니다. 전역 옵션은 서브커맨드의 앞과 뒤 어디에 적어도 됩니다."""
    parser = cli_args.CommandParser(
        prog="ujuboard",
        description=(
            "Dashboard that shows the dependency graph and computed values of one uju model (run inputs come from the "
            "work folder's uju.toml)"
        ),
    )
    cli_args.add_version_argument(parser, __version__)
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    for module in COMMANDS.values():
        module.register(commands)
    cli_args.add_directory_argument(
        parser,
        "Work folder (the folder that holds uju.toml). Same meaning as uju -C. Works the same before or after "
        "the subcommand; two different folders are a usage error. Default: search upward from the current folder.",
    )
    cli_args.add_model_argument(parser)
    cli_args.add_verbosity_argument(parser, VERBOSE_HELP)
    return parser


def main(argv: list[str] | None = None) -> int:
    """`ujuboard` 를 실행하고 종료 코드를 반환합니다."""
    console.configure_console()
    parser = build_parser()
    args = parser.parse_args(with_default_command(parser, sys.argv[1:] if argv is None else argv))
    cli_args.resolve_directory(parser, args)
    cli_args.resolve_model(parser, args)
    cli_args.resolve_verbosity(parser, args)
    return cli_output.exit_code(lambda: _run(args), errors=(BoardError, *cli_output.EXPECTED_ERRORS))


def _run(args: argparse.Namespace) -> int:
    if args.app_dir is not None:
        board_settings.set_app_dir(args.app_dir)
    # `--model` 을 생략했어도 부릅니다. 한 프로세스가 `main()` 을 여러 번 부를 때 앞 호출의 폴더가 남지 않게 합니다.
    set_model_dir(args.model_dir)
    return COMMANDS[args.command].run(args)


if __name__ == "__main__":
    raise SystemExit(main())
