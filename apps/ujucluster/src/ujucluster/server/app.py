"""조정자 서버를 만들고 실행합니다.

서버는 루프백에서만 요청을 받습니다. 로그인과 HTTPS 는 같은 서버의 nginx 가 맡고, nginx 는 `/ujucluster/` 의 요청을 이
서버로 넘깁니다.
"""

from __future__ import annotations

import contextlib
import functools
import logging
from collections.abc import AsyncIterator, Callable, Mapping
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .. import __version__
from ..coordinator import mail
from ..coordinator.hpcpack import PowerShellHpcPack
from ..coordinator.policy import Policy
from ..coordinator.service import Coordinator
from ..coordinator.store import Store
from ..errors import ClusterError
from ..settings import CoordinatorSettings, HpcPackSettings, Settings
from .api import agent_router, user_router
from .auth import Authenticator, ChallengeError, read_proxy_key
from .background import HpcPackExchange, repeating
from .passwords import verify_password
from .spa import STATIC_DIR, mount_spa

log = logging.getLogger(__name__)


def create_app(
    coordinator: Coordinator,
    authenticator: Authenticator,
    *,
    background: Mapping[str, Callable[[], object]] | None = None,
    static_dir: Path = STATIC_DIR,
) -> FastAPI:
    """앱을 만듭니다. `background` 는 앱이 실행되는 동안 되풀이할 일입니다(`ujucluster.server.background`)."""

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        with repeating(background or {}):
            yield

    app = FastAPI(title="ujucluster", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None)
    app.add_exception_handler(ClusterError, _error_response)
    app.include_router(user_router(coordinator, authenticator))
    app.include_router(agent_router(coordinator, authenticator))
    mount_spa(app, static_dir)
    return app


async def _error_response(_request: Request, error: ClusterError) -> JSONResponse:
    headers = {"WWW-Authenticate": error.scheme} if isinstance(error, ChallengeError) else None
    return JSONResponse({"error": str(error)}, status_code=error.status, headers=headers)


def launch(settings: Settings, *, port: int | None = None) -> None:
    """설정대로 조정자 서버를 실행합니다. 서버가 끝날 때까지 반환하지 않습니다."""
    options = settings.coordinator
    coordinator = open_coordinator(options, settings.hpcpack)
    authenticator = Authenticator(
        options.admins,
        proxy_key=None if options.dev else read_proxy_key(options.proxy_key_file),
        key_header=options.proxy_key_header,
    )
    app = create_app(coordinator, authenticator, background=_background(coordinator, settings))
    uvicorn.run(
        app,
        host=options.host,
        port=port or options.port,
        # 연결 상대가 루프백인지 확인하므로 X-Forwarded-For 로 상대의 주소를 바꾸지 않게 합니다.
        proxy_headers=False,
        log_level="warning",
        # 포트를 열지 못한 이유 같은 uvicorn 의 로그도 `serve` 의 로그 파일에 남도록 루트 로거로 보냅니다.
        log_config=None,
    )


def open_coordinator(options: CoordinatorSettings, hpcpack: HpcPackSettings) -> Coordinator:
    """설정의 DB 를 열고 조정자를 만듭니다. LDAP 주소가 있으면 자격 증명을 등록할 때 비밀번호를 확인합니다."""
    if not options.db:
        raise ClusterError("[coordinator] db is empty.\n  → Set a local path on the coordinator machine.")
    policy = Policy(
        heartbeat_timeout=options.heartbeat_timeout,
        node_loss_timeout=options.node_loss_timeout,
        dispatch_timeout=options.dispatch_timeout,
        credential_retention=options.credential_retention_days * 86400,
        require_unc=options.require_unc,
        admins=frozenset(options.admins),
        notify=bool(options.smtp_host),
        hpcpack_nodes=frozenset(name.upper() for name in hpcpack.nodes) if hpcpack.enabled else frozenset(),
        hpcpack_idle=hpcpack.idle_minutes * 60,
    )
    verify = None
    if options.ldap_url:
        verify = functools.partial(verify_password, ldap_url=options.ldap_url, upn_suffix=options.ldap_upn_suffix)
    return Coordinator(Store(options.db), policy, verify=verify)


def _background(coordinator: Coordinator, settings: Settings) -> dict[str, Callable[[], object]]:
    """설정에 맞는 되풀이할 일을 고릅니다. 키는 로그에 적을 이름입니다."""
    tasks: dict[str, Callable[[], object]] = {"Cleaning up jobs and nodes": coordinator.sweep}
    if settings.coordinator.smtp_host:
        send = functools.partial(mail.send, settings.coordinator)
        tasks["Sending completion mail"] = functools.partial(coordinator.notices.deliver, send)
    if settings.hpcpack.enabled:
        hpc = PowerShellHpcPack(settings.hpcpack.scheduler)
        tasks["Exchanging nodes with HPC Pack"] = HpcPackExchange(coordinator.sharing, hpc)
    elif forgotten := coordinator.sharing.forget():
        log.warning(
            "[hpcpack] is turned off, so the records of nodes borrowed from HPC Pack were deleted. If HPC Pack keeps "
            "using these nodes, bring them online in HPC Pack (Set-HpcNodeState -Name <node> -State Online): %s",
            ", ".join(forgotten),
        )
    return tasks
