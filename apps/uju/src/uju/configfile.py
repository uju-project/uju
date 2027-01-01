"""설정 파일 `uju.toml` 을 텍스트로 읽고 씁니다.

주석이 설정의 설명이므로, 값을 바꿀 때 파일을 TOML 로 다시 쓰지 않고 템플릿(`config_template.toml`)의 줄만
바꿉니다(:func:`render`). 값은 원문 그대로 옮깁니다. 설정의 값을 읽는 일은 :mod:`uju.config` 가 합니다.
"""

from __future__ import annotations

import datetime
import math
import os
import re
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: 섹션과 키입니다. ``("run", "table_dirs")`` 처럼 씁니다.
Key = tuple[str, str]

TEMPLATE_PATH = Path(__file__).with_name("config_template.toml")

#: 키의 이름을 모델이 정하는 표입니다.
FREE_TABLES = frozenset({"run.axes", "run.params"})
#: 여러 번 적는 `[[섹션]]` 입니다.
ARRAY_SECTIONS = frozenset({"run.vars"})
#: 이름이 바뀐 `[[섹션]]` 의 옛 이름과 새 이름입니다. `uju config migrate` 만 옛 이름을 읽습니다.
RENAMED_SECTIONS = {"build.vars": "run.vars"}

# 머리 줄은 주석으로 적은 예시(`# [run.axes]`)에도 맞습니다. 머리 줄 뒤에는 주석을 적을 수 있습니다.
_HEADER = r"^(?:#[ \t]*)?{open}(?P<name>[A-Za-z0-9_.-]+){close}\s*(?:#.*)?$"
_TABLE_RE = re.compile(_HEADER.format(open=r"\[", close=r"\]"))
_ARRAY_SECTION_RE = re.compile(_HEADER.format(open=r"\[\[", close=r"\]\]"))
_ASSIGNMENT_RE = re.compile(r"^(?P<comment>#[ \t]*)?(?P<key>[A-Za-z_][A-Za-z0-9_-]*)[ \t]*=[ \t]*(?P<value>.*)$")
_BARE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def template_text() -> str:
    return TEMPLATE_PATH.read_text(encoding="utf-8")


# =============================================================================
# 줄 단위로 읽기
# =============================================================================
class _Position:
    """지금 줄이 어느 섹션에 있는지입니다.

    주석으로 적은 예시 머리 줄(`# [run.axes]`)은 섹션을 바꾸지 않습니다. 빈 줄이 나올 때까지 그 아래의 주석 줄을 설정
    항목으로 읽지 않게만 합니다.
    """

    def __init__(self) -> None:
        self.section = ""
        self._in_block = False
        self._in_example = False

    def advance(self, line: str) -> str | None:
        """줄 하나를 읽습니다. 머리 줄이면 그 종류를, 아니면 None 을 반환합니다.

        ``"block"`` 은 `[[섹션]]` 이나 :data:`FREE_TABLES` 의 표, ``"section"`` 은 그 밖의 표, ``"inner"`` 는 지금
        블록에 속한 표(`[[run.vars]]` 뒤의 `[run.vars.range]`), ``"example"`` 은 예시 머리 줄입니다.
        """
        if not line:
            self._in_example = False
            return None
        array = _ARRAY_SECTION_RE.match(line)
        match = array or _TABLE_RE.match(line)
        if match is None:
            return None
        name = match.group("name")
        if line.startswith("#"):
            # `# [run]` 처럼 설명에 적은 섹션 이름은 예시가 아닙니다.
            if array is None and name not in FREE_TABLES:
                return None
            self._in_example = True
            return "example"
        self._in_example = False
        if self._in_block and name.startswith(f"{self.section}."):
            return "inner"
        self.section = name
        self._in_block = array is not None or name in FREE_TABLES
        return "block" if self._in_block else "section"

    def assignment(self, line: str) -> re.Match[str] | None:
        """설정 항목을 적은 줄이면 그 키와 값입니다.

        주석으로 적은 기본값도 항목입니다. 블록 안의 줄은 항목이 아닙니다.
        """
        if self.advance(line) is not None or self._in_block or (self._in_example and line.startswith("#")):
            return None
        return _ASSIGNMENT_RE.match(line)


def _assignments(text: str) -> Iterator[tuple[Key, str, bool]]:
    """설정 항목마다 키, 값의 원문, 주석인지를 반환합니다. 여러 줄에 적은 배열은 줄바꿈까지 그대로 둡니다."""
    position = _Position()
    lines = iter(text.splitlines())
    for line in lines:
        match = position.assignment(line.strip())
        if match is None:
            continue
        value = match.group("value").strip()
        is_comment = match.group("comment") is not None
        if not is_comment and value.startswith("["):
            while value.count("[") > value.count("]") and (following := next(lines, None)) is not None:
                value = f"{value}\n{following.rstrip()}"
        yield (position.section, match.group("key")), value, is_comment


def active_values(text: str) -> dict[Key, str]:
    """주석이 아닌 항목의 값입니다. 정의에 없는 항목도 넣습니다."""
    return {key: value for key, value, is_comment in _assignments(text) if not is_comment}


def slots(text: str) -> tuple[Key, ...]:
    """주석으로 적은 기본값까지 모든 항목의 키를 적힌 순서대로 반환합니다."""
    return tuple(key for key, _value, _is_comment in _assignments(text))


# =============================================================================
# 블록
# =============================================================================
@dataclass(frozen=True)
class Block:
    """`[[섹션]]` 하나나 :data:`FREE_TABLES` 의 표 하나입니다. 머리 줄부터의 원문을 그대로 지킵니다."""

    section: str
    text: str


def array_blocks(text: str) -> tuple[Block, ...]:
    """주석이 아닌 블록을 모두 찾습니다. 블록은 다른 섹션의 머리 줄에서 끝납니다.

    블록의 마지막 키 뒤에서 빈 줄을 두고 이어지는 주석은 다음 섹션의 설명이므로 넣지 않습니다.
    """
    blocks: list[Block] = []
    position = _Position()
    current: list[str] | None = None
    # 빈 줄부터 모은 줄입니다. 뒤에 블록의 줄이 더 나오면 블록에 넣고, 나오지 않으면 버립니다.
    pending: list[str] = []

    def close(section: str) -> None:
        if current is not None:
            blocks.append(Block(section, "\n".join(current) + "\n"))

    for line in text.splitlines():
        stripped = line.strip()
        section = position.section
        kind = position.advance(stripped)
        if kind in ("block", "section"):
            close(section)
            current = [line] if kind == "block" else None
            pending = []
        elif current is None:
            continue
        elif kind == "inner" or (kind is None and stripped and not stripped.startswith("#")):
            current += [*pending, line]
            pending = []
        elif pending or kind == "example" or not stripped:
            pending.append(line)
        else:
            current.append(line)
    close(position.section)
    return tuple(blocks)


def renamed(block: Block) -> Block:
    """이름이 바뀐 섹션이면 머리 줄을 새 이름으로 고칩니다."""
    new = RENAMED_SECTIONS.get(block.section)
    return Block(new, block.text.replace(f"[[{block.section}]]", f"[[{new}]]", 1)) if new else block


def table_blocks(section: str, value: Any) -> tuple[Block, ...]:
    """TOML 로 읽은 표나 표의 배열을 블록으로 씁니다. 다른 자료형이면 `TypeError` 로 중단합니다."""

    def block(header: str, table: dict[str, Any]) -> Block:
        lines = [header, *(f"{_toml_key(key)} = {_toml_value(item)}" for key, item in table.items())]
        return Block(section, "\n".join(lines) + "\n")

    if isinstance(value, dict):
        return (block(f"[{section}]", value),)
    if isinstance(value, list) and value and all(isinstance(entry, dict) for entry in value):
        return tuple(block(f"[[{section}]]", entry) for entry in value)
    raise TypeError(f"[{section}] is not a table or an array of tables: {value!r}")


# =============================================================================
# 값 쓰기
# =============================================================================
def format_string(value: str) -> str:
    """문자열을 TOML 로 적습니다. `\\` 가 있으면 이스케이프로 읽히지 않게 작은따옴표를 씁니다."""
    if "'" not in value and ("\\" in value or '"' in value):
        return f"'{value}'"
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _toml_key(key: str) -> str:
    return key if _BARE_KEY_RE.match(key) else format_string(key)


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        # 파이썬의 `nan`, `inf`, `-inf` 는 TOML 에서도 같은 글자입니다.
        return repr(value) if math.isfinite(value) else str(value)
    if isinstance(value, str):
        return format_string(value)
    if isinstance(value, datetime.date | datetime.time):
        return value.isoformat()
    if isinstance(value, list):
        return "[" + ", ".join(map(_toml_value, value)) + "]"
    if isinstance(value, dict):
        entries = ", ".join(f"{_toml_key(key)} = {_toml_value(item)}" for key, item in value.items())
        return f"{{ {entries} }}" if entries else "{}"
    raise TypeError(f"This value cannot be written as TOML: {value!r}")


# =============================================================================
# 템플릿에 값 넣기
# =============================================================================
def render(values: Mapping[Key, str], known: frozenset[Key], blocks: Sequence[Block] = ()) -> str:
    """템플릿에 값과 블록을 넣은 설정 파일의 내용입니다. ``known`` 은 설정 항목의 키입니다.

    값이 있는 항목만 주석을 풀고 나머지는 템플릿 그대로 둡니다. :data:`FREE_TABLES` 의 표는 템플릿의 예시가 있던 줄에
    넣고, `[[섹션]]` 은 파일의 끝에 붙입니다.
    """
    position = _Position()
    lines: list[str] = []
    for line in template_text().splitlines():
        match = position.assignment(line.strip())
        key = (position.section, match.group("key")) if match else None
        lines.append(f"{key[1]} = {values[key]}" if key in known and key in values else line)

    appended: list[Block] = []
    for block in blocks:
        example = _example_lines(lines, block.section) if block.section in FREE_TABLES else None
        if example is None:
            appended.append(block)
        else:
            lines[example] = block.text.splitlines()
    text = "\n".join(lines) + "\n"
    for block in appended:
        text = f"{text.rstrip('\n')}\n\n{block.text}"
    return text


def _example_lines(lines: Sequence[str], section: str) -> slice | None:
    """주석으로 적은 예시 `# [섹션]` 과 그 아래의 `# 키 = 값` 줄의 위치입니다."""
    for start, line in enumerate(lines):
        header = _TABLE_RE.match(line.strip())
        if header is None or header.group("name") != section or not line.strip().startswith("#"):
            continue
        stop = start + 1
        while stop < len(lines):
            assignment = _ASSIGNMENT_RE.match(lines[stop].strip())
            if assignment is None or assignment.group("comment") is None:
                break
            stop += 1
        return slice(start, stop)
    return None


# =============================================================================
# 파일
# =============================================================================
def backup(path: Path) -> Path:
    """파일의 이름을 `<이름>-<시각>` 으로 바꾸고 새 경로를 반환합니다. 같은 이름의 파일이 있으면 번호를 붙입니다."""
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    attempt = 0
    while True:
        number = f"-{attempt}" if attempt else ""
        target = path.with_name(f"{path.stem}-{stamp}{number}{path.suffix}")
        try:
            # 빈 파일을 먼저 만들어 이름을 정합니다. `os.replace` 만 하면 앞서 만든 백업을 덮어쓸 수 있습니다.
            target.open("x").close()
        except FileExistsError:
            attempt += 1
            continue
        os.replace(path, target)
        return target


def write_atomic(path: Path, text: str) -> None:
    """임시 파일에 쓴 뒤 이름을 바꿉니다. 다른 프로세스가 덜 쓴 파일을 읽지 않습니다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
        os.replace(temporary_name, path)
    except Exception:
        Path(temporary_name).unlink(missing_ok=True)
        raise
