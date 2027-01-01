"""`Uju.compute(profile=True)` 의 소요 시간을 모아 CSV 로 씁니다."""

from __future__ import annotations

import contextlib
import csv
import logging
import time
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: 프로파일 CSV 의 열.
PROFILE_FIELDS = ("section", "kind", "name", "direction", "calls", "elapsed_seconds", "avg_seconds")


class NoProfile:
    """시간을 재지 않는 계산이 :class:`ComputeProfile` 대신 씁니다. 정의를 읽는 함수를 감싸지 않아 비용이 없습니다."""

    def stage(
        self, section: str, name: str, *, kind: str = "STAGE", calls: int = 1
    ) -> contextlib.AbstractContextManager:
        return contextlib.nullcontext()

    def timed(self, read: Callable) -> Callable:
        return read

    def add_definitions(self, kind: str, names: Iterable[str], direction: str = "") -> None:
        pass

    def save(self) -> None:
        pass


class ComputeProfile:
    """계산 단계와 정의마다의 시간을 모읍니다."""

    def __init__(self, path: str | Path | None) -> None:
        #: CSV 경로입니다. 쓸 수 없는 경로면 계산하기 전에 중단하도록 폴더도 여기서 만듭니다.
        self.path = _csv_path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._rows: list[dict[str, Any]] = []
        #: 정의 이름 → [호출 수, 걸린 시간].
        self._definitions: dict[str, list] = {}

    @contextlib.contextmanager
    def stage(self, section: str, name: str, *, kind: str = "STAGE", calls: int = 1) -> Iterator[None]:
        """`with` 블록에 걸린 시간을 행 하나로 적습니다."""
        start = time.perf_counter()
        yield
        self._add(section, kind, name, time.perf_counter() - start, calls)

    def timed(self, read: Callable) -> Callable:
        """정의를 읽는 함수 `read(이름, …)` 를 이름마다 호출 수와 시간을 더하는 함수로 감쌉니다."""

        def timed_read(name: str, *args: Any) -> Any:
            start = time.perf_counter()
            value = read(name, *args)
            entry = self._definitions.setdefault(name, [0, 0.0])
            entry[0] += 1
            entry[1] += time.perf_counter() - start
            return value

        return timed_read

    def add_definitions(self, kind: str, names: Iterable[str], direction: str = "") -> None:
        """:meth:`timed` 로 읽은 정의마다 행을 하나씩 적습니다."""
        for name in names:
            calls, elapsed = self._definitions.get(name, (0, 0.0))
            self._add("compute", kind, name, elapsed, calls, direction)

    def save(self) -> None:
        """모은 행을 CSV 로 쓰고 합계 행을 로그에 적습니다."""
        with self.path.open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=PROFILE_FIELDS)
            writer.writeheader()
            writer.writerows(self._rows)
        for row in self._rows:
            if row["kind"] == "TOTAL":
                logger.info("%s: %s s", row["name"], row["elapsed_seconds"])
        logger.info("compute profile CSV saved: %s", self.path)

    def _add(self, section: str, kind: str, name: str, elapsed: float, calls: int, direction: str = "") -> None:
        average = elapsed / calls if calls else 0.0
        values = (section, kind, name, direction, calls, f"{elapsed:.9f}", f"{average:.9f}")
        self._rows.append(dict(zip(PROFILE_FIELDS, values, strict=True)))


def _csv_path(value: str | Path | None) -> Path:
    """프로파일 CSV 의 경로입니다. 경로를 주지 않았거나 폴더를 주면 앞 파일을 덮어쓰지 않는 이름을 만듭니다."""
    path = Path.cwd() if value is None else Path(value)
    if not path.is_dir():
        return path if path.suffix else path.with_suffix(".csv")
    stem = f"uju_compute_profile_{datetime.now():%Y%m%d_%H%M%S_%f}"
    candidate, number = path / f"{stem}.csv", 0
    while candidate.exists():
        number += 1
        candidate = path / f"{stem}_{number}.csv"
    return candidate
