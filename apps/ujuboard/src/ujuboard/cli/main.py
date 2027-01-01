"""`ujuboard` 실행 파일의 진입점입니다.

보드의 설정 파일은 따로 없습니다. 열 모델은 보기 파일이나 `--model`, 작업 폴더 `uju.toml` 의 `[model] path` 에서 정하고,
실행 입력은 그 `uju.toml` 의 `[run]` 에서 읽습니다. `uju build` 의 산출물은 읽지 않습니다. 모델을 사용자 캐시에 복사해
그 사본을 파이썬으로 계산합니다.

서브커맨드가 없으면 `cli/serve.py` 가 서버를 시작합니다. 서브커맨드는 값을 CSV 로 쓰는 `export` 입니다. 명령마다 모듈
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
from ..runtime import viewfile
from . import export_cmd, serve

#: 명령 이름과 그 모듈입니다. `ujuboard --help` 가 이 순서로 보여 줍니다.
COMMANDS = {
    "export": export_cmd,
}

VERBOSE_HELP = (
    "Verbose: also print the traceback of an error that ends in [failed]. Can be repeated (-vv); commands with "
    "nothing more to print are unchanged. Cannot be combined with -q. Default: normal output."
)


def build_parser() -> argparse.ArgumentParser:
    """`ujuboard` 의 파서를 만듭니다. 전역 옵션은 서브커맨드의 앞과 뒤 어디에 적어도 됩니다."""
    parser = cli_args.CommandParser(
        prog="ujuboard",
        usage="%(prog)s [options] [FILE]\n       %(prog)s [options] COMMAND ...",
        description=(
            "Dashboard that shows the dependency graph and computed values of one uju model (run inputs come from the "
            "work folder's uju.toml). Without COMMAND, start the dashboard. FILE is a view file "
            f"(*{viewfile.SUFFIX}) to open with the model folder and run inputs written in it. Without FILE, the "
            "dashboard opens the same model as uju run."
        ),
    )
    cli_args.add_version_argument(parser, __version__)
    serve.add_arguments(parser)
    # `prog` 를 적지 않으면 argparse 가 위의 `usage` 전체를 서브커맨드의 이름 앞에 붙입니다.
    commands = parser.add_subparsers(dest="command", metavar="COMMAND", prog="ujuboard")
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


def parse_args(argv: list[str]) -> argparse.Namespace:
    """`ujuboard` 의 인자를 읽습니다.

    argparse 는 서브커맨드가 있는 파서의 첫 위치 인자를 언제나 서브커맨드로 읽습니다. 그래서 서브커맨드의 이름이 아닌 첫
    위치 인자는 보기 파일로 먼저 꺼냅니다.
    """
    parser = build_parser()
    argv = list(argv)
    index = cli_args.first_positional(parser, argv)
    view = argv.pop(index) if index is not None and argv[index] not in COMMANDS else None
    args = parser.parse_args(argv)
    if args.command is None:
        args.view = view
    elif view is not None:
        parser.error(f"unrecognized arguments: {view}")
    serve.refuse_options_with_a_command(parser, args)
    cli_args.resolve_directory(parser, args)
    cli_args.resolve_model(parser, args)
    cli_args.resolve_verbosity(parser, args)
    return args


def main(argv: list[str] | None = None) -> int:
    """`ujuboard` 를 실행하고 종료 코드를 반환합니다."""
    console.configure_console()
    args = parse_args(sys.argv[1:] if argv is None else argv)
    return cli_output.exit_code(lambda: _run(args), errors=(BoardError, *cli_output.EXPECTED_ERRORS))


def _run(args: argparse.Namespace) -> int:
    if args.app_dir is not None:
        board_settings.set_app_dir(args.app_dir)
    # `--model` 을 생략했어도 부릅니다. 한 프로세스가 `main()` 을 여러 번 부를 때 앞 호출의 폴더가 남지 않게 합니다.
    set_model_dir(args.model_dir)
    command = serve if args.command is None else COMMANDS[args.command]
    return command.run(args)


if __name__ == "__main__":
    raise SystemExit(main())
