"""두 앱의 화면(`static/`)을 옮기는 zip 의 형식입니다. `build_frontend.py` 가 만들고 `unpack_static.py` 가 풉니다.

zip 에는 앱마다 폴더 하나(`ujuboard/`, `ujucluster/`)가 있고 그 안에 그 앱 `static/` 의 내용이 있습니다. 두 앱은 공유
폴더 `web/board-ui` 를 함께 쓰므로 언제나 같은 빌드에서 나온 둘을 함께 옮깁니다.
"""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path

from repofiles import ROOT

APPS = ("ujuboard", "ujucluster")
DEFAULT_ZIP = ROOT / "dist" / "static-boards.zip"


class StaticZipError(Exception):
    """화면을 빌드하거나 zip 으로 옮길 수 없는 이유입니다. 메시지를 그대로 출력합니다."""


def static_dirs() -> dict[str, Path]:
    """앱마다 빌드한 화면이 있는 패키지 안의 폴더입니다."""
    return {app: ROOT / "apps" / app / "src" / app / "static" for app in APPS}


def write_zip(zip_path: Path, sources: dict[str, Path]) -> int:
    """앱마다의 `static/` 을 zip 하나로 묶고 파일의 개수를 반환합니다."""
    files = [
        (path, f"{app}/{path.relative_to(source).as_posix()}")
        for app, source in sources.items()
        for path in sorted(source.rglob("*"))
        if path.is_file()
    ]
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, name in files:
            archive.write(path, name)
    return len(files)


def replace_static(zip_path: Path, targets: dict[str, Path]) -> dict[str, int]:
    """zip 의 내용으로 앱마다의 `static/` 을 통째로 바꾸고, 앱마다 파일의 개수를 반환합니다.

    형식이 다르거나 앱 하나라도 빠진 zip 이면 아무것도 지우지 않고 StaticZipError 를 냅니다.
    """
    if not zip_path.is_file():
        raise StaticZipError(f"zip 파일이 없습니다: {zip_path}")
    with zipfile.ZipFile(zip_path) as archive:
        members: dict[str, list[tuple[zipfile.ZipInfo, Path]]] = {app: [] for app in targets}
        for info in archive.infolist():
            app, _, name = info.filename.partition("/")
            if app not in members:
                raise StaticZipError(f"앱의 폴더({', '.join(targets)})가 아닌 항목이 있습니다: {info.filename}")
            target = targets[app] / name
            if not target.resolve().is_relative_to(targets[app].resolve()):
                raise StaticZipError(f"앱의 폴더 밖에 풀리는 항목이 있습니다: {info.filename}")
            if not info.is_dir():
                members[app].append((info, target))
        if missing := [app for app, files in members.items() if not files]:
            raise StaticZipError(f"앱의 폴더가 빠졌습니다: {', '.join(missing)}")

        for app, files in members.items():
            if targets[app].exists():
                shutil.rmtree(targets[app])
            for info, target in files:
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, target.open("wb") as out:
                    shutil.copyfileobj(source, out)
    return {app: len(files) for app, files in members.items()}
