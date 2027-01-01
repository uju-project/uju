"""`serve` 명령입니다. 조정자 서버를 실행합니다. 보통 Windows 서비스로 등록해 실행합니다."""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from uju.cli import output

from ..settings import CONFIG_NAME, DEFAULT_PORT, load
from .service import log_to, logging_failure

#: 로그 파일의 이름입니다. DB 와 같은 폴더에 씁니다.
LOG_NAME = "coordinator.log"

log = logging.getLogger(__name__)


def register(sub: argparse._SubParsersAction) -> None:
    """`serve` 의 서브파서를 만듭니다."""
    serve = sub.add_parser(
        "serve",
        help="Run the coordinator server (a service on the coordinator machine)",
        description=(
            f"Starts the coordinator server. It reads the [coordinator] section of {CONFIG_NAME} (db, admins), serves "
            "the web UI and the HTTP API on 127.0.0.1, and manages the job queue and node states. Other PCs come in "
            "through nginx on the same server, and nginx passes the account. It does not return until it ends and is "
            f"usually started as a Windows service wrapped with NSSM. Logs also go to {LOG_NAME} in the folder of the "
            "db."
        ),
    )
    serve.add_argument(
        "--port", type=int, metavar="PORT", help=f"Port. Default: [coordinator] port, or else {DEFAULT_PORT}."
    )


def run(args: argparse.Namespace) -> int:
    """서버가 끝날 때까지 반환하지 않습니다."""
    from ..server.app import launch

    settings = load(args.app_dir)
    options = settings.coordinator
    if options.db:
        # db 를 비워 두면 로그의 폴더도 정할 수 없습니다. 비어 있다는 안내는 `launch` 가 합니다.
        log_to(Path(options.db).with_name(LOG_NAME))
    output.narrate(f"Starting the coordinator: {options.host}:{args.port or options.port}")
    if settings.hpcpack.enabled:
        log.info("Sharing nodes with HPC Pack (%s): %s", settings.hpcpack.scheduler, ", ".join(settings.hpcpack.nodes))
    if options.dev:
        # 개발 모드에서는 같은 PC 의 모든 프로그램이 다른 계정으로 접속할 수 있습니다.
        log.warning(
            "Development mode (dev = true). The nginx secret is not checked and X-Remote-User is trusted as is."
        )
    with logging_failure("coordinator"):
        launch(settings, port=args.port)
    return 0
