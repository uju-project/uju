"""에이전트가 하트비트마다 보고하는 노드의 사실입니다: 코어 수, 메모리, uju 와 에이전트의 버전."""

from __future__ import annotations

import logging
import os
import re
import subprocess
import time

from uju.console import child_io_env
from uju.machine import physical_memory

from .. import __version__
from ..errors import ClusterError

#: 노드의 uju 버전을 다시 읽는 간격(초)입니다. uju 를 새로 배포하면 이 시간 안에 반영됩니다.
VERSION_REFRESH = 600.0

_VERSION = re.compile(r"\d+\.\d+[\w.+-]*")

log = logging.getLogger("ujucluster.agent")


class NodeFacts:
    """이 노드의 사실을 읽습니다. `uju --version` 은 느리므로 :data:`VERSION_REFRESH` 마다 한 번만 실행합니다."""

    def __init__(self, uju_exe: str) -> None:
        self._uju_exe = uju_exe
        self._uju_version = ""
        self._read_at = 0.0

    def read(self) -> dict:
        """하트비트의 `facts` 입니다. 읽지 못한 값은 넣지 않습니다."""
        facts = {"cores": os.cpu_count(), "agent_version": __version__}
        if memory := physical_memory():
            facts |= {"memory_total": memory.total, "memory_available": memory.available}
        if version := self._version():
            facts["uju_version"] = version
        return facts

    def _version(self) -> str:
        """노드의 uju 버전입니다. 읽지 못하면 빈 문자열이고, 다음 하트비트에 다시 읽습니다."""
        now = time.monotonic()
        if not self._uju_version or now - self._read_at > VERSION_REFRESH:
            self._read_at = now
            try:
                self._uju_version = read_uju_version(self._uju_exe)
            except ClusterError as error:
                self._uju_version = ""
                log.warning("Cannot read the uju version: %s", error)
        return self._uju_version


def read_uju_version(uju_exe: str) -> str:
    """`uju --version` 이 출력한 버전입니다.

    출력에 버전이 없으면 빈 문자열이고, 실행하지 못하면 `ClusterError` 입니다.
    """
    try:
        done = subprocess.run([uju_exe, "--version"], capture_output=True, env=child_io_env(), timeout=120, check=False)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ClusterError(f"Cannot run the node's uju: {uju_exe} ({error})") from None
    found = _VERSION.search(done.stdout.decode("utf-8", errors="replace"))
    return found.group() if found else ""
