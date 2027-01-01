"""문서의 링크가 있는 파일을 가리키고, 배포하는 파일이 저장소에만 있는 문서를 가리키지 않습니다."""

from __future__ import annotations

from pathlib import Path

import pytest
from doclinks import broken_links, unshipped_references
from repofiles import ROOT, git


@pytest.fixture
def root(tmp_path: Path) -> Path:
    git("init", "-q", cwd=tmp_path)
    return tmp_path


def _write(root: Path, name: str, *lines: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_links_to_missing_files_are_found(root: Path) -> None:
    _write(root, "docs/issues/0001-plan.md", "# 계획")
    old = _write(root, "docs/issues/0002-old.md", "[지운 문서](removed.md)")
    _write(
        root,
        "README.md",
        "[계획](docs/issues/0001-plan.md#배경), `docs/issues/0001-plan.md`, [밖](https://example.com/a.md)",
        "[없음](docs/none.md)",
    )
    _write(root, "AGENTS.md", "근거는 docs/issues/0009-gone.md 입니다.")
    assert broken_links(root, {old}) == [
        "README.md:2 없는 파일을 가리킵니다: docs/none.md",
        "AGENTS.md:1 없는 파일을 가리킵니다: docs/issues/0009-gone.md",
    ]


def test_shipped_files_point_only_to_what_is_shipped(root: Path) -> None:
    _write(
        root,
        "apps/sample/README.md",
        "[배경](../../docs/reference/sessions.md)",
        "[다른 앱](../other/README.md#index)",
        "[안내](src/sample/guide.md), [밖](https://example.com/docs/guide.md)",
    )
    _write(root, "apps/sample/src/sample/guide.md", "# 안내")
    _write(root, "apps/sample/src/sample/module.py", '"""근거는 `docs/issues/0001-plan.md` 입니다."""')
    # 배포하지 않는 파일은 docs 를 가리켜도 됩니다.
    _write(root, "apps/sample/src/sample/AGENTS.md", "[계획](../../../../docs/issues/0001-plan.md)")
    _write(root, "apps/sample/tests/test_sample.py", '"""`docs/issues/0001-plan.md`"""')

    problems = unshipped_references(root)
    assert [problem.partition(" ")[0] for problem in problems] == [
        "apps/sample/README.md:1",
        "apps/sample/README.md:2",
        "apps/sample/src/sample/module.py:1",
    ]
    assert "../other/README.md" in problems[1]


def test_the_repository_passes() -> None:
    assert broken_links(ROOT) == []
    assert unshipped_references(ROOT) == []
