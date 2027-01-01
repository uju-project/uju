"""uju 가 쓰고 다시 읽는 JSON 파일의 형식 버전입니다.

`shard.json`(샤드 기록), `publish.json`(발행 명세), `cache.entry.json`(빌드 캐시 항목), `build.done.json`(빌드 완료
표시)이 씁니다. 파일마다 형식 버전 상수가 있고, 다른 버전의 파일은 읽지 않습니다. 읽지 않은 다음에 할 일은 파일마다
다르므로 부르는 쪽이 정합니다.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

#: 형식 버전을 적는 키입니다.
FORMAT_VERSION_KEY = "format_version"


def render_document(format_version: int, fields: Mapping[str, object]) -> str:
    """형식 버전을 맨 앞에 적은 JSON 문서입니다."""
    return json.dumps({FORMAT_VERSION_KEY: format_version, **fields}, ensure_ascii=False, indent=2) + "\n"


def write_document(path: Path, format_version: int, fields: Mapping[str, object]) -> Path:
    path.write_text(render_document(format_version, fields), encoding="utf-8")
    return path


def read_document(path: Path) -> dict[str, object]:
    """파일의 JSON 객체입니다. 파일이 없거나 JSON 객체가 아니면 빈 사전입니다."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return document if isinstance(document, dict) else {}


def check_format_version(document: object, expected: int, path: str | Path) -> str | None:
    """`document` 의 형식 버전이 `expected` 가 아니면 그 까닭을 한 줄로 반환합니다. 맞으면 `None` 입니다."""
    fields = document if isinstance(document, dict) else {}
    found = fields.get(FORMAT_VERSION_KEY)
    # `True == 1` 이므로 자료형도 확인합니다.
    if type(found) is int and found == expected:
        return None
    shown = repr(found) if FORMAT_VERSION_KEY in fields else "missing"
    return f"The format version does not match: {path}: {FORMAT_VERSION_KEY} {shown}; this uju reads version {expected}"
