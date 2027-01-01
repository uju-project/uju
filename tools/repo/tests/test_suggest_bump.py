"""커밋의 type 으로 다음 버전과 `uv version` 의 인자를 정합니다."""

from __future__ import annotations

import pytest
from suggest_bump import Commit, Package, bound_notes, packages_in_release_order, suggest


def _suggest(version: str, base_tag: str | None, *types: str, breaking: bool = False):
    commits = [Commit(sha="abc1234", subject=f"{kind}: x", type=kind, breaking=breaking) for kind in types]
    return suggest(Package("demo", "apps/demo", version), base_tag, commits)


@pytest.mark.parametrize(
    ("version", "base_tag", "types", "expected"),
    [
        ("0.7.1", "demo/v0.7.1", ["fix", "docs"], ("patch", "0.7.2", "--bump patch")),
        ("0.7.1", "demo/v0.7.1", ["fix", "feat"], ("minor", "0.8.0", "--bump minor")),
        ("0.7.1", "demo/v0.7.1", ["docs", "test"], (None, None, None)),
        ("0.7.1", "demo/v0.7.1", ["wip"], ("patch", "0.7.2", "--bump patch")),
        # 개발판이 이미 올린 번호로 충분하면 그 번호로 냅니다.
        ("0.39.0.dev8", "demo/v0.38.0", ["feat", "fix"], ("minor", "0.39.0", "--bump stable")),
        ("0.38.1.dev2", "demo/v0.38.0", ["feat"], ("minor", "0.39.0", "0.39.0")),
        ("0.1.0.dev1", None, ["feat"], ("minor", "0.1.0", "--bump stable")),
        ("0.6.0.dev1", "demo/v0.5.0", ["docs"], (None, None, None)),
    ],
)
def test_the_largest_change_decides_the_version(version, base_tag, types, expected) -> None:
    found = _suggest(version, base_tag, *types)
    assert (found.level, found.version, found.bump_arguments) == expected


def test_a_breaking_change_is_minor_until_1_0() -> None:
    assert _suggest("0.7.1", "demo/v0.7.1", "fix", breaking=True).version == "0.8.0"
    assert _suggest("1.7.1", "demo/v1.7.1", "fix", breaking=True).version == "2.0.0"


@pytest.mark.parametrize("version", ["1.0", "0.39.0rc1", "0.39.0.post1"])
def test_other_version_forms_are_refused(version: str) -> None:
    with pytest.raises(SystemExit, match="X.Y.Z"):
        _suggest(version, None, "fix")


def test_an_app_comes_after_the_apps_it_depends_on() -> None:
    packages = packages_in_release_order()
    names = [package.name for package in packages]
    assert sorted(names) == ["uju", "ujuboard", "ujucluster"]
    assert names[0] == "uju"
    assert all(package.requires.keys() == {"uju"} for package in packages[1:])


def test_a_dependent_app_is_told_which_bound_to_check() -> None:
    board = Package("ujuboard", "apps/ujuboard", "0.6.0", {"uju": "uju>=0.37.0"})
    released = suggest(Package("uju", "apps/uju", "0.38.0"), "uju/v0.38.0", [Commit("abc1234", "feat: x", "feat")])
    unchanged = suggest(Package("uju", "apps/uju", "0.38.0"), "uju/v0.38.0", [])

    (note,) = bound_notes(board, [released])
    assert "uju 0.39.0 을 먼저 릴리스하고" in note and "`uju>=0.37.0` 를 `uju>=0.39.0` 으로" in note
    assert bound_notes(board, [unchanged]) == []
    assert bound_notes(released.package, [released]) == []
