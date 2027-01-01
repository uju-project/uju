"""설정 파일 `uju.toml` 을 값은 그대로 두고 지금의 템플릿 구조로 다시 씁니다(`uju config migrate`).

:mod:`uju.configfile` 은 파일을 줄 단위로 읽어 원문을 지킵니다. 줄 단위로 읽지 못하는 표기(점으로 이은 키, 따옴표로 감싼
키)의 값은 새 파일에서 빠지므로, 쓰기 전에 두 파일을 TOML 로 읽어 값이 같은지 비교합니다(:attr:`Migration.changed`).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import tomllib

from . import configfile
from .config import option_keys, parse_config, read_config_text, table_at
from .configcheck import entries_in
from .configfile import ARRAY_SECTIONS, FREE_TABLES, RENAMED_SECTIONS, Block, Key


@dataclass(frozen=True)
class Migration:
    """설정 파일 하나를 새 구조로 바꾼 결과입니다. 파일에는 아직 쓰지 않았습니다."""

    #: 바꾸기 전과 뒤의 내용입니다.
    before: str
    after: str
    #: 옮긴 값의 수입니다. `[[run.vars]]` 같은 블록은 세지 않습니다.
    value_count: int
    #: 정의에 없어 옮기지 않은 항목과 블록입니다.
    dropped: tuple[Key, ...]
    dropped_blocks: tuple[str, ...]
    #: 새 이름으로 바꾼 블록의 옛 이름입니다.
    renamed_blocks: tuple[str, ...]
    #: 새 파일에서 없어지거나 달라지는 항목입니다. 있으면 파일을 쓰면 안 됩니다.
    changed: tuple[str, ...]

    @property
    def needed(self) -> bool:
        return self.after != self.before or bool(self.dropped or self.dropped_blocks)

    @property
    def lost_comments(self) -> int:
        """새 파일에 없는 주석 줄의 수입니다. 새 파일의 주석은 템플릿의 것입니다."""
        return lost_comment_lines(self.before, self.after)


def plan_migration(path: Path) -> Migration:
    """설정 파일을 읽어 새 구조로 바꿉니다. TOML 로 읽을 수 없는 파일이면 중단합니다."""
    before = read_config_text(path)
    document = parse_config(path, before)
    active = configfile.active_values(before)
    values = {key: value for key, value in active.items() if key in option_keys()}
    inline, dropped = _inline_blocks(document, (key for key in active if key not in values))
    blocks = configfile.array_blocks(before)
    known_sections = ARRAY_SECTIONS | FREE_TABLES
    kept = [block for block in map(configfile.renamed, blocks) if block.section in known_sections]
    after = configfile.render(values, option_keys(), [*kept, *inline])
    sections = tuple(dict.fromkeys(block.section for block in blocks))
    return Migration(
        before=before,
        after=after,
        value_count=len(values),
        dropped=dropped,
        dropped_blocks=tuple(name for name in sections if name not in known_sections and name not in RENAMED_SECTIONS),
        renamed_blocks=tuple(name for name in sections if name in RENAMED_SECTIONS),
        changed=_changed_entries(document, after),
    )


def _inline_blocks(document: dict[str, Any], keys: Iterable[Key]) -> tuple[list[Block], tuple[Key, ...]]:
    """`[run]` 아래에 한 줄로 적은 `vars = [{ … }]` 나 `axes = { … }` 를 블록으로 바꿉니다.

    줄 단위로 읽으면 이 항목은 정의에 없는 키로 보입니다. 바꾼 블록과, 정말로 정의에 없는 항목을 반환합니다.
    """
    blocks: list[Block] = []
    dropped: list[Key] = []
    for section, key in keys:
        name = f"{section}.{key}"
        if name in ARRAY_SECTIONS | FREE_TABLES:
            try:
                blocks += configfile.table_blocks(name, table_at(document, section)[key])
                continue
            except TypeError:
                pass
        dropped.append((section, key))
    return blocks, tuple(dropped)


def _changed_entries(before: dict[str, Any], after: str) -> tuple[str, ...]:
    try:
        document = tomllib.loads(after)
    except tomllib.TOMLDecodeError:
        return ("(the new text cannot be read as TOML)",)
    expected, actual = entries_in(before).known, entries_in(document).known
    return tuple(
        name
        for name in dict.fromkeys([*expected, *actual])
        if _comparable(expected.get(name)) != _comparable(actual.get(name))
    )


def _comparable(value: Any) -> Any:
    """값을 비교할 수 있게 바꿉니다. 표의 키 순서와 블록의 순서는 달라도 됩니다. `nan` 도 서로 같게 비교합니다."""
    if isinstance(value, dict):
        return repr(sorted(value.items()))
    if isinstance(value, list) and all(isinstance(item, dict) for item in value):
        return sorted(_comparable(item) for item in value)
    return repr(value)


def lost_comment_lines(before: str, after: str) -> int:
    def comments(text: str) -> list[str]:
        return [line.strip() for line in text.splitlines() if line.strip().startswith("#")]

    kept = set(comments(after))
    return sum(comment not in kept for comment in comments(before))
