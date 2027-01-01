"""보드의 상태를 바꾸거나 읽는 메서드가 잠금 하나를 함께 쓰게 합니다."""

from __future__ import annotations

import functools
from collections.abc import Callable
from typing import Any


def locked[T: Callable[..., Any]](method: T) -> T:
    """메서드를 `self.lock` 을 잡고 실행하게 합니다. 재진입할 수 있는 잠금(`threading.RLock`)이어야 합니다."""

    @functools.wraps(method)
    def run(self: Any, *args: Any, **kwargs: Any) -> Any:
        with self.lock:
            return method(self, *args, **kwargs)

    return run  # type: ignore[return-value]
