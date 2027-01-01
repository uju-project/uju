"""규칙 문서(`AGENTS.md` 와 이 저장소가 쓴 스킬)를 찾고 길이를 제한합니다.

에이전트는 폴더의 파일을 열 때 `AGENTS.md` 를 통째로 읽습니다. 길면 규칙을 덜 지키므로 상한을 둡니다. 넘으면 절을 하위
폴더의 `AGENTS.md` 나 스킬로 옮깁니다.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import tomllib
from repofiles import ROOT, git, rule_documents, shown

AGENTS_MAX_LINES = 120
SKILL_MAX_LINES = 500
#: 루트 `AGENTS.md` 는 모든 세션이 읽으므로 크기도 제한합니다.
ROOT_AGENTS_MAX_BYTES = 12 * 1024


def test_nested_agents_and_own_skills_are_found(tmp_path: Path) -> None:
    git("init", "-q", cwd=tmp_path)
    found = [
        ".agents/skills/model-contract/SKILL.md",
        ".agents/skills/model-contract/axes.md",
        "AGENTS.md",
        "apps/sample/src/sample/build/AGENTS.md",
    ]
    skipped = [
        ".agents/skills/impeccable/SKILL.md",  # 밖에서 가져온 스킬
        ".agents/skills/impeccable/AGENTS.md",
        "ignored/AGENTS.md",
        "docs/NOT_AGENTS.md",
    ]
    for name in found + skipped:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("# 제목\n", encoding="utf-8")
    (tmp_path / ".gitignore").write_text("ignored/\n", encoding="utf-8")

    assert [shown(path, tmp_path) for path in rule_documents(tmp_path)] == found


def test_rule_documents_stay_short() -> None:
    limits = {"AGENTS.md": AGENTS_MAX_LINES, "SKILL.md": SKILL_MAX_LINES}
    lines = {path: len(path.read_text(encoding="utf-8").splitlines()) for path in rule_documents()}
    assert {shown(path): count for path, count in lines.items() if count >= limits.get(path.name, count + 1)} == {}
    assert (ROOT / "AGENTS.md").stat().st_size < ROOT_AGENTS_MAX_BYTES


@pytest.mark.parametrize("pyproject", sorted(ROOT.glob("apps/*/pyproject.toml")), ids=lambda path: path.parent.name)
def test_apps_do_not_ship_agents_md(pyproject: Path) -> None:
    targets = tomllib.loads(pyproject.read_text(encoding="utf-8"))["tool"]["hatch"]["build"]["targets"]
    assert all("**/AGENTS.md" in targets[name]["exclude"] for name in ("wheel", "sdist"))
