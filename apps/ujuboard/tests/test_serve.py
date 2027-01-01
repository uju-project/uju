"""`ujuboard serve` 는 포트를 먼저 열고 모델 사본을 만든 뒤 서버를 실행합니다."""

from __future__ import annotations

import errno
import socket
from collections.abc import Iterator

import pytest
from boards import WorkFolder

from ujuboard.cli import target
from ujuboard.cli.main import main
from ujuboard.errors import BoardError
from ujuboard.server import app as app_module
from ujuboard.server import sockets


@pytest.fixture
def used_port() -> Iterator[int]:
    """다른 프로그램이 쓰고 있는 포트입니다."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        yield other.getsockname()[1]


# =============================================================================
# 포트
# =============================================================================
def test_a_used_port_is_refused(used_port) -> None:
    with pytest.raises(BoardError, match=f"The port is already in use: 127.0.0.1:{used_port}"):
        sockets.bind("127.0.0.1", used_port)


def test_an_omitted_port_skips_the_used_ones(used_port, monkeypatch) -> None:
    monkeypatch.setattr(sockets, "_FIRST_FREE_PORT", used_port)
    with sockets.bind("127.0.0.1", None) as sock:
        assert sock.getsockname()[1] > used_port


def test_an_omitted_port_skips_the_ones_windows_reserved(monkeypatch) -> None:
    """Windows 가 예약한 포트를 열면 접근 거부(10013)입니다."""
    first, tried = sockets._FIRST_FREE_PORT, []

    def bound(host: str, port: int) -> str:
        tried.append(port)
        if port < first + 2:
            raise OSError(10013, "An attempt was made to access a socket in a way forbidden by its access permissions")
        return "opened"

    monkeypatch.setattr(sockets, "_bound", bound)
    assert sockets.bind("127.0.0.1", None) == "opened" and tried == [first, first + 1, first + 2]


@pytest.mark.parametrize(
    "error",
    [
        socket.gaierror(socket.EAI_NONAME, "Name or service not known"),
        OSError(errno.EADDRNOTAVAIL, "Cannot assign requested address"),
    ],
)
def test_a_wrong_host_is_not_tried_on_other_ports(monkeypatch, error) -> None:
    tried = []

    def bound(host: str, port: int) -> None:
        tried.append(port)
        raise error

    monkeypatch.setattr(sockets, "_bound", bound)
    with pytest.raises(BoardError, match="Could not bind to no-such-host:"):
        sockets.bind("no-such-host", None)
    assert len(tried) == 1


@pytest.mark.parametrize("port", ["99999", "0", "-1", "used"])
def test_a_wrong_port_fails_before_the_model_is_copied(port, used_port, monkeypatch, capsys) -> None:
    monkeypatch.setattr(target, "open_target", lambda view: pytest.fail("모델 사본을 만들었습니다"))

    assert main(["serve", "--port", port.replace("used", str(used_port))]) == 1

    error = capsys.readouterr().err
    reason = f"The port is already in use: 127.0.0.1:{used_port}" if port == "used" else f"must be 1-65535: {port}"
    assert error.startswith("[failed] ") and reason in error and "Traceback" not in error


# =============================================================================
# 서버
# =============================================================================
class _Server:
    """`uvicorn.Server` 대신 쓰는 서버입니다. 요청을 받지 않고 바로 끝납니다."""

    #: Ctrl-C 를 두 번 눌렀는지와, `run` 이 `KeyboardInterrupt` 를 발생시키는지입니다.
    force_exit = False
    interrupted = False
    last: _Server

    def __init__(self, config) -> None:
        self.config = config
        type(self).last = self

    def run(self, sockets: list[socket.socket]) -> None:
        self.sockets = sockets
        if self.interrupted:
            raise KeyboardInterrupt


@pytest.fixture
def server(monkeypatch) -> type[_Server]:
    monkeypatch.setattr(_Server, "force_exit", False)
    monkeypatch.setattr(_Server, "interrupted", False)
    monkeypatch.setattr(app_module.uvicorn, "Server", _Server)
    return _Server


def _serve(work: WorkFolder, host: str = "127.0.0.1") -> int:
    return main(["serve", "--host", host])


def test_the_server_uses_the_opened_socket(work: WorkFolder, server) -> None:
    assert _serve(work) == 0
    (sock,) = server.last.sockets
    assert sock.fileno() == -1  # 서버가 끝나면 닫습니다.


def test_the_board_accepts_the_host_name_it_was_given(work: WorkFolder, server, monkeypatch) -> None:
    """`--host` 에 PC 이름을 주면 그 이름으로 연 화면의 변경 요청도 받습니다. 소켓에는 바인딩한 주소만 있습니다."""
    bind = sockets.bind
    monkeypatch.setattr(sockets, "bind", lambda host, port: bind("127.0.0.1", port))

    assert _serve(work, "MyPC") == 0

    hosts = server.last.config.app.state.hosts
    assert all(hosts.accepts(f"{name}:{hosts.port}") for name in ("mypc", "127.0.0.1", "localhost"))
    assert not hosts.accepts(f"attacker.example:{hosts.port}")


def test_one_ctrl_c_ends_normally(work: WorkFolder, server) -> None:
    server.interrupted = True
    assert _serve(work) == 0


@pytest.mark.parametrize("interrupted", [True, False])
def test_two_ctrl_c_are_an_interruption(work: WorkFolder, server, interrupted, capsys) -> None:
    """SIGINT 를 무시하는 프로세스에서는 uvicorn 이 예외 없이 반환합니다."""
    server.force_exit, server.interrupted = True, interrupted
    assert _serve(work) == 130
    assert "[failed]" in capsys.readouterr().err


def test_the_address_is_logged(work: WorkFolder, server, capsys) -> None:
    assert _serve(work) == 0
    assert "Uvicorn running on http://127.0.0.1:" in capsys.readouterr().err
