"""준비 프로그램의 소스에 넣는 문자 상수와, 문자를 대문자로 바꾸는 데 쓰는 글자의 범위입니다."""

from __future__ import annotations

import functools
import itertools
import sys
import unicodedata

#: C 문자열 상수의 한 줄에 적는 바이트 수입니다.
_LINE_BYTES = 96
#: 이보다 짧은 범위의 글자는 표에 넣지 않습니다. 드문 글자라 해석기가 처리해도 됩니다.
_SHORTEST_RANGE = 16


def literal_table(strings: list[str]) -> str:
    """문자 상수의 표입니다. 상수 `k` 는 `uju_lit_blob` 의 `uju_lit_off[k]` 부터 `uju_lit_off[k + 1]` 앞까지입니다."""
    encoded = [text.encode("utf-8") for text in strings]
    blob = b"".join(encoded)
    offsets = ", ".join(map(str, itertools.accumulate(map(len, encoded), initial=0)))
    lines = [f'    "{_escaped(blob[at : at + _LINE_BYTES])}"' for at in range(0, len(blob), _LINE_BYTES)]
    return "\n".join(
        [
            f"#define UJU_NLIT {len(strings)}",
            f"static const char uju_lit_blob[{len(blob) + 1}] =",
            "\n".join(lines or ['    ""']) + ";",
            f"static const int64_t uju_lit_off[{len(strings) + 1}] = {{{offsets}}};",
        ]
    )


def _escaped(data: bytes) -> str:
    """C 문자열 상수에 적을 바이트입니다. 출력할 수 있는 ASCII 가 아니면 8진수로 적습니다."""
    return "".join(
        f"\\{chr(byte)}" if chr(byte) in '"\\?' else chr(byte) if 0x20 <= byte < 0x7F else f"\\{byte:03o}"
        for byte in data
    )


@functools.cache
def caseless_ranges() -> list[tuple[int, int]]:
    """대문자로 바꿔도 그대로인 글자의 범위입니다. ASCII 와, 배정되지 않은 글자는 넣지 않습니다.

    C 는 표의 이름을 찾을 때 이 범위의 글자와 ASCII 만 바꾸고, 다른 글자가 있으면 해석기에 넘깁니다. 파이썬의 유니코드
    버전에 따라 범위가 다르므로 빌드하는 파이썬의 것을 씁니다.
    """
    ranges: list[tuple[int, int]] = []
    start = 0x80
    for code in range(0x80, 0x10001):
        if code < 0x10000 and _is_caseless(chr(code)):
            continue
        if code - start >= _SHORTEST_RANGE:
            ranges.append((start, code - 1))
        start = code + 1
    return ranges


def _is_caseless(char: str) -> bool:
    return unicodedata.category(char) not in ("Cn", "Cs") and char.upper() == char


def caseless_table() -> str:
    ranges = caseless_ranges()
    rows = ", ".join(f"{{{first}, {last}}}" for first, last in ranges)
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    return "\n".join(
        [
            f"/* Characters that upper-casing leaves unchanged, from unicodedata of Python {version}. */",
            f"#define UJU_NCASELESS {len(ranges)}",
            f"static const uint32_t uju_caseless[UJU_NCASELESS][2] = {{{rows}}};",
        ]
    )
