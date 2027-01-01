"""결과를 저장해 둔 파일과 비교하는 테스트의 도우미입니다."""

from __future__ import annotations

import difflib
from pathlib import Path

import pytest


def assert_snapshot(path: Path, text: str) -> None:
    """`text` 가 파일의 내용과 같은지 확인합니다.

    의도해서 바꿨으면 파일을 지우고 테스트를 실행합니다. 파일이 없으면 새로 쓰고 한 번 실패하므로, 바뀐 내용을 확인해
    함께 커밋합니다.
    """
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
        pytest.fail(f"스냅샷을 새로 썼습니다. 내용을 확인하고 커밋합니다: {path}", pytrace=False)
    saved = path.read_text(encoding="utf-8")
    if saved != text:
        lines = difflib.unified_diff(saved.splitlines(True), text.splitlines(True), "저장한 스냅샷", "지금 결과")
        pytest.fail(
            f"스냅샷과 다릅니다. 의도한 변경이면 파일을 지우고 다시 실행합니다: {path}\n{''.join(lines)}", pytrace=False
        )
