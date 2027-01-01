"""보드는 요청을 보낸 곳을 보고 답합니다. 다른 웹페이지의 변경 요청은 막고, 프록시를 거친 화면은 읽기만 합니다."""

from __future__ import annotations

import getpass

import pytest
from boards import Board, WorkFolder
from starlette.requests import Request

from ujuboard import __version__
from ujuboard.server.origins import BoardHosts, remote_account

PROXIED = {"X-Forwarded-Prefix": "/board"}
#: 보드를 사이트의 최상위에 공개한 프록시의 헤더입니다.
PROXIED_ROOT = {"X-Forwarded-Prefix": "/"}


# =============================================================================
# 계정
# =============================================================================
def _account(headers: dict[str, str], host: str = "127.0.0.1") -> str | None:
    raw = [(name.lower().encode("latin-1"), value.encode("latin-1")) for name, value in headers.items()]
    return remote_account(Request({"type": "http", "headers": raw, "client": (host, 50000)}))


@pytest.mark.parametrize("account", ["CORP\\alice", "CORP\\홍길동"])
def test_the_proxy_writes_the_account(account) -> None:
    """프록시는 계정을 UTF-8 로 쓰고, HTTP 헤더는 latin-1 로 읽힙니다."""
    assert _account({"X-Remote-User": account.encode().decode("latin-1"), **PROXIED}) == account


def test_a_screen_on_this_pc_shows_the_login_account(monkeypatch) -> None:
    monkeypatch.setattr(getpass, "getuser", lambda: "alice")
    monkeypatch.setenv("USERDOMAIN", "DEV")
    assert _account({}) == "DEV\\alice"
    monkeypatch.delenv("USERDOMAIN")
    assert _account({}) == "alice"


@pytest.mark.parametrize("headers", [PROXIED, PROXIED_ROOT, {"X-Forwarded-For": "10.0.0.7"}, {"X-Real-IP": "10.0.0.7"}])
def test_a_proxy_without_an_account_shows_none(headers) -> None:
    assert _account(headers) is None


def test_another_pc_shows_no_account() -> None:
    assert _account({}, host="10.0.0.7") is None


def test_the_screen_asks_for_the_account_and_the_version(board: Board) -> None:
    shown = board.get("/api/me", headers={"X-Remote-User": "CORP\\alice"}).json()
    assert shown == {"account": "CORP\\alice", "version": __version__}


# =============================================================================
# 읽기 전용 화면
# =============================================================================
@pytest.mark.parametrize("headers", [PROXIED, PROXIED_ROOT], ids=["subpath", "root"])
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/model/compute"),
        ("POST", "/api/inputs"),
        ("POST", "/api/inputs/reset"),
        ("GET", "/api/policy-files"),
        ("POST", "/api/view-file"),
        ("GET", "/api/tables"),
        ("GET", "/api/tables/tbl"),
        ("POST", "/api/tables/save"),
        ("POST", "/api/tables/open-folder"),
        ("POST", "/api/tables/tbl/undo"),
        ("POST", "/api/tables/tbl/apply"),
        ("DELETE", "/api/tables/tbl/edits"),
    ],
)
def test_a_proxied_screen_cannot_change_or_see_folders(board: Board, method, path, headers) -> None:
    assert board.request(method, path, headers=headers).status_code == 403


def test_a_proxied_screen_reads_the_values(board: Board) -> None:
    board.compute()
    assert board.get("/api/variables/a/value", headers=PROXIED).status_code == 200


# =============================================================================
# 다른 웹페이지
# =============================================================================
@pytest.mark.parametrize("site", ["cross-site", "same-site"])
def test_changes_from_another_page_are_refused(board: Board, site) -> None:
    headers = {"Sec-Fetch-Site": site}
    refused = board.post("/api/model/compute", json={}, headers=headers)
    assert refused.status_code == 403 and "another web page" in refused.json()["detail"]["title"]
    assert board.get("/api/model", headers=headers).status_code == 200


@pytest.mark.parametrize("site", ["same-origin", "none"])
def test_changes_from_the_board_are_accepted(board: Board, site) -> None:
    assert board.post("/api/model/compute", json={}, headers={"Sec-Fetch-Site": site}).status_code == 200


#: 모든 주소로 연 보드에 다른 PC 가 접속하는 주소입니다. 브라우저는 이런 주소로 보내는 요청에 `Sec-Fetch-Site` 를 적지
#: 않습니다.
OPEN_ADDRESS = "192.168.0.5:9920"


@pytest.fixture
def open_board(work: WorkFolder) -> Board:
    """모든 주소로 연 보드입니다."""
    return Board(work.app(hosts=BoardHosts.bound(9920, "0.0.0.0")), base_url=f"http://{OPEN_ADDRESS}")


@pytest.mark.parametrize(
    "origin",
    [
        "http://attacker.example",
        f"http://{OPEN_ADDRESS.replace('9920', '8000')}",
        "http://192.168.0.6:9920",
        f"https://{OPEN_ADDRESS}",
        "null",
        "http://[bad",
    ],
)
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", "/api/model/compute"),
        ("POST", "/api/inputs/reset"),
        ("POST", "/api/tables/save"),
        ("POST", "/api/tables/tbl/apply"),
        ("POST", "/api/tables/tbl/undo"),
        ("DELETE", "/api/tables/tbl/edits"),
    ],
)
def test_changes_from_another_page_are_refused_without_the_site_header(open_board: Board, method, path, origin) -> None:
    refused = open_board.request(method, path, headers={"Origin": origin})
    assert refused.status_code == 403 and "another web page" in refused.json()["detail"]["title"]


def test_changes_from_the_board_are_accepted_without_the_site_header(open_board: Board) -> None:
    for origin in (f"http://{OPEN_ADDRESS}", f"HTTP://{OPEN_ADDRESS}"):
        assert open_board.post("/api/model/compute", json={}, headers={"Origin": origin}).status_code == 200
    # 브라우저가 아닌 프로그램은 두 헤더를 모두 적지 않습니다.
    assert open_board.post("/api/model/compute", json={}).status_code == 200


def test_the_site_header_decides_when_the_browser_writes_it(open_board: Board) -> None:
    """HTTPS 프록시 없이도 `127.0.0.1` 로 연 화면의 요청에는 `Sec-Fetch-Site` 가 있습니다. 그때는 그 값만 봅니다."""
    other = {"Origin": "http://attacker.example", "Host": "127.0.0.1:9920"}
    own = open_board.post("/api/model/compute", json={}, headers={**other, "Sec-Fetch-Site": "same-origin"})
    assert own.status_code == 200
    cross = {"Origin": f"http://{OPEN_ADDRESS}", "Sec-Fetch-Site": "cross-site"}
    assert open_board.post("/api/model/compute", json={}, headers=cross).status_code == 403


def test_port_80_is_omitted_in_both_headers(work: WorkFolder) -> None:
    board = Board(work.app(hosts=BoardHosts.bound(80, "0.0.0.0")), base_url="http://192.168.0.5")
    assert board.post("/api/model/compute", json={}, headers={"Origin": "http://192.168.0.5"}).status_code == 200
    assert board.post("/api/model/compute", json={}, headers={"Origin": "http://192.168.0.5:80"}).status_code == 200
    assert board.post("/api/model/compute", json={}, headers={"Origin": "http://192.168.0.5:8080"}).status_code == 403
    # 같은 PC 의 HTTPS 서비스는 주소에 포트가 없어도 다른 출처입니다.
    assert board.post("/api/model/compute", json={}, headers={"Origin": "https://192.168.0.5"}).status_code == 403


def test_a_proxied_request_is_not_compared_with_the_host_the_proxy_wrote(open_board: Board) -> None:
    """프록시가 `Host` 를 바꿔 쓰면 보드 화면의 `Origin` 과 다릅니다. 읽기 전용이라는 답은 전과 같습니다."""
    headers = {**PROXIED, "Origin": "http://board.example", "Host": "127.0.0.1:9920"}
    refused = open_board.post("/api/model/compute", json={}, headers=headers)
    assert refused.status_code == 403 and "Read-only mode" in refused.json()["detail"]["title"]


def test_requests_to_another_host_name_are_refused(work: WorkFolder) -> None:
    """DNS 재바인딩을 한 페이지의 요청은 같은 사이트의 요청으로 표시되지만 `Host` 에 그 도메인 이름이 있습니다.

    그 페이지는 응답도 읽을 수 있으므로 읽기 요청도 막습니다.
    """
    board = Board(work.app(hosts=BoardHosts.bound(9920, "127.0.0.1")), base_url="http://127.0.0.1:9920")
    rebound = {"Host": "attacker.example:9920", "Sec-Fetch-Site": "same-origin"}

    refused = board.post("/api/model/compute", json={}, headers=rebound)

    assert refused.status_code == 403
    detail = refused.json()["detail"]["detail"]
    assert "Host: attacker.example:9920" in detail and "http://127.0.0.1:9920" in detail
    assert board.get("/api/model", headers=rebound).status_code == 403
    assert board.get("/", headers=rebound).status_code == 403
    assert board.get("/api/model", headers={"Host": "localhost:9920"}).status_code == 200
    # 포트를 옮겨 연 보드는 전과 같이 읽을 수 있고 바꾸지는 못합니다.
    assert board.get("/api/model", headers={"Host": "localhost:9000"}).status_code == 200
    assert board.post("/api/model/compute", json={}, headers={"Host": "localhost:9000"}).status_code == 403
    assert board.post("/api/model/compute", json={}, headers={"Host": "localhost:9920"}).status_code == 200
    # 프록시를 거친 요청의 `Host` 는 프록시가 정합니다.
    assert board.get("/api/model", headers={**PROXIED, "Host": "board.example"}).status_code == 200


def test_the_addresses_of_a_board() -> None:
    hosts = BoardHosts.bound(9920, "127.0.0.1")
    assert all(hosts.accepts(host) for host in ("127.0.0.1:9920", "LOCALHOST:9920", "[::1]:9920"))
    others = ("attacker.example:9920", "127.0.0.1:9921", "10.0.0.5:9920", "127.0.0.1", None)
    assert not any(hosts.accepts(host) for host in others)


def test_port_80_is_omitted_by_the_browser() -> None:
    hosts = BoardHosts.bound(80, "mypc")
    assert hosts.accepts("mypc") and hosts.accepts("mypc:80") and not hosts.accepts("other")


def test_a_board_on_every_address_accepts_ip_addresses_only() -> None:
    hosts = BoardHosts.bound(9920, "0.0.0.0")
    assert hosts.accepts("10.0.0.5:9920") and hosts.accepts("[fe80::1]:9920")
    assert not hosts.accepts("attacker.example:9920")


def test_the_hint_is_an_address_that_opens_the_board() -> None:
    assert BoardHosts.bound(9920, "127.0.0.1").hint() == "Open the board at http://127.0.0.1:9920."
    assert BoardHosts.bound(9920, "mypc", "10.0.0.3").hint() == "Open the board at http://10.0.0.3:9920."
    anywhere = BoardHosts.bound(9920, "0.0.0.0").hint()
    assert "http://<IP of the board PC>:9920" in anywhere and "`--host`" in anywhere


# =============================================================================
# 화면
# =============================================================================
@pytest.fixture
def screen(work: WorkFolder, tmp_path, monkeypatch) -> Board:
    """빌드한 화면이 있는 보드입니다."""
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "assets" / "index-abc.js").write_text("run()", encoding="utf-8")
    (static / "index.html").write_text("<html><head></head></html>", encoding="utf-8")
    monkeypatch.setattr("ujuboard.server.app._STATIC_DIR", static)
    return work.open()


def test_the_screen_knows_its_subpath_and_that_it_is_read_only(screen: Board) -> None:
    assert '<head><base href="/"></head>' in screen.get("/").text
    proxied = screen.get("/some/page", headers=PROXIED).text
    assert '<base href="/board/">' in proxied and "__UJU_READONLY__=true" in proxied
    at_root = screen.get("/", headers=PROXIED_ROOT).text
    assert '<base href="/">' in at_root and "__UJU_READONLY__=true" in at_root
    assert screen.get("/assets/index-abc.js").text == "run()"


def test_files_outside_the_screen_are_not_sent(screen: Board) -> None:
    assert "<base" in screen.get("/..%2Fuju.toml").text


def test_a_screen_that_is_not_built_says_how_to_build_it(work: WorkFolder, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr("ujuboard.server.app._STATIC_DIR", tmp_path / "none")
    missing = work.open().get("/")
    assert missing.status_code == 503 and "npm run build" in missing.json()["detail"]
