"""설정 파일 `uju.toml` 에 정의에 없는 항목이나 잘못 적은 경로가 있는지 확인합니다.

정의에 없는 항목은 아무도 읽지 않습니다. `num_scenarios` 를 `num_scenario` 로 잘못 적으면 기본값으로 계산하고 오류 없이
끝나므로, 설정을 읽는 명령은 계산하기 전에 :func:`require_known_entries` 로 중단합니다.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import configfile
from .config import (
    OPTIONS,
    PATH_QUOTE_HINT,
    VARS_KEY,
    config_path,
    load_config,
    option_keys,
    parse_config,
    read_config_text,
    split_key,
    table_at,
)
from .configfile import ARRAY_SECTIONS, FREE_TABLES, RENAMED_SECTIONS, Key

#: `[[run.vars]]` 의 항목과 그 `range` 에 적을 수 있는 키입니다. 읽는 쪽은 :mod:`uju.build.vars` 입니다.
VARS_ENTRY_KEYS = ("name", "time", "times", "range")
VARS_RANGE_KEYS = ("start", "end", "step")


# =============================================================================
# 정의에 없는 항목
# =============================================================================
@dataclass(frozen=True)
class Entries:
    """설정 파일의 항목을 정의에 있는 것과 없는 것으로 나눈 결과입니다."""

    #: 정의에 있는 항목의 값입니다. 이름이 바뀐 블록은 새 이름에 더합니다.
    known: dict[str, Any]
    unknown: tuple[Key, ...]
    #: 정의에 없거나 이름이 바뀐 `[[섹션]]` 의 이름입니다.
    unknown_blocks: tuple[str, ...]


def entries_in(document: dict[str, Any]) -> Entries:
    known: dict[str, Any] = {}
    unknown: list[Key] = []
    blocks: dict[str, None] = {}

    def walk(table: dict[str, Any], section: str) -> None:
        for key, value in table.items():
            path = f"{section}.{key}" if section else key
            is_block = isinstance(value, list) and bool(value) and all(isinstance(item, dict) for item in value)
            if path in OPTIONS or path in FREE_TABLES:
                known[path] = value
            elif path in ARRAY_SECTIONS and isinstance(value, list):
                known[path] = known.get(path, []) + value
            elif is_block:
                blocks[path] = None
                if new := RENAMED_SECTIONS.get(path):
                    known[new] = known.get(new, []) + value
            elif isinstance(value, dict):
                walk(value, path)
            else:
                unknown.append((section, key))

    walk(document, "")
    return Entries(known, tuple(unknown), tuple(blocks))


def unknown_vars_keys(document: dict[str, Any]) -> tuple[str, ...]:
    """`[[run.vars]]` 의 항목마다 정의에 없는 키를 `<변수 이름>: <키>` 로 적습니다."""
    entries = table_at(document, "run").get(VARS_KEY)
    found: list[str] = []
    for index, entry in enumerate(entries if isinstance(entries, list) else ()):
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        label = name.strip() if isinstance(name, str) and name.strip() else f"run.{VARS_KEY}[{index}]"
        found += [f"{label}: {key}" for key in entry if key not in VARS_ENTRY_KEYS]
        if isinstance(span := entry.get("range"), dict):
            found += [f"{label}: range.{key}" for key in span if key not in VARS_RANGE_KEYS]
    return tuple(found)


@dataclass(frozen=True)
class ConfigDrift:
    """설정 파일이 지금의 정의나 템플릿과 다른 점입니다."""

    path: Path
    #: 설정 파일이 없습니다.
    missing: bool = False
    #: 주석이나 항목의 순서가 템플릿과 다릅니다. 값은 모두 읽으므로 오류가 아닙니다.
    structure_changed: bool = False
    unknown: tuple[Key, ...] = ()
    unknown_blocks: tuple[str, ...] = ()
    unknown_vars: tuple[str, ...] = ()

    @property
    def has_unknown(self) -> bool:
        return bool(self.unknown or self.unknown_blocks or self.unknown_vars)

    @property
    def renamed_blocks(self) -> bool:
        """이름이 바뀐 블록이 있는지입니다. `uju config migrate` 가 새 이름으로 고칩니다."""
        return any(section in RENAMED_SECTIONS for section in self.unknown_blocks)

    @property
    def dropped_by_migrate(self) -> bool:
        """`uju config migrate` 가 옮기지 않는 항목이 있는지입니다."""
        return bool(self.unknown) or any(section not in RENAMED_SECTIONS for section in self.unknown_blocks)

    def unknown_lines(self) -> list[str]:
        """정의에 없는 항목을 한 줄에 하나씩 적습니다."""
        lines = [f"  - [{section}] {key}" for section, key in self.unknown]
        for section in self.unknown_blocks:
            new = RENAMED_SECTIONS.get(section)
            lines.append(f"  - [[{section}]]" + (f"; renamed to [[{new}]] (migrate fixes it)" if new else ""))
        lines += [f"  - [[run.{VARS_KEY}]] {entry}" for entry in self.unknown_vars]
        if self.unknown_vars:
            lines.append(
                f"    The keys of a `[[run.{VARS_KEY}]]` entry are {', '.join(VARS_ENTRY_KEYS)}, and the keys of "
                f"`range` are {', '.join(VARS_RANGE_KEYS)}. `config migrate` does not fix keys inside a block, so fix "
                "them by hand."
            )
        return lines


def check_config_drift() -> ConfigDrift:
    """설정 파일을 지금의 정의와 템플릿에 비교합니다. TOML 로 읽을 수 없는 파일이면 중단합니다."""
    path = config_path()
    if not path.is_file():
        return ConfigDrift(path, missing=True)
    text = read_config_text(path)
    document = parse_config(path, text)
    known = {key: value for key, value in configfile.active_values(text).items() if key in option_keys()}
    entries = entries_in(document)
    return ConfigDrift(
        path,
        structure_changed=configfile.render(known, option_keys(), configfile.array_blocks(text)) != text,
        unknown=entries.unknown,
        unknown_blocks=entries.unknown_blocks,
        unknown_vars=unknown_vars_keys(document),
    )


def require_known_entries() -> None:
    """설정 파일에 정의에 없는 항목이 있으면 그 목록과 고치는 방법을 적어 `ValueError` 로 중단합니다."""
    drift = check_config_drift()
    if not drift.has_unknown:
        return
    lines = [f"The config file has entries that are not defined: {drift.path}", *drift.unknown_lines()]
    if drift.dropped_by_migrate or drift.unknown_vars:
        hint = "  → Fix the name if it is a typo, or delete the entry if it is unused."
        if drift.dropped_by_migrate:
            hint += (
                " `uv run uju config migrate` keeps the values and drops undefined entries (they stay only in the "
                "backup)."
            )
        lines.append(hint)
    if drift.renamed_blocks:
        lines.append(
            "  → `uv run uju config migrate` rewrites the block headers under the new name (entry contents unchanged)."
        )
    raise ValueError("\n".join(lines))


# =============================================================================
# 큰따옴표로 적은 경로
# =============================================================================
# `"D:\tables\new"` 처럼 `\` 뒤가 모두 유효한 이스케이프이면 TOML 은 오류 없이 탭과 줄바꿈이 든 다른 경로로 읽습니다.
_PATH_OPTIONS = ("model.path", "build.dir", "run.table_dirs", "run.policy_dir", "run.out_dir")
_ESCAPE_CONTROLS = frozenset("\t\n\b\f\r")


def has_escaped_controls(value: str) -> bool:
    """경로에 이스케이프로 생긴 제어 문자가 있는지 확인합니다."""
    return not _ESCAPE_CONTROLS.isdisjoint(value)


def escaped_path_hint(value: str) -> str:
    """폴더가 없다는 메시지 뒤에 적을 안내입니다. 경로에 제어 문자가 없으면 비어 있습니다."""
    return f" (value read: {value!r})\n  → {PATH_QUOTE_HINT}" if has_escaped_controls(value) else ""


def escaped_path_problem() -> str | None:
    """설정에 적은 경로에 제어 문자가 있으면 그 항목과 고치는 방법을 적은 문구입니다."""
    found: list[str] = []
    for option in _PATH_OPTIONS:
        section, key = split_key(option)
        value = table_at(load_config(), section).get(key)
        found += [
            f"{option} = {item!r}"
            for item in (value if isinstance(value, list) else [value])
            if isinstance(item, str) and has_escaped_controls(item)
        ]
    if not found:
        return None
    return f"Path values are in double quotes, so \\ was read as an escape: {', '.join(found)}\n  → {PATH_QUOTE_HINT}"
