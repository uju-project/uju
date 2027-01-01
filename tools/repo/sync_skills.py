"""`.agents/skills` 의 스킬마다 `.claude/skills` 에 안내 파일을 만듭니다.

Claude Code 는 `.claude/skills` 의 스킬만 읽습니다. 원본은 다른 에이전트도 읽는 `.agents/skills` 에 두고, 여기에는 머리말(이름과
설명)과 원본의 위치만 적은 `SKILL.md` 를 커밋합니다. 클라우드 스레드는 저장소의 hook 을 실행하지 않으므로 세션을 시작할 때
만드는 방식으로는 스킬이 보이지 않습니다.

스킬을 더하거나 지우거나 머리말을 고친 뒤에 실행합니다. 빠뜨리면 `tests/test_sync_skills.py` 가 실패합니다.
"""

from __future__ import annotations

import argparse
import shutil
from collections.abc import Sequence
from pathlib import Path

from repofiles import ROOT


def pointer(skill: Path) -> str:
    """스킬 폴더 하나의 안내 파일 본문입니다."""
    _, front_matter, _ = (skill / "SKILL.md").read_text(encoding="utf-8").split("---\n", 2)
    source = f".agents/skills/{skill.name}"
    return (
        f"---\n{front_matter}---\n\n"
        "<!-- tools/repo/sync_skills.py 가 만듭니다. 손으로 고치지 않습니다. -->\n\n"
        f"이 저장소의 [{source}/SKILL.md](../../../{source}/SKILL.md) 를 읽고 그대로 따릅니다.\n"
        f"그 문서의 상대 경로와 스킬 폴더(CLAUDE_SKILL_DIR)는 `{source}/` 기준입니다.\n"
    )


def pointers(root: Path = ROOT) -> dict[str, str]:
    """`.claude/skills` 에 있어야 할 파일의 상대 경로와 본문입니다."""
    skills = sorted(path.parent for path in (root / ".agents" / "skills").glob("*/SKILL.md"))
    return {f"{skill.name}/SKILL.md": pointer(skill) for skill in skills}


def main(argv: Sequence[str] | None = None) -> int:
    # 인자는 없습니다. `--help` 를 줬을 때 파일을 다시 쓰지 않고 설명만 보여 주려고 읽습니다.
    argparse.ArgumentParser(
        allow_abbrev=False, description=".agents/skills 의 스킬마다 .claude/skills 에 안내 파일을 다시 만듭니다."
    ).parse_args(argv)
    target = ROOT / ".claude" / "skills"
    if target.exists():
        shutil.rmtree(target)  # 지운 스킬이 남지 않게 합니다.
    files = pointers()
    for name, text in files.items():
        (target / name).parent.mkdir(parents=True)
        (target / name).write_text(text, encoding="utf-8", newline="\n")
    print(f"[완료] 스킬 {len(files)}개의 안내 파일을 {target} 에 만들었습니다")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
