"""캐시 항목 하나를 한 프로세스만 만들도록 하는 락입니다.

항목 폴더 옆의 파일 `<항목>.building` 이 락입니다. 락을 잡은 프로세스는 파일의 수정 시각을 계속 갱신하므로, 갱신이 멈춘
락은 중단된 프로세스의 것입니다.
"""

from __future__ import annotations

import os
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Self

SUFFIX = ".building"

#: 락 파일의 수정 시각을 갱신하는 간격(초)입니다.
HEARTBEAT = 15.0

#: 수정 시각이 이만큼(초) 지난 락은 중단된 프로세스의 것으로 봅니다. 메모리가 부족해 갱신이 늦어져도 살아 있는
#: 프로세스의 락을 빼앗지 않도록 갱신 간격의 열두 배로 둡니다.
STALE = 180.0


class BuildLock:
    """캐시 항목 `entry` 의 락입니다. :meth:`acquire` 가 참이면 `with` 로 감싸 항목을 만들고, 나오면서 락을 풉니다."""

    def __init__(self, entry: Path) -> None:
        self.path = entry.with_name(entry.name + SUFFIX)
        self._released = threading.Event()
        self._heartbeat = threading.Thread(target=self._keep_fresh, name="uju-build-lock", daemon=True)

    def acquire(self) -> bool:
        """락을 잡습니다. 다른 프로세스가 갖고 있으면 `False` 입니다.

        락 파일을 만들 수 없는 폴더이면 잡은 것으로 봅니다. 그때와, 중단된 락을 여러 프로세스가 동시에 지울 때는 여럿이
        항목을 만들 수 있습니다. 시간이 더 들 뿐 내용은 같습니다.
        """
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self._create():
                return True
            if self.held():
                return False
            self.path.unlink(missing_ok=True)
            return self._create()
        except OSError:
            return True

    def _create(self) -> bool:
        try:
            with self.path.open("x") as file:
                file.write(str(os.getpid()))
        except FileExistsError:
            return False
        return True

    def held(self) -> bool:
        """살아 있는 프로세스가 락을 갖고 있는지 확인합니다."""
        try:
            return time.time() - self.path.stat().st_mtime <= STALE
        except OSError:
            return False

    def _keep_fresh(self) -> None:
        while not self._released.wait(HEARTBEAT):
            with suppress(OSError):
                os.utime(self.path)

    def __enter__(self) -> Self:
        self._heartbeat.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._released.set()
        self._heartbeat.join()
        with suppress(OSError):
            self.path.unlink(missing_ok=True)
