"""앱마다 `CHANGELOG.md` 의 맨 위 절이 지금 버전의 소개 글인지 확인합니다.

「Release」 워크플로가 릴리스 태그의 그 절을 GitHub Release 의 본문으로 씁니다.
"""

from __future__ import annotations

import re

import pytest
from repofiles import ROOT, app_projects


@pytest.mark.parametrize("app", app_projects())
def test_first_section_describes_the_current_version(app: str) -> None:
    _, heading, notes, *_ = re.split(
        r"^## (.*)\n", (ROOT / app / "CHANGELOG.md").read_text(encoding="utf-8"), flags=re.MULTILINE
    )
    assert heading == app_projects()[app]["version"]
    assert notes.strip()
