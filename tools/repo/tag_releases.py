"""`main` 의 릴리스 커밋에 태그 `<패키지>/v<버전>` 을 답니다.

`.github/workflows/release-tags.yml` 이 `main` 에 push 할 때마다 실행합니다. 태그는 이 도구만 답니다. 사람과 도구가 같은
이름의 태그를 따로 만들면 저장소마다 내용이 달라져 push 와 fetch 가 실패합니다.

릴리스 커밋은 제목이 `build(<패키지>): <버전> 릴리스` 인 커밋입니다. 병합 커밋은 제외합니다. 실행이 한 번 빠져도 다음
실행이 태그를 달 수 있도록 언제나 이력 전체를 읽습니다.

저장소의 첫 커밋(부모가 없는 커밋)만 여러 패키지를 한 번에 릴리스할 수 있습니다. 이력 없이 시작한 저장소에는 그 커밋
앞에 패키지마다의 릴리스 커밋을 둘 곳이 없습니다. 제목은 `build: <패키지> <버전>, <패키지> <버전> 릴리스` 입니다.

아래 가운데 하나라도 있으면 태그를 하나도 만들지 않고 종료 코드 1 로 끝납니다.

- 제목이 릴리스 커밋처럼 보이지만 위 형식이 아니고, 그 커밋에 태그도 없습니다.
- 제목의 패키지나 버전이 그 커밋의 `apps/*/pyproject.toml` 과 다릅니다.
- 같은 이름의 태그가 이미 다른 커밋에 있습니다. 있는 태그는 바꾸지 않습니다.

    python tools/repo/tag_releases.py            # 달 태그를 출력만 합니다
    python tools/repo/tag_releases.py --push     # 태그를 만들어 원격에 올립니다
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import NamedTuple

import tomllib
from repofiles import ROOT, git, run_git

RELEASE_SUBJECT = re.compile(r"build\((?P<package>[A-Za-z0-9._-]+)\): (?P<version>\S+) 릴리스")
_ITEM = r"[A-Za-z0-9._-]+ \S+"
FIRST_SUBJECT = re.compile(rf"build: (?P<items>{_ITEM}(?:, {_ITEM})*) 릴리스")
RELEASE_LIKE = re.compile(r"build\(.*릴리스")


class Release(NamedTuple):
    sha: str
    package: str
    version: str

    @property
    def tag(self) -> str:
        return f"{self.package}/v{self.version}"


class Plan(NamedTuple):
    create: list[Release]
    existing: list[Release]
    """이미 그 커밋에 태그가 있는 릴리스입니다."""
    errors: list[str]


def plan(ref: str, *, root: Path = ROOT) -> Plan:
    """`ref` 까지의 이력에서 만들 태그를 정합니다. 오래된 릴리스가 먼저입니다."""
    found = Plan([], [], [])
    owners: dict[str, str] = {}
    log = git("log", "--no-merges", "--reverse", "--format=%h%x00%H%x00%P%x00%s", ref, "--", cwd=root)
    for line in log.splitlines():
        short, sha, parents, subject = line.split("\0")
        releases = _releases(sha, subject, first=not parents)
        if releases is None:
            # 범위가 없는 `build:` 는 릴리스가 아닌 커밋에도 쓰므로, 첫 커밋의 제목 꼴과 똑같을 때만 잘못 쓴 것으로 봅니다.
            wrong = RELEASE_LIKE.match(subject) or FIRST_SUBJECT.fullmatch(subject)
            if wrong and not git("tag", "--points-at", sha, cwd=root):
                found.errors.append(
                    f"{short}: 제목이 `build(<패키지>): <버전> 릴리스` 형식이 아닙니다: {subject}\n"
                    "  여러 패키지를 한 번에 릴리스하는 `build: <패키지> <버전>, … 릴리스` 는 저장소의 첫 커밋에만 씁니다"
                )
            continue
        versions = _versions(sha, root)
        for release in releases:
            tagged = _tagged_commit(release.tag, root)
            if (version := versions.get(release.package)) != release.version:
                found.errors.append(
                    f"{short}: 제목은 {release.package} {release.version} 인데 그 커밋의 pyproject.toml 에는 "
                    + (f"{version} 입니다" if version else "그 패키지가 없습니다")
                )
            elif (owner := owners.setdefault(release.tag, short)) != short:
                found.errors.append(f"{short}: {release.tag} 의 릴리스 커밋이 둘입니다. 다른 하나는 {owner} 입니다")
            elif tagged is None:
                found.create.append(release)
            elif tagged == sha:
                found.existing.append(release)
            else:
                found.errors.append(f"{short}: 태그 {release.tag} 가 이미 다른 커밋 {tagged[:10]} 에 있습니다")
    return found


def _releases(sha: str, subject: str, *, first: bool) -> list[Release] | None:
    """제목이 말하는 릴리스입니다. 릴리스 커밋의 제목이 아니면 None 입니다. `first` 는 부모가 없는 커밋인지입니다."""
    if match := RELEASE_SUBJECT.fullmatch(subject):
        return [Release(sha, match["package"], match["version"])]
    if first and (match := FIRST_SUBJECT.fullmatch(subject)):
        return [Release(sha, *item.split(" ")) for item in match["items"].split(", ")]
    return None


def _versions(sha: str, root: Path) -> dict[str, str]:
    """그 커밋의 `apps/*/pyproject.toml` 에 적힌 패키지마다의 버전입니다."""
    versions = {}
    for path in git("ls-tree", "-r", "--name-only", sha, "--", "apps", cwd=root).splitlines():
        if re.fullmatch(r"apps/[^/]+/pyproject\.toml", path):
            project = tomllib.loads(git("show", f"{sha}:{path}", cwd=root)).get("project", {})
            versions[project.get("name")] = project.get("version")
    return versions


def _tagged_commit(tag: str, root: Path) -> str | None:
    found = run_git("rev-parse", "-q", "--verify", f"refs/tags/{tag}^{{commit}}", cwd=root, check=False)
    return found.stdout.strip() if found.returncode == 0 else None


def create_and_push(releases: list[Release], remote: str, *, root: Path = ROOT) -> str | None:
    """태그를 만들어 한 번에 올립니다. 올리지 못하면 만든 태그를 지우고 git 의 오류를 반환합니다."""
    for release in releases:
        git("tag", "-a", release.tag, "-m", f"{release.package} {release.version}", release.sha, cwd=root)
    refs = [f"refs/tags/{release.tag}" for release in releases]
    pushed = run_git("push", "--atomic", remote, *refs, cwd=root, check=False)
    if pushed.returncode == 0:
        return None
    git("tag", "-d", *(release.tag for release in releases), cwd=root)
    return pushed.stderr.strip()


def main(argv: list[str] | None = None, *, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description="main 의 릴리스 커밋에 릴리스 태그를 답니다.")
    parser.add_argument("--ref", default="HEAD", help="이 커밋까지의 이력을 읽습니다 (기본: HEAD)")
    parser.add_argument("--push", action="store_true", help="태그를 만들어 --remote 에 올립니다")
    parser.add_argument("--remote", default="origin", help="태그를 올릴 원격 (기본: origin)")
    args = parser.parse_args(argv)
    if args.ref.startswith("-"):
        parser.error(f"--ref 가 커밋이 아닙니다: {args.ref}")

    create, existing, errors = plan(args.ref, root=root)
    if errors:
        for error in errors:
            print(f"[오류] {error}", file=sys.stderr)
        print("태그를 만들지 않았습니다.", file=sys.stderr)
        return 1
    if args.push and create and (failure := create_and_push(create, args.remote, root=root)):
        print(f"[오류] {args.remote} 에 태그를 올리지 못했습니다\n{failure}", file=sys.stderr)
        return 1
    for release in create:
        print(f"[{'완료' if args.push else '예정'}] {release.tag} -> {release.sha[:10]}")
    print(f"새 태그 {len(create)}개, 이미 있는 태그 {len(existing)}개")
    return 0


if __name__ == "__main__":
    sys.exit(main())
