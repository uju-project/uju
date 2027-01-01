"""실행기의 로그입니다. 콘솔과 산출물 폴더의 `run.log` 에 같은 줄을 적습니다."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TextIO

#: 로그의 `extra` 로 주면 콘솔에는 내지 않고 파일에만 적습니다. 계약마다 한 줄씩 적는 기록에 씁니다.
FILE_ONLY = {"uju_file_only": True}

_FORMAT = logging.Formatter("[%(asctime)s.%(msecs)03d] %(levelname)s: %(message)s", datefmt="%Y-%m-%d %H:%M:%S")


def seconds(value: float) -> str:
    return f"{value:.3f}s"


def _file_handler(folder: Path) -> logging.FileHandler:
    folder.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(folder / "run.log", mode="w", encoding="utf-8")
    handler.setLevel(logging.INFO)
    handler.setFormatter(_FORMAT)
    return handler


def setup(folder: Path, console: TextIO, *, quiet: bool) -> None:
    """로그를 콘솔과 `<folder>/run.log` 로 보냅니다. `quiet` 이면 콘솔에는 경고부터 냅니다."""
    stream = logging.StreamHandler(console)
    stream.setLevel(logging.WARNING if quiet else logging.INFO)
    stream.setFormatter(_FORMAT)
    stream.addFilter(lambda record: not getattr(record, "uju_file_only", False))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers = [stream, _file_handler(folder)]


@contextmanager
def also_in(folder: Path) -> Iterator[None]:
    """블록 안의 로그를 `<folder>/run.log` 에도 적습니다."""
    handler = _file_handler(folder)
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        yield
    finally:
        root.removeHandler(handler)
        handler.close()
