"""PyPI 의 설명이 되는 `PYPI.md` 를 확인합니다."""

from __future__ import annotations

import re

import pytest
from repofiles import ROOT, app_projects

_NAMES = sorted(project["name"] for project in app_projects().values())


@pytest.mark.parametrize("name", _NAMES)
def test_links_are_full_addresses(name) -> None:
    # PyPI 는 저장소의 상대 경로를 열지 못합니다.
    targets = re.findall(r"\]\(([^)\s]+)\)", (ROOT / "apps" / name / "PYPI.md").read_text(encoding="utf-8"))
    assert targets
    assert [target for target in targets if not target.startswith("https://")] == []


def test_every_app_uses_its_page() -> None:
    assert {project["name"]: project["readme"] for project in app_projects().values()} == dict.fromkeys(
        _NAMES, "PYPI.md"
    )
