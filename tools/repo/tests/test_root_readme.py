"""루트 README 가 모든 앱을 안내하는지 확인합니다."""

from __future__ import annotations

from repofiles import ROOT, app_projects


def test_every_app_is_linked() -> None:
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    missing = [
        project["name"] for project in app_projects().values() if f"apps/{project['name']}/README.md" not in text
    ]
    assert not missing
