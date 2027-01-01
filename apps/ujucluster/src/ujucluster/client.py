"""조정자의 HTTP API 를 부르는 클라이언트입니다. 명령줄과 에이전트가 함께 씁니다.

인증 방식은 둘입니다.

- `negotiate` 는 로그온한 계정의 Kerberos 티켓으로 토큰을 만듭니다. 조정자 앞의 nginx 가 인증 서비스로 확인합니다.
  에이전트는 LocalSystem 이라 컴퓨터 계정으로 인증합니다. 티켓은 주소의 서버 이름으로 찾습니다. 파이썬은 CNAME 을 원래
  이름으로 바꾸지 않으므로, 별칭 주소를 쓰려면 `HTTP/<별칭>` SPN 이 필요합니다.
- `header` 는 nginx 없이 조정자에 바로 접속하는 개발용입니다. nginx 가 넘기는 것과 같은 헤더에 계정을 적습니다.
"""

from __future__ import annotations

import base64
import getpass
import http.client
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from .errors import ClusterError, ConflictError, ForbiddenError, NotFoundError, UnauthorizedError

#: 요청 하나의 제한 시간(초)입니다.
TIMEOUT = 30.0

#: 계정을 적는 헤더입니다. 운영에서는 nginx 가 적고, `header` 방식에서는 클라이언트가 적습니다.
USER_HEADER = "X-Remote-User"

#: 상태를 바꾸는 요청에 붙이는 헤더입니다. 브라우저는 Windows 계정을 자동으로 붙이므로, 조정자는 이 헤더가 없는 요청을
#: 다른 사이트의 페이지가 보낸 것으로 보고 거절합니다.
REQUEST_HEADER = "X-Ujucluster-Request"

_ERRORS = {error.status: error for error in (UnauthorizedError, ForbiddenError, NotFoundError, ConflictError)}


class Client:
    """조정자 하나에 요청을 보냅니다. `user` 는 `header` 방식에서 쓸 계정이고, 비우면 지금 계정입니다."""

    def __init__(self, url: str, *, auth: str = "negotiate", user: str = "") -> None:
        if not url:
            raise ClusterError("The coordinator address is empty.\n  → Set url in ujucluster.toml.")
        self.url = url.rstrip("/")
        self.auth = auth
        self.user = user

    def get(self, path: str, **query: object) -> object:
        return self._request("GET", path, query=query)

    def post(self, path: str, body: object | None = None) -> object:
        return self._request("POST", path, {} if body is None else body)

    def put(self, path: str, body: object) -> object:
        return self._request("PUT", path, body)

    def delete(self, path: str, **query: object) -> object:
        return self._request("DELETE", path, query=query)

    def _request(self, method: str, path: str, body: object | None = None, query: dict | None = None) -> object:
        """요청 하나를 보내고 응답의 JSON 을 반환합니다. 실패한 응답은 상태 코드에 맞는 예외로 바꿉니다."""
        pairs = {name: value for name, value in (query or {}).items() if value not in (None, "", False)}
        url = f"{self.url}{path}?{urllib.parse.urlencode(pairs)}" if pairs else f"{self.url}{path}"
        headers = {"Accept": "application/json", REQUEST_HEADER: "1", **self._auth_headers()}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                payload = response.read()
        except urllib.error.HTTPError as error:
            raise _error_from(error) from None
        except (OSError, http.client.HTTPException) as error:
            reason = getattr(error, "reason", error)
            raise ClusterError(f"Cannot connect to the coordinator: {self.url} ({reason})") from None
        try:
            return json.loads(payload) if payload else None
        except ValueError:
            raise ClusterError(
                f"The answer is not from the coordinator API: {url}\n  → Check url in ujucluster.toml."
            ) from None

    def _auth_headers(self) -> dict[str, str]:
        if self.auth == "header":
            # HTTP 헤더는 latin-1 이므로 UTF-8 바이트를 한 글자씩 넣습니다. 조정자가 거꾸로 바꿉니다.
            return {USER_HEADER: (self.user or _current_account()).encode("utf-8").decode("latin-1")}
        import spnego

        host = urllib.parse.urlsplit(self.url).hostname or ""
        token = spnego.client(hostname=host, service="HTTP", protocol="negotiate").step()
        if not token:
            raise UnauthorizedError("Cannot create a Kerberos token.")
        return {"Authorization": f"Negotiate {base64.b64encode(token).decode('ascii')}"}


def _current_account() -> str:
    """이 프로세스의 Windows 계정(`DOMAIN\\user`)입니다. 다른 운영체제에서는 사용자 이름입니다."""
    user = os.environ.get("USERNAME") or getpass.getuser()
    domain = os.environ.get("USERDOMAIN")
    return f"{domain}\\{user}" if domain else user


def _error_from(response: urllib.error.HTTPError) -> ClusterError:
    """조정자의 오류 응답 `{"error": 메시지}` 를 예외로 바꿉니다.

    nginx 의 응답처럼 JSON 이 아니면 상태의 이름을 씁니다.
    """
    try:
        message = json.loads(response.read())["error"]
    except (ValueError, KeyError, TypeError):
        message = response.reason
    return _ERRORS.get(response.code, ClusterError)(f"{message} (HTTP {response.code})")
