"""서비스로 실행하는 명령(`serve`, `agent`)의 로그입니다.

예약 작업으로 실행하면 stderr 는 어디에도 남지 않으므로 로그를 파일에도 씁니다.
"""

from __future__ import annotations

import contextlib
import logging
import sys
from collections.abc import Iterator
from logging.handlers import RotatingFileHandler
from pathlib import Path

from ..errors import ClusterError

log = logging.getLogger(__name__)


def log_to(path: Path) -> None:
    """로그를 stderr 와 `path` 에 씁니다. 파일이 5 MB 를 넘으면 새 파일로 바꾸고 이전 파일을 다섯 개까지 보관합니다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handlers = [
        logging.StreamHandler(sys.stderr),
        RotatingFileHandler(path, maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"),
    ]
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)


@contextlib.contextmanager
def logging_failure(service: str) -> Iterator[None]:
    """블록이 실패하면 이유를 로그에도 남깁니다. 고칠 방법을 적은 `ClusterError` 가 아니면 traceback 도 남깁니다."""
    try:
        yield
    except ClusterError as error:
        log.error("Cannot start the %s: %s", service, error)
        raise
    except Exception:
        log.exception("Cannot start the %s", service)
        raise
