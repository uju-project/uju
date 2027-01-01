"""저장소의 경로, git 실행, 앱과 규칙 문서의 목록입니다. `tools/repo` 의 스크립트가 함께 씁니다.

표준 라이브러리만 씁니다. GitHub Actions 가 의존성을 설치하지 않고 `tag_releases.py` 를 실행합니다.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import tomllib

ROOT = Path(__file__).resolve().parents[2]

#: 이 저장소가 고치지 않는, 밖에서 가져온 스킬입니다. 규칙 문서로 보지 않습니다.
THIRD_PARTY_SKILLS = frozenset({"impeccable", "web-design-guidelines"})


def run_git(*args: str, cwd: Path = ROOT, check: bool = True) -> subprocess.CompletedProcess[str]:
    """git 을 실행합니다. `check` 이면 실패할 때 CalledProcessError 를 냅니다."""
    return subprocess.run(["git", *args], cwd=cwd, check=check, capture_output=True, encoding="utf-8", errors="replace")


def git(*args: str, cwd: Path = ROOT) -> str:
    """git 을 실행하고 표준 출력을 반환합니다."""
    return run_git(*args, cwd=cwd).stdout


def shown(path: Path, root: Path = ROOT) -> str:
    """출력에 쓸 경로입니다. 저장소 안이면 저장소를 기준으로 한 상대 경로입니다."""
    return (path.relative_to(root) if path.is_relative_to(root) else path).as_posix()


def app_projects(root: Path = ROOT) -> dict[str, dict[str, Any]]:
    """앱 폴더(`apps/<앱>`)마다 `pyproject.toml` 의 `[project]` 입니다."""
    return {
        shown(path.parent, root): tomllib.loads(path.read_text(encoding="utf-8"))["project"]
        for path in sorted(root.glob("apps/*/pyproject.toml"))
    }


def rule_documents(root: Path = ROOT) -> list[Path]:
    """규칙 문서의 목록입니다. 저장소의 모든 `AGENTS.md` 와, 이 저장소가 쓴 스킬의 `.md` 입니다.

    `AGENTS.md` 는 어느 폴더에나 있을 수 있어서 git 에 물어 찾습니다. 아직 커밋하지 않은 파일은 넣고 `.gitignore` 가
    가린 파일은 뺍니다.
    """
    listed = git("ls-files", "--cached", "--others", "--exclude-standard", "--", "*AGENTS.md", cwd=root).splitlines()
    skills = root / ".agents" / "skills"
    documents = {
        path
        for path in (root / name for name in listed)
        if path.name == "AGENTS.md" and path.is_file() and not path.is_relative_to(skills)
    }
    for skill in skills.glob("*/"):
        if skill.name not in THIRD_PARTY_SKILLS:
            documents.update(skill.rglob("*.md"))
    return sorted(documents, key=Path.as_posix)
