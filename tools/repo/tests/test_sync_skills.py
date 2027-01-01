"""`.claude/skills` 의 안내 파일이 `.agents/skills` 와 맞는지 검사합니다."""

from __future__ import annotations

from repofiles import ROOT, git
from sync_skills import pointers


def test_claude_skills_match_the_sources() -> None:
    target = ROOT / ".claude" / "skills"
    names = git("ls-files", "--cached", "--others", "--exclude-standard", "--", ".claude/skills").splitlines()
    expected = pointers()
    remedy = "`uv run python tools/repo/sync_skills.py` 로 안내 파일을 다시 만듭니다"
    # 예전 hook 이 만든 사본이 남아 있으면 이름에서 드러납니다.
    assert {name.removeprefix(".claude/skills/") for name in names if (ROOT / name).is_file()} == set(expected), remedy
    assert {name: (target / name).read_text(encoding="utf-8") for name in expected} == expected, remedy
