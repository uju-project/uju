"""영어 메시지에 적는 수와 명사, 이름의 목록입니다. ujuboard 와 ujucluster 도 씁니다."""

from __future__ import annotations

from collections.abc import Sequence

_ES_ENDINGS = ("s", "x", "ch", "sh")
_VOWELS = "aeiou"


def plural_of(singular: str) -> str:
    """규칙 변화를 하는 명사의 복수형입니다. 명사로 끝나는 구도 됩니다(`key level` → `key levels`)."""
    if singular.endswith("y") and singular[-2:-1] not in _VOWELS:
        return singular[:-1] + "ies"
    if singular.endswith(_ES_ENDINGS):
        return singular + "es"
    return singular + "s"


def counted(number: int, singular: str, plural: str | None = None) -> str:
    """수와 그 수에 맞는 명사입니다(`1 policy`, `3 policies`).

    동사까지 수에 맞춰야 하면 두 형태를 모두 줍니다. `counted(n, "file already exists", "files already exist")` 는
    `1 file already exists` 또는 `3 files already exist` 입니다.
    """
    if number == 1:
        return f"{number} {singular}"
    return f"{number} {plural if plural is not None else plural_of(singular)}"


def listed(names: Sequence[str], limit: int = 4) -> str:
    """이름을 `limit` 개까지 적고 나머지는 수만 적습니다(`a, b … and 3 more`)."""
    shown = ", ".join(names[:limit])
    return shown if len(names) <= limit else f"{shown} … and {len(names) - limit} more"
