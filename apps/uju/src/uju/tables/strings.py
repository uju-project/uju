"""문자열과 정수 코드를 서로 바꾸는 사전입니다.

표 이름, 컬럼 이름, 키, 문자 값, 모델의 문자열 리터럴이 한 사전에 들어갑니다. 그래서 표에서 읽은 이름으로 다른 표를
찾을 때 코드만 비교합니다.

사전만 쓰는 모듈(`uju.run.groups`, 코드 생성)이 numpy 와 pandas 를 임포트하지 않도록 이 모듈도 쓰지 않습니다.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

from .codes import MISSING


def fold_text(text: str) -> str:
    """대소문자를 가리지 않고 비교하도록 대문자로 바꿉니다. 사전에 넣는 문자와 계약 필드의 문자가 이 표기입니다."""
    return text.upper()


def canonical_text(value: object) -> str:
    """이름이나 문자 키로 쓸 값의 표기입니다. 정수로 떨어지는 수는 소수점 없이 적습니다.

    표의 수는 전부 실수라 나이 25 가 `25.0` 으로 오는데, 컬럼 이름은 `'25'` 입니다.
    """
    if isinstance(value, str):
        return value
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    return str(int(number)) if number.is_integer() else str(value)


def number_of(text: str) -> float:
    """문자를 수로 읽습니다. 빈 문자이거나 수가 아니면 NaN 입니다."""
    try:
        return float(text)
    except ValueError:
        return math.nan


class NameIndex[T]:
    """이름으로 값을 찾습니다. 글자까지 같은 이름이 없으면 대소문자를 가리지 않고 찾습니다.

    같은 이름이 여럿이면 앞의 것을 찾습니다.
    """

    def __init__(self, pairs: Iterable[tuple[str, T]]) -> None:
        self._exact: dict[str, T] = {}
        self._folded: dict[str, T] = {}
        for name, value in pairs:
            self._exact.setdefault(name, value)
            self._folded.setdefault(fold_text(name), value)

    def get(self, name: str) -> T | None:
        """이름의 값입니다. 없으면 `None` 입니다."""
        found = self._exact.get(name)
        return self._folded.get(fold_text(name)) if found is None else found


class StringPool:
    """문자열과 정수 코드의 사전입니다. 코드는 넣은 순서의 번호이고, 문자는 대문자로 바꿔 넣습니다."""

    __slots__ = ("_codes", "_texts")

    def __init__(self) -> None:
        self._codes: dict[str, int] = {}
        self._texts: list[str] = []

    def __len__(self) -> int:
        return len(self._texts)

    def intern(self, text: str) -> int:
        """문자열의 코드입니다. 사전에 없으면 새로 넣습니다."""
        text = fold_text(text)
        code = self._codes.setdefault(text, len(self._texts))
        if code == len(self._texts):
            self._texts.append(text)
        return code

    def get(self, text: str) -> int:
        """문자열의 코드입니다. 사전에 없으면 넣지 않고 `MISSING` 을 반환합니다."""
        return self._codes.get(fold_text(text), MISSING)

    def text(self, code: int) -> str:
        """코드가 가리키는 문자열입니다."""
        return self._texts[code]

    def texts(self) -> list[str]:
        """사전의 문자열 전부입니다. 코드 순서입니다."""
        return list(self._texts)

    def restore(self, texts: Sequence[str]) -> bool:
        """저장해 둔 사전으로 바꿉니다. 지금 있는 문자열의 코드가 달라지면 바꾸지 않고 `False` 를 반환합니다."""
        if list(texts[: len(self._texts)]) != self._texts:
            return False
        self._texts = list(texts)
        self._codes = {text: code for code, text in enumerate(self._texts)}
        return True
