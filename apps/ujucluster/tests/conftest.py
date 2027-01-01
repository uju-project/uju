"""ujucluster 테스트가 함께 쓰는 픽스처입니다."""

from __future__ import annotations

import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn
from fakecluster import ALICE, Cluster

from uju import config as uju_config
from ujucluster.server.app import create_app
from ujucluster.server.auth import Authenticator


@pytest.fixture(autouse=True)
def fresh_uju_settings() -> Iterator[None]:
    """uju 의 작업 폴더와 모델 폴더 설정을 비운 상태에서 테스트를 시작하고, 끝나면 다시 비웁니다.

    두 값은 프로세스 전체가 함께 씁니다. 같은 프로세스에서 먼저 실행된 테스트가 남긴 `--model` 이 있으면 모델이 없는
    작업 폴더의 테스트가 그 모델을 찾습니다.
    """
    uju_config.set_app_root(None)
    uju_config.set_model_dir(None)
    yield
    uju_config.set_app_root(None)
    uju_config.set_model_dir(None)


@pytest.fixture
def cluster(tmp_path: Path) -> Cluster:
    """노드가 없는 조정자입니다."""
    folder = tmp_path / "keys"
    folder.mkdir()
    return Cluster(folder)


@pytest.fixture
def one_node(cluster: Cluster) -> Cluster:
    """노드 NODE01 을 승인하고 ALICE 가 자격 증명 `pw` 를 등록한 조정자입니다."""
    cluster.add_node("NODE01")
    cluster.coordinator.credentials.register(ALICE, "pw")
    return cluster


@pytest.fixture
def two_nodes(cluster: Cluster) -> Cluster:
    """노드 NODE01 과 NODE02 를 승인하고 ALICE 가 자격 증명 `pw` 를 등록한 조정자입니다."""
    cluster.add_node("NODE01")
    cluster.add_node("NODE02")
    cluster.coordinator.credentials.register(ALICE, "pw")
    return cluster


@pytest.fixture
def server(cluster: Cluster) -> Iterator[str]:
    """`cluster` 의 HTTP 서버를 개발 모드로 시작하고 그 주소를 반환합니다."""
    with socket.create_server(("127.0.0.1", 0)) as sock:
        app = create_app(cluster.coordinator, Authenticator())
        instance = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        thread = threading.Thread(target=instance.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        while not instance.started:
            assert thread.is_alive(), "서버가 시작하지 못했습니다"
            time.sleep(0.02)
        yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        instance.should_exit = True
        thread.join(timeout=5)
