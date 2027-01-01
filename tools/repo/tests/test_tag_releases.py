"""릴리스 커밋에 태그를 답니다. 임시 저장소와 원격을 만들어 git 을 실제로 실행합니다."""

from __future__ import annotations

from pathlib import Path

import pytest
import tag_releases
from repofiles import git


def _set_version(repo: Path, version: str, name: str = "demo-app") -> None:
    project = repo / "apps" / name / "pyproject.toml"
    project.parent.mkdir(parents=True, exist_ok=True)
    project.write_text(f'[project]\nname = "{name}"\nversion = "{version}"\n', encoding="utf-8")


def _commit(repo: Path, subject: str) -> str:
    git("add", "-A", cwd=repo)
    git("commit", "-q", "--allow-empty", "-m", subject, cwd=repo)
    return git("rev-parse", "HEAD", cwd=repo).strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """원격 `origin` 이 있고 `demo-app` 0.1.0 이 커밋된 저장소입니다."""
    git("init", "-q", "--bare", "remote.git", cwd=tmp_path)
    git("init", "-q", "-b", "main", "work", cwd=tmp_path)
    work = tmp_path / "work"
    for key, value in {
        "user.name": "test",
        "user.email": "test@example.com",
        "commit.gpgsign": "false",
        "tag.gpgsign": "false",
        "remote.origin.url": str(tmp_path / "remote.git"),
    }.items():
        git("config", key, value, cwd=work)
    _set_version(work, "0.1.0")
    _commit(work, "feat(demo-app): 시작")
    return work


def _tags(repo: Path) -> dict[str, str]:
    """로컬 태그마다 가리키는 커밋입니다."""
    listing = git("for-each-ref", "refs/tags", "--format=%(refname:short) %(*objectname)", cwd=repo)
    return dict(line.split() for line in listing.splitlines())


def _remote_tags(repo: Path) -> list[str]:
    listing = git("ls-remote", "--tags", "--refs", "origin", cwd=repo)
    return sorted(line.partition("refs/tags/")[2] for line in listing.splitlines())


def test_a_release_commit_is_tagged_and_pushed(repo: Path) -> None:
    _set_version(repo, "0.2.0.dev1")
    _commit(repo, "build(demo-app): 0.2.0.dev1 개발판")
    _set_version(repo, "0.2.0")
    release = _commit(repo, "build(demo-app): 0.2.0 릴리스")
    _commit(repo, "fix(demo-app): 그 뒤의 커밋")

    assert tag_releases.main([], root=repo) == 0
    assert _tags(repo) == {}  # `--push` 가 없으면 출력만 합니다.

    assert tag_releases.main(["--push"], root=repo) == 0
    assert _tags(repo) == {"demo-app/v0.2.0": release}
    assert git("tag", "-l", "--format=%(contents:subject)", "demo-app/v0.2.0", cwd=repo).strip() == "demo-app 0.2.0"
    assert _remote_tags(repo) == ["demo-app/v0.2.0"]

    # 이미 있는 태그는 그대로 둡니다.
    before = git("rev-parse", "refs/tags/demo-app/v0.2.0", cwd=repo)
    assert tag_releases.main(["--push"], root=repo) == 0
    assert git("rev-parse", "refs/tags/demo-app/v0.2.0", cwd=repo) == before


def test_a_tag_on_another_commit_stops_everything(repo: Path) -> None:
    base = git("rev-parse", "HEAD", cwd=repo).strip()
    git("tag", "-a", "demo-app/v0.3.0", "-m", "손으로 단 태그", base, cwd=repo)
    for version in ("0.2.0", "0.3.0"):
        _set_version(repo, version)
        _commit(repo, f"build(demo-app): {version} 릴리스")

    assert tag_releases.main(["--push"], root=repo) == 1
    assert _tags(repo) == {"demo-app/v0.3.0": base}
    assert _remote_tags(repo) == []


@pytest.mark.parametrize(
    ("subject", "error"),
    [
        ("build(demo-app): 0.2.0 릴리스", "pyproject.toml 에는 0.1.0 입니다"),
        ("build(other): 1.0.0 릴리스", "그 패키지가 없습니다"),
        ("build(Demo_App): 0.1.0 릴리스", "그 패키지가 없습니다"),
        ("build(demo-app,other): 0.2.0 와 1.0.0 릴리스", "형식이 아닙니다"),
    ],
)
def test_a_subject_that_does_not_match_is_an_error(repo: Path, subject: str, error: str) -> None:
    _commit(repo, subject)
    found = tag_releases.plan("HEAD", root=repo)
    assert found.create == []
    assert len(found.errors) == 1 and error in found.errors[0]


def test_an_old_subject_that_already_has_a_tag_is_skipped(repo: Path) -> None:
    _commit(repo, "build(demo-app,other): 0.2.0 와 1.0.0 릴리스")
    git("tag", "-a", "demo-app/v0.2.0", "-m", "예전 태그", "HEAD", cwd=repo)
    assert tag_releases.plan("HEAD", root=repo) == ([], [], [])


def test_the_first_commit_may_release_several_packages(tmp_path: Path) -> None:
    # 이력 없이 시작한 저장소입니다. 첫 커밋 앞에는 패키지마다의 릴리스 커밋을 둘 곳이 없습니다.
    git("init", "-q", "--bare", "remote.git", cwd=tmp_path)
    git("init", "-q", "-b", "main", "work", cwd=tmp_path)
    work = tmp_path / "work"
    settings = {
        "user.name": "test",
        "user.email": "test@example.com",
        "commit.gpgsign": "false",
        "tag.gpgsign": "false",
    }
    for key, value in {**settings, "remote.origin.url": str(tmp_path / "remote.git")}.items():
        git("config", key, value, cwd=work)
    _set_version(work, "0.40.0", "one")
    _set_version(work, "0.9.0", "two")
    first = _commit(work, "build: one 0.40.0, two 0.9.0 릴리스")
    _set_version(work, "0.9.1", "two")
    later = _commit(work, "build(two): 0.9.1 릴리스")

    assert tag_releases.main(["--push"], root=work) == 0
    assert _tags(work) == {"one/v0.40.0": first, "two/v0.9.0": first, "two/v0.9.1": later}
    assert _remote_tags(work) == ["one/v0.40.0", "two/v0.9.0", "two/v0.9.1"]


def test_only_the_first_commit_may_release_several_packages(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _set_version(repo, "0.2.0")
    _commit(repo, "build: demo-app 0.2.0 릴리스")
    assert tag_releases.main(["--push"], root=repo) == 1
    assert "첫 커밋에만 씁니다" in capsys.readouterr().err
    assert _tags(repo) == {}


def test_a_build_commit_that_only_mentions_a_release_is_not_an_error(repo: Path) -> None:
    _commit(repo, "build: 릴리스 워크플로의 actions 버전을 올림")
    assert tag_releases.main(["--push"], root=repo) == 0
    assert _tags(repo) == {}


def test_the_first_commit_must_hold_the_versions_it_names(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    git("init", "-q", "-b", "main", cwd=tmp_path)
    for key, value in {"user.name": "test", "user.email": "test@example.com", "commit.gpgsign": "false"}.items():
        git("config", key, value, cwd=tmp_path)
    _set_version(tmp_path, "0.40.0.dev1", "one")
    _commit(tmp_path, "build: one 0.40.0 릴리스")
    assert tag_releases.main([], root=tmp_path) == 1
    assert "pyproject.toml 에는 0.40.0.dev1 입니다" in capsys.readouterr().err


def test_the_release_commit_is_tagged_not_the_merge(repo: Path) -> None:
    git("checkout", "-q", "-b", "side", cwd=repo)
    _set_version(repo, "0.2.0")
    release = _commit(repo, "build(demo-app): 0.2.0 릴리스")
    git("checkout", "-q", "main", cwd=repo)
    git("merge", "-q", "--no-ff", "-m", "build(demo-app): 0.2.0 릴리스", "side", cwd=repo)

    found = tag_releases.plan("HEAD", root=repo)
    assert found.errors == []
    assert [release_.sha for release_ in found.create] == [release]


def test_a_failed_push_leaves_no_local_tag(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _set_version(repo, "0.2.0")
    _commit(repo, "build(demo-app): 0.2.0 릴리스")
    git("config", "remote.origin.url", str(repo.parent / "missing.git"), cwd=repo)

    assert tag_releases.main(["--push"], root=repo) == 1
    assert "origin 에 태그를 올리지 못했습니다" in capsys.readouterr().err
    assert _tags(repo) == {}


def test_a_ref_that_looks_like_an_option_is_refused(repo: Path) -> None:
    with pytest.raises(SystemExit):
        tag_releases.main(["--ref=--output=x"], root=repo)
