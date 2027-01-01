"""HTTP 클라이언트가 보내는 요청과, 실패한 응답을 바꾼 예외를 확인합니다."""

from __future__ import annotations

import http.server
import sys
import threading
import types
from collections.abc import Iterator

import pytest

from ujucluster import client as client_module
from ujucluster.client import REQUEST_HEADER, Client
from ujucluster.errors import ClusterError, ConflictError, ForbiddenError, NotFoundError, UnauthorizedError


class FakeServer:
    """정해 둔 상태 코드와 내용으로 응답하는 HTTP 서버입니다. 받은 요청은 `requests` 에 모읍니다.

    `status` 가 0 이면 응답하지 않고 연결을 끊습니다.
    """

    def __init__(self) -> None:
        self.status = 200
        self.body = b"{}"
        self.requests: list[tuple[str, str, dict[str, str], bytes]] = []
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def handle_any(self) -> None:
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                fake.requests.append((self.command, self.path, dict(self.headers), body))
                if fake.status:
                    self.send_response(fake.status)
                    self.send_header("Content-Length", str(len(fake.body)))
                    self.end_headers()
                    self.wfile.write(fake.body)

            do_GET = do_POST = do_PUT = do_DELETE = handle_any

            def log_message(self, *_args) -> None:
                pass

        self.http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.http.server_port}/ujucluster"


@pytest.fixture
def fake() -> Iterator[FakeServer]:
    server = FakeServer()
    thread = threading.Thread(target=server.http.serve_forever, daemon=True)
    thread.start()
    yield server
    server.http.shutdown()
    server.http.server_close()
    thread.join(timeout=5)


def test_a_request_keeps_the_sub_path_and_drops_empty_options(fake: FakeServer) -> None:
    client = Client(f"{fake.url}/", auth="header", user="CORP\\alice")
    fake.body = b'{"id": 1}'
    assert client.get("/api/jobs", mine=True, state="", limit=None) == {"id": 1}
    assert client.post("/api/jobs/1/cancel") == {"id": 1}
    fake.body = b""
    assert client.put("/api/jobs/1/priority", {"priority": "Low"}) is None

    sent = [(method, path, body) for method, path, _headers, body in fake.requests]
    assert sent == [
        ("GET", "/ujucluster/api/jobs?mine=True", b""),
        ("POST", "/ujucluster/api/jobs/1/cancel", b"{}"),
        ("PUT", "/ujucluster/api/jobs/1/priority", b'{"priority": "Low"}'),
    ]
    for _method, _path, headers, _body in fake.requests:
        assert headers["X-Remote-User"] == "CORP\\alice" and headers[REQUEST_HEADER] == "1"


def test_negotiate_sends_a_ticket_for_the_host_of_the_url(fake: FakeServer, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[dict] = []

    def security_context(**options: str) -> types.SimpleNamespace:
        asked.append(options)
        return types.SimpleNamespace(step=lambda: b"ticket")

    monkeypatch.setitem(sys.modules, "spnego", types.SimpleNamespace(client=security_context))
    Client(fake.url).get("/api/me")
    assert asked == [{"hostname": "127.0.0.1", "service": "HTTP", "protocol": "negotiate"}]
    [(_method, _path, headers, _body)] = fake.requests
    assert headers["Authorization"] == "Negotiate dGlja2V0" and "X-Remote-User" not in headers


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, ClusterError),
        (401, UnauthorizedError),
        (403, ForbiddenError),
        (404, NotFoundError),
        (409, ConflictError),
        (502, ClusterError),
    ],
)
def test_a_failed_response_becomes_an_error(fake: FakeServer, status: int, error: type[ClusterError]) -> None:
    client = Client(fake.url, auth="header")
    fake.status, fake.body = status, b'{"error": "The job has already ended."}'
    with pytest.raises(error) as raised:
        client.get("/api/jobs/1")
    assert type(raised.value) is error
    assert str(raised.value) == f"The job has already ended. (HTTP {status})"
    fake.body = b"<html>nginx</html>"
    with pytest.raises(error, match=rf"^\w.* \(HTTP {status}\)$"):
        client.get("/api/jobs/1")


def test_a_wrong_address_is_named(fake: FakeServer, monkeypatch: pytest.MonkeyPatch) -> None:
    client = Client(fake.url, auth="header")
    fake.body = b"<html>another site</html>"
    with pytest.raises(ClusterError, match=r"not from the coordinator API: .*/ujucluster/api/me[\s\S]*Check url"):
        client.get("/api/me")
    fake.status = 0
    with pytest.raises(ClusterError, match="Cannot connect to the coordinator: http"):
        client.get("/api/me")
    with pytest.raises(ClusterError, match="Cannot connect to the coordinator: http://127.0.0.1:9 "):
        Client("http://127.0.0.1:9", auth="header").get("/api/me")
    with pytest.raises(ClusterError, match="The coordinator address is empty"):
        Client("")


def test_the_current_account_is_the_windows_account(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("USERNAME", "alice")
    monkeypatch.setenv("USERDOMAIN", "CORP")
    assert client_module._current_account() == "CORP\\alice"
    monkeypatch.delenv("USERDOMAIN")
    assert client_module._current_account() == "alice"


def test_a_korean_account_reaches_the_coordinator(server: str) -> None:
    """HTTP 헤더는 latin-1 만 담으므로 계정을 바꿔서 보내고, 조정자가 거꾸로 바꿉니다."""
    assert Client(server, auth="header", user="CORP\\홍길동").get("/api/me")["account"] == "CORP\\홍길동"
