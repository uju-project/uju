"""조정자에 접속한 사람이나 노드의 계정을 확인합니다.

같은 서버의 nginx 가 요청마다 인증 서비스(Windows 통합 인증, Kerberos)로 계정을 확인하고 `X-Remote-User` 헤더로
넘깁니다. 값은 사람이면 `DOMAIN\\user`, 노드 에이전트이면 컴퓨터 계정 `DOMAIN\\NODE01$` 입니다. nginx 는 클라이언트가
보낸 같은 이름의 헤더를 언제나 덮어씁니다. 조정자는 이 헤더를 그대로 믿으므로 다음 요청만 받습니다.

- 같은 서버에서 온 연결. 다른 PC 가 직접 접속해 계정을 지어내지 못하게 합니다.
- nginx 의 비밀값이 있는 요청. 같은 서버의 다른 프로그램도 루프백으로 접속할 수 있으므로, nginx 는 비밀값
  헤더(`[coordinator] proxy_key_header`)를 붙이고 조정자는 `[coordinator] proxy_key_file` 의 값과 비교합니다. 이 파일은
  SYSTEM 과 Administrators 만 읽을 수 있어야 합니다.

개발 모드(`[coordinator] dev = true`)는 nginx 없이 접속하므로 비밀값을 확인하지 않습니다. CLI 와 에이전트는
`auth = "header"` 로 계정 헤더를 직접 보내고, 웹 화면은 계정을 입력받습니다.
"""

from __future__ import annotations

import hmac
from collections.abc import Iterable
from pathlib import Path

from fastapi import Request

from ..client import REQUEST_HEADER, USER_HEADER
from ..errors import ClusterError, ForbiddenError, UnauthorizedError
from ..settings import DEFAULT_PROXY_KEY_HEADER, LOOPBACK_HOSTS

#: 개발 모드에서 계정 헤더가 없는 요청에 응답하는 `WWW-Authenticate` 값입니다. 웹 화면은 이 값을 보면 계정을
#: 입력받습니다.
DEV_SCHEME = "Ujucluster-Header"

#: 비밀값의 최소 글자 수입니다.
MIN_KEY_LENGTH = 16


class ChallengeError(UnauthorizedError):
    """계정 헤더가 필요합니다. `scheme` 을 `WWW-Authenticate` 응답 헤더로 보냅니다."""

    def __init__(self, message: str, scheme: str) -> None:
        super().__init__(message)
        self.scheme = scheme


class Authenticator:
    """요청의 계정을 확인합니다. 메서드를 FastAPI 의존성으로 씁니다.

    `proxy_key` 는 nginx 와 나눈 비밀값이고 `key_header` 는 그 값이 있는 헤더의 이름입니다. `proxy_key` 가 `None` 이면
    개발 모드입니다. `admins` 는 관리자 계정이고, 노드가 관리자와 같은 도메인의 컴퓨터인지 확인하는 데 씁니다.
    """

    def __init__(
        self,
        admins: Iterable[str] = (),
        *,
        proxy_key: str | None = None,
        key_header: str = DEFAULT_PROXY_KEY_HEADER,
    ) -> None:
        self._proxy_key = proxy_key
        self._key_header = key_header
        self._node_domains = {domain_of(admin) for admin in admins} - {""}

    def account(self, request: Request) -> str:
        """요청한 사람이나 컴퓨터의 계정입니다. 믿을 수 없는 요청은 거절합니다."""
        peer = request.client.host if request.client else ""
        if peer not in LOOPBACK_HOSTS:
            raise ForbiddenError(
                f"The coordinator accepts only requests that came through nginx on the same server: {peer}"
            )
        self._require_proxy_key(request)
        if request.method not in ("GET", "HEAD") and REQUEST_HEADER not in request.headers:
            # 브라우저는 다른 사이트의 페이지가 보낸 요청에도 Windows 계정을 붙입니다. 그런 페이지는 이 헤더를 붙이지
            # 못합니다.
            raise ForbiddenError(
                f"Change requests without the {REQUEST_HEADER} header are not accepted (a request sent by a page of "
                "another site)."
            )
        account = _utf8(request.headers.get(USER_HEADER, "").strip())
        if account:
            return account
        if self._proxy_key is None:
            raise ChallengeError(
                f"The {USER_HEADER} header is missing (a development connection that did not come through nginx).",
                DEV_SCHEME,
            )
        raise UnauthorizedError(
            "nginx did not pass the account.\n"
            "  → Check that nginx asks the authentication service on each request and passes the verified account "
            f"in the {USER_HEADER} header."
        )

    def node(self, request: Request) -> str:
        """요청한 노드의 이름입니다. 컴퓨터 계정에서 얻으므로 다른 노드의 이름으로 보고할 수 없습니다.

        신뢰 관계인 다른 도메인에도 같은 이름의 컴퓨터(`OTHER\\NODE01$`)가 있을 수 있으므로, 관리자와 같은 도메인의
        컴퓨터만 받습니다. 개발 모드의 에이전트는 도메인 없는 계정(`DEVPC$`)을 보내므로 도메인을 확인하지 않습니다.
        """
        account = self.account(request)
        name = node_name_of(account)
        if name is None:
            raise ForbiddenError("The agent API can be called only with a node computer account.")
        if self._proxy_key is not None and domain_of(account) not in self._node_domains:
            raise ForbiddenError(
                f"The computer is in a different domain from the admins: {account}\n"
                "  → A node must be a computer in the same domain as the accounts in [coordinator] admins."
            )
        return name

    def _require_proxy_key(self, request: Request) -> None:
        """nginx 를 거치지 않은 요청을 거절합니다. 개발 모드에서는 확인하지 않습니다."""
        if self._proxy_key is None:
            return
        given = request.headers.get(self._key_header, "")
        if not hmac.compare_digest(given.encode(), self._proxy_key.encode()):
            raise ForbiddenError(
                f"The request did not come through nginx ({self._key_header} is missing or different).\n"
                "  → If the secret was changed, restart nginx and the coordinator together."
            )


def read_proxy_key(path: str) -> str:
    """nginx 와 나눈 비밀값을 파일에서 읽습니다. 읽을 수 없거나 너무 짧으면 `ClusterError` 입니다."""
    if not path:
        raise ClusterError(
            "[coordinator] proxy_key_file is empty.\n"
            "  → Set the path of the file that holds the secret nginx adds to each request. To test without nginx, "
            "set dev = true."
        )
    try:
        # PowerShell 5.1 의 Set-Content -Encoding UTF8 은 BOM 을 붙입니다.
        key = Path(path).read_text(encoding="utf-8-sig").strip()
    except OSError as error:
        raise ClusterError(f"Cannot read [coordinator] proxy_key_file: {path} ({error})") from None
    if len(key) < MIN_KEY_LENGTH:
        raise ClusterError(
            f"The secret in [coordinator] proxy_key_file is too short (at least {MIN_KEY_LENGTH} characters): {path}"
        )
    return key


def node_name_of(account: str) -> str | None:
    """컴퓨터 계정(`DOMAIN\\NODE01$`, `NODE01$@REALM`)에서 노드 이름을 얻습니다. 컴퓨터 계정이 아니면 `None` 입니다."""
    name = account.split("\\", 1)[-1].split("@", 1)[0]
    if not name.endswith("$") or len(name) < 2:
        return None
    return name[:-1].upper()


def domain_of(account: str) -> str:
    """계정의 도메인을 비교할 수 있는 형태로 얻습니다. 도메인이 없으면 빈 문자열입니다.

    인증 서비스는 `CORP\\kim` 으로 넘기지만 관리자 목록에는 `kim@CORP.EXAMPLE` 로 적을 수도 있습니다. 둘 다 `corp`
    입니다.
    """
    account = account.strip()
    if "\\" in account:
        return account.split("\\", 1)[0].casefold()
    if "@" in account:
        return account.rsplit("@", 1)[1].split(".", 1)[0].casefold()
    return ""


def _utf8(value: str) -> str:
    """인증 서비스가 UTF-8 로 적은 계정 이름을 되돌립니다. HTTP 헤더는 latin-1 로 읽힙니다."""
    try:
        return value.encode("latin-1").decode("utf-8")
    except UnicodeError:
        return value
