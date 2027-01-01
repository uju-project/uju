"""모델과 설정에 적은 이름과 폭이 쓸 수 있는 값인지 판정합니다."""

from __future__ import annotations

import re
from pathlib import Path

#: 식별자 하나의 정규식입니다. 다른 정규식 안에서도 씁니다.
IDENTIFIER = r"[A-Za-z_][A-Za-z0-9_]*"

_IDENTIFIER_RE = re.compile(rf"^{IDENTIFIER}$")


def is_identifier(value: object) -> bool:
    """ASCII 문자로 된 파이썬 식별자인지입니다."""
    return isinstance(value, str) and _IDENTIFIER_RE.match(value) is not None


def table_name(value: str | Path) -> str | None:
    """표의 이름을 적는 자리에 준 값이 가리키는 이름입니다. 파일 이름으로 적은 확장자는 뗍니다.

    폴더가 든 값, 절대 경로, 빈 값은 이름이 아니므로 None 입니다. Windows 의 드라이브만 적은 값(`C:`)도 이름이 비어
    None 입니다. 설정을 읽을 때와 모델에 값을 줄 때가 같은 판정을 씁니다.
    """
    path = Path(value)
    if path.is_absolute() or len(path.parts) != 1 or path.name == "..":
        return None
    return (path.stem if path.suffix else path.name) or None


def is_positive_int(value: object) -> bool:
    """1 이상의 정수인지입니다. `True` 는 파이썬에서 1 이지만 정수로 보지 않습니다."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1
