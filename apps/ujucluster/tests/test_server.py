"""조정자 HTTP API 를 확인합니다: nginx 가 넘긴 계정, 권한, 노드의 이름, 오류 응답."""

from __future__ import annotations

from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from ujucluster.agent.keys import FileKey
from ujucluster.client import REQUEST_HEADER, USER_HEADER
from ujucluster.errors import ClusterError
from ujucluster.server import app as server_app
from ujucluster.server.app import create_app, open_coordinator
from ujucluster.server.auth import DEV_SCHEME, Authenticator, domain_of, node_name_of, read_proxy_key
from ujucluster.settings import (
    DEFAULT_PROXY_KEY_HEADER,
    AgentSettings,
    ClientSettings,
    CoordinatorSettings,
    HpcPackSettings,
    Settings,
)

ADMINS = ["corp\\admin"]
SECRET = "k" * 32

#: nginx 와 같은 서버에서 온 연결입니다. TestClient 의 기본 연결 상대는 "testclient" 입니다.
SAME_SERVER = ("127.0.0.1", 50000)

#: 아무 일도 없는 노드의 하트비트입니다.
IDLE_REPORT: dict = {"facts": {}, "tasks": [], "decrypts": [], "rewraps": []}


def _account(name: str) -> dict:
    return {USER_HEADER: name}


ALICE = _account("CORP\\alice")
BOB = _account("corp\\bob")
ADMIN = _account("corp\\admin")
NODE09 = _account("CORP\\NODE09$")


def _behind_nginx(cluster, *, key_header: str = DEFAULT_PROXY_KEY_HEADER) -> TestClient:
    """비밀값을 확인하는 운영 모드의 조정자입니다. 요청에는 비밀값을 붙이지 않습니다."""
    app = create_app(cluster.coordinator, Authenticator(ADMINS, proxy_key=SECRET, key_header=key_header))
    return TestClient(app, client=SAME_SERVER, headers={REQUEST_HEADER: "1"})


@pytest.fixture
def client(cluster) -> TestClient:
    """개발 모드의 조정자에 접속한 클라이언트입니다. 웹 화면과 CLI 처럼 변경 요청의 헤더를 언제나 붙입니다."""
    app = create_app(cluster.coordinator, Authenticator(ADMINS))
    return TestClient(app, client=SAME_SERVER, headers={REQUEST_HEADER: "1"})


@pytest.fixture
def enrollment(tmp_path) -> dict:
    """노드가 등록을 요청하는 본문입니다."""
    key = FileKey(tmp_path / "node09.pem")
    return {"public_key": key.public_key_pem(), "key_storage": "file"}


# =============================================================================
# 믿는 요청
# =============================================================================
def test_a_request_needs_an_account(client) -> None:
    response = client.get("/api/me")
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == DEV_SCHEME
    me = client.get("/api/me", headers=ADMIN).json()
    assert me["admin"] is True and me["account"] == "corp\\admin"
    assert me["notify"] is False


def test_the_account_is_trusted_only_with_the_secret_of_nginx(cluster) -> None:
    """같은 서버의 다른 프로그램도 루프백으로 접속할 수 있으므로, 비밀값이 있어야 계정을 믿습니다."""
    web = _behind_nginx(cluster)
    spoofed = web.get("/api/me", headers=ADMIN)
    assert spoofed.status_code == 403 and DEFAULT_PROXY_KEY_HEADER in spoofed.json()["error"]
    assert web.get("/api/me", headers=ADMIN | {DEFAULT_PROXY_KEY_HEADER: "x" * 32}).status_code == 403
    me = web.get("/api/me", headers=ADMIN | {DEFAULT_PROXY_KEY_HEADER: SECRET}).json()
    assert me["account"] == "corp\\admin" and me["admin"] is True


def test_nginx_without_an_account_is_not_the_development_mode(cluster) -> None:
    """계정을 입력받는 개발용 화면이 나오지 않게 `WWW-Authenticate` 없이 nginx 설정을 안내합니다."""
    missing = _behind_nginx(cluster).get("/api/me", headers={DEFAULT_PROXY_KEY_HEADER: SECRET})
    assert missing.status_code == 401 and "WWW-Authenticate" not in missing.headers
    assert "authentication service" in missing.json()["error"]


def test_the_secret_header_name_comes_from_the_settings(cluster) -> None:
    """`[coordinator] proxy_key_header` 를 바꾸면 기본 이름의 헤더는 믿지 않습니다."""
    web = _behind_nginx(cluster, key_header="X-Site-Secret")
    wrong = web.get("/api/me", headers=ADMIN | {DEFAULT_PROXY_KEY_HEADER: SECRET})
    assert wrong.status_code == 403 and "X-Site-Secret" in wrong.json()["error"]
    assert web.get("/api/me", headers=ADMIN | {"X-Site-Secret": SECRET}).json()["account"] == "corp\\admin"


def test_agents_also_need_the_secret(cluster) -> None:
    response = _behind_nginx(cluster).post("/api/agent/heartbeat", headers=NODE09, json=IDLE_REPORT)
    assert response.status_code == 403 and DEFAULT_PROXY_KEY_HEADER in response.json()["error"]


def test_other_pcs_cannot_connect_directly(cluster) -> None:
    remote = TestClient(create_app(cluster.coordinator, Authenticator(ADMINS)), client=("10.1.2.3", 50000))
    response = remote.get("/api/me", headers=ADMIN)
    assert response.status_code == 403
    assert "nginx" in response.json()["error"]


def test_changes_without_the_request_header_are_refused(cluster) -> None:
    """브라우저는 다른 사이트의 페이지가 보낸 요청에도 Windows 계정을 붙이므로, 변경 요청은 이 헤더로 구별합니다."""
    bare = TestClient(create_app(cluster.coordinator, Authenticator(ADMINS)), client=SAME_SERVER)
    assert bare.get("/api/me", headers=ADMIN).status_code == 200
    refused = bare.put("/api/nodes/NODE01/state", json={"state": "drain"}, headers=ADMIN)
    assert refused.status_code == 403 and REQUEST_HEADER in refused.json()["error"]


def test_a_korean_account_name_is_read_as_utf8(client) -> None:
    me = client.get("/api/me", headers={USER_HEADER: "CORP\\홍길동".encode()}).json()
    assert me["account"] == "CORP\\홍길동"


# =============================================================================
# 계정과 노드의 이름
# =============================================================================
@pytest.mark.parametrize(
    ("account", "name"),
    [("CORP\\node01$", "NODE01"), ("NODE01$@CORP.EXAMPLE", "NODE01"), ("CORP\\alice", None), ("CORP\\$", None)],
)
def test_the_node_name_is_the_computer_account(account: str, name: str | None) -> None:
    assert node_name_of(account) == name


@pytest.mark.parametrize(
    ("account", "domain"),
    [("CORP\\kim", "corp"), ("kim@corp.example", "corp"), (" corp\\kim ", "corp"), ("kim", "")],
)
def test_the_domain_of_an_account(account: str, domain: str) -> None:
    assert domain_of(account) == domain


def test_only_a_computer_account_uses_the_agent_api(client, enrollment) -> None:
    assert client.post("/api/agent/enroll", json=enrollment, headers=ALICE).status_code == 403
    enrolled = client.post("/api/agent/enroll", json=enrollment, headers=_account("CORP\\node09$")).json()
    assert enrolled["name"] == "NODE09" and enrolled["status"] == "pending"
    report = IDLE_REPORT | {"facts": {"cores": 8}}
    beat = client.post("/api/agent/heartbeat", json=report, headers=NODE09).json()
    assert beat == {"approved": False, "start": [], "cancel": [], "stale": [], "rewrap": []}


def test_nodes_must_be_computers_of_the_admins_domain(cluster, enrollment) -> None:
    """신뢰 관계인 다른 도메인의 같은 이름 컴퓨터를 승인된 노드로 받지 않습니다."""
    agent = _behind_nginx(cluster)
    agent.headers[DEFAULT_PROXY_KEY_HEADER] = SECRET

    def beat(account: str):
        return agent.post("/api/agent/heartbeat", json=IDLE_REPORT, headers=_account(account))

    assert agent.post("/api/agent/enroll", json=enrollment, headers=NODE09).status_code == 200
    other = beat("OTHER\\NODE09$")
    assert other.status_code == 403 and "domain" in other.json()["error"]
    assert beat("NODE09$").status_code == 403
    assert beat("corp\\node09$").status_code == 200


# =============================================================================
# 라우트
# =============================================================================
def test_a_job_over_http(client, cluster) -> None:
    cluster.add_node("NODE01")
    assert client.put("/api/credentials", json={"password": "pw"}, headers=ALICE).json()["valid"] is True
    job = client.post("/api/jobs", json={"work_dir": "/share/w", "node_count": 1}, headers=ALICE).json()
    assert job["state"] == "queued"
    path = f"/api/jobs/{job['id']}"
    assert client.get(path, headers=BOB).json()["work_dir"] == "/share/w"
    assert [row["id"] for row in client.get("/api/jobs?mine=true", headers=ALICE).json()] == [job["id"]]
    assert client.get("/api/jobs?mine=true", headers=ADMIN).json() == []

    assert client.post(f"{path}/cancel", headers=BOB).status_code == 403
    assert client.post(f"{path}/cancel", headers=ALICE).json()["state"] == "canceled"
    assert client.post(f"{path}/requeue", headers=ALICE).json()["state"] == "queued"
    conflict = client.post(f"{path}/requeue", headers=ALICE)
    assert conflict.status_code == 409 and "run again" in conflict.json()["error"]
    assert client.get("/api/jobs/9999", headers=ALICE).status_code == 404


def test_the_priority_of_a_job(client, cluster) -> None:
    job = client.post("/api/jobs", json={"work_dir": "/share/w", "node_count": 1}, headers=ALICE).json()

    def change(priority: str, account: dict = ALICE):
        return client.put(f"/api/jobs/{job['id']}/priority", json={"priority": priority}, headers=account)

    assert change("Highest", BOB).status_code == 403
    assert change("Highest").json()["priority"] == "Highest"
    unknown = change("urgent")
    assert unknown.status_code == 400 and "Unknown priority" in unknown.json()["error"]
    client.post(f"/api/jobs/{job['id']}/cancel", headers=ALICE)
    assert change("Lowest").status_code == 409, "끝난 작업의 우선순위는 바꾸지 못합니다."
    client.post(f"/api/jobs/{job['id']}/requeue", headers=ALICE)
    assert change("Lowest").status_code == 200


def test_only_an_admin_manages_nodes(client, cluster) -> None:
    cluster.add_node("NODE01")
    offline = {"state": "offline"}
    assert client.put("/api/nodes/NODE01/state", json=offline, headers=ALICE).status_code == 403
    assert client.put("/api/nodes/NODE01/state", json=offline, headers=ADMIN).json()["status"] == "offline"
    assert client.get("/api/audit-events", headers=ALICE).status_code == 403
    events = [row["event"] for row in client.get("/api/audit-events", headers=ADMIN).json()]
    assert "node_state" in events and "node_approve" in events
    assert client.delete("/api/nodes/NODE01", headers=ADMIN).json() == {"deleted": "NODE01"}
    assert client.get("/api/nodes", headers=ALICE).json() == []


def test_the_web_ui_is_served_from_its_folder(cluster, tmp_path) -> None:
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<div id=root></div>", encoding="utf-8")
    (static / "assets" / "index-abc.js").write_text("console.log(1)", encoding="utf-8")
    (static / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    web = TestClient(create_app(cluster.coordinator, Authenticator(), static_dir=static))
    page = web.get("/")
    assert page.status_code == 200 and "root" in page.text
    assert page.headers["cache-control"] == "no-cache"
    assert web.get("/assets/index-abc.js").text == "console.log(1)"
    assert web.get("/favicon.svg").status_code == 200


def test_a_web_ui_that_was_not_built_says_how_to_build_it(cluster, tmp_path) -> None:
    response = TestClient(create_app(cluster.coordinator, Authenticator(), static_dir=tmp_path)).get("/")
    assert response.status_code == 503
    assert "npm run build" in response.text


# =============================================================================
# 서버 시작
# =============================================================================
def test_the_secret_file(tmp_path) -> None:
    with pytest.raises(ClusterError, match="proxy_key_file"):
        read_proxy_key("")
    with pytest.raises(ClusterError, match="Cannot read"):
        read_proxy_key(str(tmp_path / "missing.key"))
    key = tmp_path / "proxy.key"
    key.write_text("short", encoding="utf-8")
    with pytest.raises(ClusterError, match="too short"):
        read_proxy_key(str(key))
    key.write_text("k" * 43 + "\n", encoding="utf-8")
    assert read_proxy_key(str(key)) == "k" * 43
    key.write_text("k" * 43 + "\r\n", encoding="utf-8-sig")
    assert read_proxy_key(str(key)) == "k" * 43, "PowerShell 5.1 이 쓴 BOM 은 비밀값이 아닙니다."


def _settings(tmp_path: Path, *, hpcpack: HpcPackSettings | None = None, **coordinator: object) -> Settings:
    options = CoordinatorSettings(db=str(tmp_path / "c.db"), admins=["CORP\\admin"], require_unc=False, **coordinator)
    return Settings(
        tmp_path / "ujucluster.toml", ClientSettings(), options, AgentSettings(), hpcpack or HpcPackSettings()
    )


def test_the_port_opens_only_with_the_secret_unless_dev(tmp_path, monkeypatch) -> None:
    opened: list[dict] = []
    monkeypatch.setattr(uvicorn, "run", lambda _app, **options: opened.append(options))
    with pytest.raises(ClusterError, match="proxy_key_file"):
        server_app.launch(_settings(tmp_path))
    assert opened == []

    server_app.launch(_settings(tmp_path, dev=True), port=9000)
    [options] = opened
    assert options["host"] == "127.0.0.1" and options["port"] == 9000


def test_the_nodes_of_hpc_pack_are_shared_only_when_enabled(tmp_path) -> None:
    hpcpack = HpcPackSettings(enabled=True, scheduler="HN", nodes=["node01"], idle_minutes=2)
    options = _settings(tmp_path).coordinator
    policy = open_coordinator(options, hpcpack).policy
    assert policy.hpcpack_nodes == {"NODE01"} and policy.hpcpack_idle == 120
    hpcpack.enabled = False
    assert open_coordinator(options, hpcpack).policy.hpcpack_nodes == frozenset()
