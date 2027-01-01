"""표와 계약 필드를 읽는 메서드가 함께 쓰는 값입니다."""

from __future__ import annotations

#: `default=` 를 주지 않은 읽기의 값입니다. 찾지 못하면 예외를 냅니다. `None` 은 사용자가 줄 수 있는 기본값입니다.
RAISE = object()
