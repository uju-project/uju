"""문서의 링크가 있는 파일을 가리키는지, 배포하는 파일이 저장소에만 있는 문서를 가리키지 않는지 검사합니다."""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

from repofiles import rule_documents, shown

#: 링크를 검사할 문서. 규칙 문서(`repofiles.rule_documents`)도 함께 검사합니다.
LINK_GLOBS = ("README.md", "CONTRIBUTING.md", "tools/README.md")

#: 배포하는 파일. 앱의 `src/` 와, PyPI 의 설명이 되는 `PYPI.md` 입니다. 앱 README 는 sdist 에 들어갑니다.
SHIPPED_GLOBS = (
    "apps/*/PYPI.md",
    "apps/*/README.md",
    "apps/*/src/**/*.py",
    "apps/*/src/**/*.md",
    "apps/*/src/**/*.toml",
)

#: 마크다운 링크의 `.md` 파일. 절 이름(`#절`)은 뺍니다.
MD_LINK = re.compile(r"\]\(([^)\s]+?\.md)(?:#[^)]*)?\)")
#: 링크 없이 적은 `docs/<경로>.md`.
DOCS_PATH = re.compile(r"(?<![\w/.])docs/[a-z0-9_/-]+\.md")
#: `docs/` 로 가는 상대 경로나 저장소 기준 경로. URL 안의 `/docs/` 는 찾지 않습니다.
DOCS_REFERENCE = re.compile(r"(?:\.\./)+docs/|(?<![\w/.-])docs/")


def broken_links(root: Path, skipped: Iterable[Path] = ()) -> list[str]:
    """문서의 상대 링크와 `docs/<경로>.md` 가운데 없는 파일을 가리키는 것입니다. `skipped` 의 문서는 건너뜁니다."""
    problems = []
    documents = [path for pattern in LINK_GLOBS for path in sorted(root.glob(pattern))]
    for path in [*documents, *rule_documents(root)]:
        if path in skipped:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            targets = {path.parent / target: target for target in _relative_links(line)}
            targets |= {root / target: target for target in DOCS_PATH.findall(line)}
            problems += [
                f"{shown(path, root)}:{number} 없는 파일을 가리킵니다: {target}"
                for file, target in targets.items()
                if not file.is_file()
            ]
    return problems


def unshipped_references(root: Path) -> list[str]:
    """배포하는 파일이 `docs/` 나 다른 앱의 문서를 가리키는 곳입니다. 설치한 사람에게는 그 문서가 없습니다."""
    problems = []
    for path in sorted(path for pattern in SHIPPED_GLOBS for path in root.glob(pattern)):
        if path.name == "AGENTS.md":  # 앱의 pyproject.toml 이 wheel 에서 뺍니다.
            continue
        app = root.joinpath(*path.relative_to(root).parts[:2]).resolve()
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            where = f"{shown(path, root)}:{number}"
            if DOCS_REFERENCE.search(line):
                problems.append(f"{where} 배포하는 파일이 docs/ 를 가리킵니다")
                continue
            problems += [
                f"{where} 배포하는 파일이 함께 배포하지 않는 문서를 가리킵니다: {target}. 링크 대신 앱의 이름을 적으세요"
                for target in _relative_links(line)
                if not (path.parent / target).resolve().is_relative_to(app)
            ]
    return problems


def _relative_links(line: str) -> list[str]:
    return [target for target in MD_LINK.findall(line) if "://" not in target]
