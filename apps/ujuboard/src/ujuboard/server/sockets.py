"""서버가 받을 소켓을 엽니다."""

from __future__ import annotations

import errno
import os
import socket

from ..errors import BoardError

#: 포트를 고를 때 시작하는 번호입니다. 등록하지 않고 쓰는 포트의 범위입니다.
_FIRST_FREE_PORT = 49152


def bind(host: str, port: int | None) -> socket.socket:
    """`host` 의 `port` 에 바인딩한 소켓입니다. `port` 가 `None` 이면 빈 포트를 고릅니다. 열지 못하면 `BoardError`
    입니다.

    모델 사본을 만들기 전에 소켓을 엽니다. 사본을 만드는 수십 초 뒤에야 쓰고 있는 포트라고 알리거나, 그동안 다른
    프로그램이 포트를 가져가지 않습니다.
    """
    if port is not None:
        try:
            return _bound(host, port)
        except OSError as error:
            raise BoardError(_failure(host, port, error)) from error
    for candidate in range(_FIRST_FREE_PORT, 65536):
        try:
            return _bound(host, candidate)
        except OSError as error:
            # 쓰고 있는 포트와 Windows 가 예약한 포트는 건너뜁니다. 주소가 틀렸으면 다른 포트로도 열 수 없습니다.
            if _is_address_error(error):
                raise BoardError(_failure(host, candidate, error)) from error
    raise BoardError(f"No free port found: {host} {_FIRST_FREE_PORT}-65535")


def _bound(host: str, port: int) -> socket.socket:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    # Windows 는 다른 프로그램이 모든 주소(`0.0.0.0`)로 쓰는 포트에도 특정 주소로 바인딩할 수 있으므로 먼저 접속해
    # 봅니다.
    with socket.socket(family, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.2)
        if probe.connect_ex((host, port)) == 0:
            raise OSError(errno.EADDRINUSE, f"address already in use: {host}:{port}")
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        # Windows 에서 이 옵션을 켜면 쓰고 있는 포트에도 바인딩합니다.
        if os.name != "nt":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind((host, port))
    except BaseException:
        sock.close()
        raise
    return sock


def _is_address_error(error: OSError) -> bool:
    """포트와 상관없이 `host` 가 틀린 실패인지 판정합니다."""
    return isinstance(error, socket.gaierror) or error.errno in (errno.EADDRNOTAVAIL, errno.EAFNOSUPPORT)


def _failure(host: str, port: int, error: OSError) -> str:
    if error.errno == errno.EADDRINUSE:
        return (
            f"The port is already in use: {host}:{port}\n"
            "  → Pass another --port or omit --port. When omitted, a free high port is chosen."
        )
    return f"Could not bind to {host}:{port}: {error.strerror or error}\n  → Check --host and --port."
