"""서브커맨드 없이 실행한 `ujuboard` 입니다. 모델 하나를 여는 서버를 시작합니다."""

from __future__ import annotations

import argparse
import contextlib

from ..errors import BoardError
from . import target

#: `--host` 의 기본값입니다. 이 PC 에서만 열 수 있습니다.
_DEFAULT_HOST = "127.0.0.1"


def add_arguments(parser: argparse.ArgumentParser) -> None:
    """최상위 파서에 서버 옵션을 추가합니다."""
    parser.add_argument(
        "--host",
        default=None,
        metavar="HOST",
        help=(
            f"Host to bind. Default: {_DEFAULT_HOST}, reachable from this machine only. The board has no login: "
            "whoever can reach the address can compute and change tables."
        ),
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        metavar="PORT",
        help="Port to use. Default: a free high port chosen automatically.",
    )


def refuse_options_with_a_command(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    """서브커맨드와 함께 적은 서버 옵션은 쓰이지 않으므로 사용법 오류로 중단합니다."""
    given = [flag for flag, value in (("--host", args.host), ("--port", args.port)) if value is not None]
    if args.command is not None and given:
        parser.error(f"{', '.join(given)} only applies when the board is started, not to `{args.command}`")


def run(args: argparse.Namespace) -> int:
    """포트를 열고 모델 사본을 준비한 뒤 서버를 시작합니다."""
    # FastAPI 를 import 하는 데 약 1초가 걸려 이 명령에서만 import 합니다.
    from ..server.app import launch
    from ..server.sockets import bind

    if args.port is not None and not 1 <= args.port <= 65535:
        raise BoardError(f"The port must be 1-65535: {args.port}")
    host = args.host or _DEFAULT_HOST
    with contextlib.closing(bind(host, args.port)) as sock:
        model, view = target.open_target(args.view)
        launch(model, sock=sock, host=host, view=view)
    return 0
