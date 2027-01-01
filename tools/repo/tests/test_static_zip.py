"""두 앱의 화면을 zip 하나로 묶고 풉니다."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from repofiles import ROOT
from static_zip import APPS, StaticZipError, replace_static, write_zip


@pytest.fixture
def installed(tmp_path: Path) -> dict[str, Path]:
    """앱마다의 `static/` 입니다. 지난번 빌드의 파일이 하나 들어 있습니다."""
    folders = {app: tmp_path / "installed" / app for app in APPS}
    for folder in folders.values():
        folder.mkdir(parents=True)
        (folder / "index-old.js").write_text("// old", encoding="utf-8")
    return folders


def _files(folder: Path) -> dict[str, str]:
    return {
        path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8")
        for path in folder.rglob("*")
        if path.is_file()
    }


def test_round_trip_replaces_every_app(tmp_path: Path, installed: dict[str, Path]) -> None:
    built = {app: tmp_path / "built" / app for app in APPS}
    for app, folder in built.items():
        (folder / "assets").mkdir(parents=True)
        (folder / "index.html").write_text(app, encoding="utf-8")
        (folder / "assets" / "index-new.js").write_text("// new", encoding="utf-8")
    zip_path = tmp_path / "out" / "static-boards.zip"

    assert write_zip(zip_path, built) == 2 * len(APPS)
    assert replace_static(zip_path, installed) == dict.fromkeys(APPS, 2)
    for app, folder in installed.items():
        assert _files(folder) == {"index.html": app, "assets/index-new.js": "// new"}


@pytest.mark.parametrize(
    ("names", "message"),
    [
        (["index.html"], "앱의 폴더.*가 아닌 항목"),
        (["ujuboard/index.html"], "빠졌습니다: ujucluster"),
        (["ujuboard/index.html", "ujucluster/index.html", "ujucluster/../../escape.txt"], "밖에 풀리는 항목"),
    ],
)
def test_a_wrong_zip_replaces_nothing(
    tmp_path: Path, installed: dict[str, Path], names: list[str], message: str
) -> None:
    zip_path = tmp_path / "wrong.zip"
    with zipfile.ZipFile(zip_path, "w") as archive:
        for name in names:
            archive.writestr(name, "x")

    with pytest.raises(StaticZipError, match=message):
        replace_static(zip_path, installed)
    assert all(_files(folder) == {"index-old.js": "// old"} for folder in installed.values())


def test_the_readmes_name_every_app_in_the_zip() -> None:
    described = [
        text
        for path in (ROOT / "README.md", ROOT / "tools" / "README.md", *ROOT.glob("apps/*/README.md"))
        if "static-boards.zip" in (text := path.read_text(encoding="utf-8"))
    ]
    assert described and all(app in text for text in described for app in APPS)
