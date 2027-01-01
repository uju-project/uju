"""요청을 보낸 곳을 판정하고, 다른 웹페이지가 보낸 변경 요청을 막습니다."""

from __future__ import annotations

import getpass
import ipaddress
import os
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from urllib.parse import urlsplit

from fastapi import Request, Response
from fastapi.responses import JSONResponse

#: 인증 프록시가 계정(`DOMAIN\\name`)을 적는 헤더입니다.
USER_HEADER = "x-remote-user"
#: 프록시가 요청을 보낸 주소를 적는 헤더입니다.
_FORWARDED_HEADERS = ("x-forwarded-for", "x-real-ip", "forwarded")


# =============================================================================
# 프록시와 같은 PC
# =============================================================================
def proxy_prefix(request: Request) -> str | None:
    """reverse proxy 가 `X-Forwarded-Prefix` 에 적은 서브패스(`/uju`)입니다.

    사이트의 최상위(`/`)에 공개한 보드이면 빈 문자열이고, 프록시를 거치지 않은 요청이면 `None` 입니다.
    """
    header = request.headers.get("x-forwarded-prefix", "").strip()
    if not header:
        return None
    prefix = header.strip("/")
    return f"/{prefix}" if prefix else ""


def is_proxied(request: Request) -> bool:
    """프록시를 거친 요청인지입니다. 프록시는 보드를 다른 사람에게 공개할 때 쓰므로 이런 요청에는 읽기만 허용합니다."""
    return proxy_prefix(request) is not None


def is_local(request: Request) -> bool:
    """보드 서버와 같은 PC 의 브라우저가 보낸 요청인지 판정합니다.

    프록시가 같은 PC 에 있으면 다른 PC 의 요청도 loopback 주소에서 옵니다.
    """
    if is_proxied(request) or request.client is None:
        return False
    address = _ip_address(request.client.host)
    return address is not None and address.is_loopback


def _ip_address(text: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(text)
    except ValueError:
        return None


def remote_account(request: Request) -> str | None:
    """화면에 보일 계정입니다. 모르면 `None` 입니다. 보이기만 하고 권한을 정하지 않습니다.

    인증 프록시를 거친 요청이면 프록시가 적은 계정이고, 같은 PC 에서 연 화면이면 그 PC 에 로그인한 계정입니다.
    """
    if given := request.headers.get(USER_HEADER, "").strip():
        try:
            # HTTP 헤더는 latin-1 로 읽힙니다. 프록시가 UTF-8 로 쓴 한글 이름을 되돌립니다.
            return given.encode("latin-1").decode("utf-8")
        except UnicodeError:
            return given
    if not is_local(request) or any(request.headers.get(name) for name in _FORWARDED_HEADERS):
        return None
    try:
        name = getpass.getuser()
    except (OSError, KeyError, ImportError):
        return None
    domain = os.environ.get("USERDOMAIN")
    return f"{domain}\\{name}" if domain else name


# =============================================================================
# 보드의 주소
# =============================================================================
_LOOPBACK_NAMES = frozenset({"127.0.0.1", "localhost", "::1"})
#: 이 PC 의 모든 주소로 받는 바인딩 주소입니다.
_ANY_ADDRESSES = frozenset({"", "0.0.0.0", "::"})


@dataclass(frozen=True)
class BoardHosts:
    """이 보드의 주소들입니다. 요청의 `Host` 헤더가 이 가운데 하나여야 합니다.

    DNS 재바인딩은 공격하는 페이지의 도메인 이름을 이 PC 의 주소로 바꿔 보드에 요청을 보냅니다. 브라우저는 그 요청을
    같은 사이트의 요청으로 표시하고 응답도 그 페이지에 읽게 해 주지만, `Host` 헤더에는 그 도메인 이름이 남습니다.
    """

    names: frozenset[str]
    port: int
    #: 모든 주소로 받는 보드입니다. 다른 PC 가 IP 주소로 접속하므로 IP 주소이면 받습니다. IP 주소는 재바인딩할 수
    #: 없습니다.
    any_address: bool = False

    @classmethod
    def bound(cls, port: int, *hosts: str) -> BoardHosts:
        """`hosts` 는 `--host` 의 값과 소켓을 바인딩한 주소입니다. `--host` 에 PC 이름을 주면 둘이 다릅니다."""
        names = {host.strip("[]").lower() for host in hosts} | _LOOPBACK_NAMES
        return cls(frozenset(names - _ANY_ADDRESSES), port, any(host in _ANY_ADDRESSES for host in hosts))

    def accepts(self, header: str | None) -> bool:
        """`Host` 헤더가 이 보드의 주소인지 판정합니다. 포트를 생략한 헤더는 80 번 포트입니다."""
        return self._accepts(header, any_port=False)

    def names_it(self, header: str | None) -> bool:
        """`Host` 헤더의 이름이 이 보드의 것인지 판정합니다. 포트는 보지 않습니다.

        재바인딩한 요청은 이름이 다릅니다. 포트를 옮겨 연 보드(SSH 터널, 컨테이너의 포트 연결)는 포트만 다릅니다.
        """
        return self._accepts(header, any_port=True)

    def _accepts(self, header: str | None, *, any_port: bool) -> bool:
        address = _address(header)
        if address is None:
            return False
        name, port = address
        if not any_port and port != self.port:
            return False
        return name in self.names or (self.any_address and _ip_address(name) is not None)

    def hint(self) -> str:
        """이 보드를 여는 주소의 안내입니다."""
        if self.any_address:
            return (
                f"On this PC open http://127.0.0.1:{self.port}; on another PC open http://<IP of the board "
                f"PC>:{self.port}. To open it by PC name, pass that name to `--host` when starting the board."
            )
        name = min(self.names - _LOOPBACK_NAMES, default="127.0.0.1")
        return f"Open the board at http://{f'[{name}]' if ':' in name else name}:{self.port}."


# =============================================================================
# 다른 웹페이지의 요청
# =============================================================================
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
#: 보드 화면이 보냈거나(`same-origin`) 사용자가 주소창에서 직접 연(`none`) 요청의 `Sec-Fetch-Site` 헤더입니다.
_OWN_SITES = frozenset({"same-origin", "none"})
#: 주소에 포트를 적지 않았을 때의 포트입니다.
_DEFAULT_PORTS = {"http": 80, "https": 443}


async def refuse_other_sites(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """다른 웹페이지가 브라우저를 시켜 보낸 요청을 403 으로 막는 미들웨어입니다.

    `Host` 헤더는 읽기 요청에서도 앱의 `state.hosts` 와 비교합니다. DNS 재바인딩을 한 페이지는 응답을 읽을 수 있어서, 읽기
    요청을 받으면 모델의 소스와 값이 그 페이지로 나갑니다. 읽기 요청은 이름만 보고, 변경 요청은 포트까지 봅니다. 프록시를
    거친 요청의 `Host` 는 프록시가 정하므로 비교하지 않습니다. `X-Forwarded-Prefix` 를 스스로 붙인 요청도 그렇게 지나가지만
    읽기만 할 수 있습니다.

    브라우저에 열린 다른 페이지는 `<form method=POST>` 로 보드에 변경 요청을 보낼 수 있습니다. 그런 요청은
    :func:`_is_from_another_page` 로 구별합니다.
    """
    if request.method not in _SAFE_METHODS and _is_from_another_page(request):
        return _refused("Refused a request sent from another web page.")
    hosts: BoardHosts | None = request.app.state.hosts
    host = request.headers.get("host")
    known = hosts is None or (hosts.names_it(host) if request.method in _SAFE_METHODS else hosts.accepts(host))
    if hosts is not None and not is_proxied(request) and not known:
        return _refused(
            "Refused a request sent to a name that is not the board's address.",
            f"Host: {host}. Another web page may have resolved its own domain name to this PC's address to send it. "
            f"{hosts.hint()}",
        )
    return await call_next(request)


def _is_from_another_page(request: Request) -> bool:
    """브라우저가 보드 화면이 아닌 페이지에서 보낸 변경 요청인지 판정합니다.

    브라우저는 요청을 보낸 페이지와 받는 주소의 관계를 `Sec-Fetch-Site` 에 적습니다. 다만 `http://192.168.0.5:9920` 처럼
    HTTPS 도 이 PC 의 주소도 아닌 곳으로 보내는 요청에는 적지 않습니다. 그때는 변경 요청에 언제나 적는 `Origin` 이 요청을
    받은 주소(`http://` + `Host`)와 같은지 봅니다. 둘 다 없는 요청은 브라우저가 보낸 것이 아니므로 받습니다.

    프록시를 거친 요청의 `Host` 는 프록시가 정하므로 `Origin` 과 비교하지 않습니다. 그런 요청은 읽기만 할 수 있습니다.
    """
    site = request.headers.get("sec-fetch-site")
    if site is not None:
        return site not in _OWN_SITES
    origin = request.headers.get("origin")
    if origin is None or is_proxied(request):
        return False
    try:
        sender = urlsplit(origin)
    except ValueError:
        return True
    # 주소가 없는 페이지(sandbox 한 iframe 등)는 `null` 을 적습니다.
    if sender.scheme not in _DEFAULT_PORTS or sender.scheme != request.url.scheme:
        return True
    port = _DEFAULT_PORTS[sender.scheme]
    return _address(sender.netloc, port) != _address(request.headers.get("host"), port)


def _address(netloc: str | None, default_port: int = 80) -> tuple[str, int] | None:
    """`이름:포트` 를 이름과 포트로 나눕니다. 이름을 읽을 수 없으면 `None` 입니다."""
    try:
        address = urlsplit(f"//{netloc or ''}")
        name, port = address.hostname or "", address.port or default_port
    except ValueError:
        return None
    return (name, port) if name else None


def _refused(title: str, detail: str = "") -> JSONResponse:
    return JSONResponse({"detail": {"level": "error", "title": title, "detail": detail}}, status_code=403)
