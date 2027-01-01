"""마지막 릴리스 뒤의 커밋을 읽어 패키지마다 다음 버전과 실행할 명령을 제안합니다. 번호를 직접 바꾸지는 않습니다.

버전은 `main` 에서 릴리스할 때만 올립니다. 브랜치의 커밋은 Conventional Commits 의 type 과 `!` 로 변경의 크기만 적고, 이
도구가 릴리스 직전에 그것을 모읍니다. 절차와 판정 규칙은 스킬 `release` 에 있습니다.

태그 `<패키지>/v<버전>` 가운데 대상 커밋에서 닿는 가장 최근 것 뒤로, 그 앱의 폴더를 바꾼 커밋만 셉니다. `site/` 나
`tools/` 만 바꾼 커밋은 어느 배포물에도 들어가지 않으므로 세지 않습니다. 병합 커밋도 세지 않습니다.

출력은 릴리스할 순서입니다. 다른 앱에 의존하는 앱은 그 앱을 먼저 릴리스해야 의존성의 하한을 새 번호로 올릴 수 있습니다.

    uv run python tools/repo/suggest_bump.py                  # 모든 패키지
    uv run python tools/repo/suggest_bump.py --package uju    # 한 패키지
    uv run python tools/repo/suggest_bump.py --ref main -v    # 다른 커밋을 기준으로, 센 커밋까지 출력
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from graphlib import TopologicalSorter

from repofiles import app_projects, git, run_git

#: 앱의 폴더 밖에 있지만 그 앱의 배포물에 들어가는 경로. 두 앱의 화면은 공유 폴더와 루트의 잠금 파일로도 바뀝니다.
SHARED_PATHS = {
    "ujuboard": ("web/board-ui", "package-lock.json"),
    "ujucluster": ("web/board-ui", "package-lock.json"),
}

#: 커밋의 type 이 올리는 버전 요소. None 이면 그 커밋만으로는 릴리스하지 않습니다. 표에 없는 type 은 patch 로 봅니다.
LEVELS = {
    "feat": "minor",
    **dict.fromkeys(("fix", "perf", "refactor", "build"), "patch"),
    **dict.fromkeys(("docs", "test", "style", "chore", "ci"), None),
}

VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)(\.dev\d+)?")
SUBJECT = re.compile(r"([a-z]+)(?:\([^)]*\))?(!)?:\s")
REQUIREMENT_NAME = re.compile(r"[A-Za-z0-9_.-]+")


@dataclass(frozen=True)
class Package:
    name: str
    folder: str
    version: str
    requires: dict[str, str] = field(default_factory=dict)
    """이 저장소의 다른 앱 가운데 의존하는 것의 이름과 요구 사항(`uju>=0.39.0`)입니다."""


@dataclass(frozen=True)
class Commit:
    sha: str
    subject: str
    type: str
    breaking: bool = False


@dataclass(frozen=True)
class Suggestion:
    package: Package
    base_tag: str | None
    commits: list[Commit]
    level: str | None = None
    version: str | None = None
    bump_arguments: str | None = None
    """`uv version --package <이름>` 뒤에 붙일 인자입니다. 릴리스할 것이 없으면 이 셋이 모두 None 입니다."""
    notes: list[str] = field(default_factory=list)


# =============================================================================
# 패키지와 커밋
# =============================================================================
def packages_in_release_order() -> list[Package]:
    """`apps/` 의 패키지입니다. 다른 앱에 의존하는 앱은 그 앱 뒤에 둡니다."""
    projects = app_projects()
    names = {project["name"] for project in projects.values()}
    found = {}
    for folder, project in projects.items():
        requirements = {REQUIREMENT_NAME.match(text)[0]: text for text in project.get("dependencies", ())}
        requires = {name: text for name, text in requirements.items() if name in names}
        found[project["name"]] = Package(project["name"], folder, project["version"], requires)
    order = TopologicalSorter({name: package.requires for name, package in found.items()}).static_order()
    return [found[name] for name in order]


def last_release_tag(package: Package, ref: str) -> str | None:
    described = run_git("describe", "--tags", "--abbrev=0", "--match", f"{package.name}/v*", ref, check=False)
    return described.stdout.strip() if described.returncode == 0 else None


def commits_since(package: Package, base_tag: str | None, ref: str) -> list[Commit]:
    """기준 태그 뒤로 패키지를 바꾼 커밋입니다. 최신 커밋이 먼저입니다."""
    commits = f"{base_tag}..{ref}" if base_tag else ref
    paths = (package.folder, *SHARED_PATHS.get(package.name, ()))
    log = git("log", "--no-merges", "--format=%h%x1f%s%x1f%b%x1e", commits, "--", *paths)
    found = []
    for record in log.split("\x1e"):
        if not record.strip():
            continue
        sha, subject, body = record.strip("\n").split("\x1f")
        match = SUBJECT.match(subject)
        breaking = bool(match and match[2]) or "BREAKING CHANGE:" in body
        found.append(Commit(sha, subject, match[1] if match else "(형식 아님)", breaking))
    return found


# =============================================================================
# 판정
# =============================================================================
def suggest(package: Package, base_tag: str | None, commits: list[Commit]) -> Suggestion:
    """커밋의 type 으로 다음 버전을 정합니다."""
    match = VERSION.fullmatch(package.version)
    if match is None:
        raise SystemExit(f"[오류] {package.name}: X.Y.Z 나 X.Y.Z.devN 이 아닌 버전입니다: {package.version}")
    current, is_dev = _numbers(match.group(1, 2, 3)), match[4] is not None

    notes = []
    if base_tag is None:
        notes.append("릴리스 태그가 없어 모든 커밋을 셌습니다")
    if unknown := sorted({commit.type for commit in commits} - LEVELS.keys()):
        notes.append(f"모르는 type 은 patch 로 봤습니다: {', '.join(unknown)}")

    levels = {LEVELS.get(commit.type, "patch") for commit in commits}
    if any(commit.breaking for commit in commits):
        level = "major" if current[0] else "minor"
        notes.append("호환을 깨는 변경이 있습니다. 1.0 이상으로 올릴지는 사람이 정합니다")
    elif found := levels & {"minor", "patch"}:
        level = min(found)
    else:
        return Suggestion(package, base_tag, commits, notes=notes)

    if not is_dev:
        version, arguments = _bump(current, level), f"--bump {level}"
        notes.append(f"먼저 시험하려면 개발판 {_text(version)}.dev1 을 만듭니다(스킬 release 의 「개발판」)")
    else:
        # 개발판의 번호는 이미 올린 것입니다. 그 뒤에 더 큰 변경이 들어왔을 때만 번호를 다시 정합니다.
        released = VERSION.fullmatch(base_tag.partition("/v")[2]) if base_tag else None
        required = _bump(_numbers(released.group(1, 2, 3)), level) if released else current
        version, arguments = current, "--bump stable"
        if required > current:
            version, arguments = required, _text(required)
            notes.append(f"개발판의 번호 {_text(current)} 로는 모자랍니다. 다음 개발판은 {_text(required)}.dev1 입니다")
    return Suggestion(package, base_tag, commits, level, _text(version), arguments, notes)


def _numbers(parts: tuple[str, ...]) -> tuple[int, ...]:
    return tuple(int(part) for part in parts)


def _text(version: tuple[int, ...]) -> str:
    return ".".join(map(str, version))


def _bump(version: tuple[int, ...], level: str) -> tuple[int, ...]:
    major, minor, patch = version
    return {"major": (major + 1, 0, 0), "minor": (major, minor + 1, 0), "patch": (major, minor, patch + 1)}[level]


def bound_notes(package: Package, suggestions: list[Suggestion]) -> list[str]:
    """함께 릴리스하는 앱에 건 하한(`uju>=0.39.0`) 가운데 확인할 것입니다."""
    notes = []
    for other in suggestions:
        if other.version is None:
            continue
        name = other.package.name
        if requirement := package.requires.get(name):
            notes.append(
                f"{name} {other.version} 을 먼저 릴리스하고, 새 기능을 쓰면 {package.folder}/pyproject.toml 의 "
                f"`{requirement}` 를 `{name}>={other.version}` 으로 고친 뒤 이 도구를 다시 실행하세요"
            )
    return notes


# =============================================================================
# 출력
# =============================================================================
def render(suggestion: Suggestion, *, verbose: bool) -> str:
    package, commits = suggestion.package, suggestion.commits
    counts = ", ".join(f"{kind} {count}" for kind, count in Counter(commit.type for commit in commits).most_common())
    lines = [
        f"{package.name} {package.version}",
        f"  {suggestion.base_tag or '처음'} 부터 커밋 {len(commits)}개" + (f" ({counts})" if counts else ""),
    ]
    if suggestion.version is None:
        lines.append("  릴리스할 변경이 없습니다")
    else:
        lines += [
            f"  다음 버전: {suggestion.version} ({suggestion.level})",
            f"    uv version --package {package.name} {suggestion.bump_arguments}",
            f'    git commit -am "build({package.name}): {suggestion.version} 릴리스"',
        ]
    lines += [f"  ! {note}" for note in suggestion.notes]
    if verbose:
        lines += [f"    {'!' if commit.breaking else ' '} {commit.sha} {commit.subject}" for commit in commits]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    packages = packages_in_release_order()
    parser = argparse.ArgumentParser(description="마지막 릴리스 뒤의 커밋으로 패키지마다 다음 버전을 제안합니다.")
    parser.add_argument(
        "--package",
        action="append",
        choices=[package.name for package in packages],
        help="이 패키지만 출력합니다. 여러 번 쓸 수 있습니다 (기본: 전부)",
    )
    parser.add_argument("--ref", default="HEAD", help="여기까지의 커밋을 셉니다 (기본: HEAD)")
    parser.add_argument("-v", "--verbose", action="store_true", help="센 커밋도 출력합니다")
    args = parser.parse_args(argv)

    branch = git("rev-parse", "--abbrev-ref", args.ref).strip()
    if args.ref == "HEAD" and branch != "main":
        print(f"[주의] 지금 브랜치는 {branch} 입니다. 버전은 main 에서 릴리스할 때 올립니다\n")

    suggestions = []
    for package in packages:
        base_tag = last_release_tag(package, args.ref)
        suggestions.append(suggest(package, base_tag, commits_since(package, base_tag, args.ref)))
    for suggestion in suggestions:
        if args.package is None or suggestion.package.name in args.package:
            suggestion.notes.extend(bound_notes(suggestion.package, suggestions))
            print(render(suggestion, verbose=args.verbose), end="\n\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
