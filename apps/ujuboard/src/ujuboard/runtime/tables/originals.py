"""고친 표를 만든 원본을 기록하고, 「원본에 반영」에서 원본 파일을 바꿉니다."""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import tempfile
import time
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from uju.publish import MANIFEST_FILENAME
from uju.tables.signatures import Stamp

from ...errors import BoardError

#: 폴더에 쓸 수 있는지 다시 확인하기까지의 시간(초)입니다. 화면은 표를 고칠 때마다 목록을 다시 읽습니다.
_RECHECK_SECONDS = 30.0


class Origin(NamedTuple):
    """표를 복사한 원본 파일입니다. 고친 표와 백업 옆의 `<이름>.source.json` 에 적습니다."""

    path: Path
    #: 복사한 때의 크기와 수정 시각입니다.
    stamp: Stamp

    def write(self, table: Path) -> None:
        record = {"path": str(self.path), "size": self.stamp.size, "mtime_ns": self.stamp.modified_ns}
        origin_file(table).write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")

    @classmethod
    def read(cls, table: Path) -> Origin | None:
        """`table` 옆에 적은 원본입니다. 읽을 수 없으면 `None` 입니다."""
        try:
            record = json.loads(origin_file(table).read_text(encoding="utf-8"))
            return cls(Path(record["path"]), Stamp(record["size"], record["mtime_ns"]))
        except (OSError, ValueError, LookupError, TypeError):
            return None


def origin_file(table: Path) -> Path:
    """표의 원본을 적는 파일입니다. 확장자가 parquet 이 아니므로 표 풀이 읽지 않습니다."""
    return table.with_name(f"{table.stem}.source.json")


class WriteChecks:
    """원본 파일을 바꿀 수 있는지 확인합니다. 폴더에 쓸 수 있는지는 잠시 기억합니다."""

    def __init__(self) -> None:
        #: 폴더마다 확인한 시각과, 쓸 수 없는 이유입니다.
        self._folders: dict[Path, tuple[float, str | None]] = {}

    def refusal(self, original: Path, *, recheck: bool = False) -> str | None:
        """원본 파일을 바꿀 수 없는 이유입니다. 바꿀 수 있으면 `None` 입니다."""
        if manifest := _publish_manifest(original):
            return (
                f"This table is in a published folder and is not changed ({manifest} exists). Publish the edited "
                "values in the tables of a new version."
            )
        if original.is_file() and not os.access(original, os.W_OK):
            return f"The original file is read-only: {original}"
        folder = original.parent
        checked, problem = self._folders.get(folder, (-_RECHECK_SECONDS, None))
        if recheck or time.monotonic() - checked >= _RECHECK_SECONDS:
            problem = _write_error(folder)
            self._folders[folder] = (time.monotonic(), problem)
        return f"Cannot write to the original's folder: {folder} ({problem})" if problem else None


def _publish_manifest(path: Path) -> Path | None:
    """파일이 있는 폴더나 그 상위 폴더의 발행 명세입니다. 발행한 버전의 폴더는 바꾸지 않습니다."""
    for folder in path.absolute().parents:
        manifest = folder / MANIFEST_FILENAME
        with contextlib.suppress(OSError):
            if manifest.is_file():
                return manifest
    return None


def _write_error(folder: Path) -> str | None:
    """폴더에 파일을 만들 수 없는 이유입니다.

    임시 파일을 만들었다가 지웁니다. Windows 의 `os.access` 는 폴더의 접근 권한(ACL)을 확인하지 않습니다.
    """
    try:
        handle, probe = tempfile.mkstemp(prefix=".ujuboard-", suffix=".tmp", dir=folder)
    except OSError as error:
        return error.strerror or str(error)
    os.close(handle)
    with contextlib.suppress(OSError):
        os.unlink(probe)
    return None


def back_up(original: Path, backups: Path) -> Path:
    """원본을 `backups/<시각>/` 에 복사하고, 복사한 파일의 경로를 반환합니다."""
    taken = datetime.now().strftime("%Y%m%d-%H%M%S")
    folder = backups / taken
    number = 1
    while (folder / original.name).exists():
        number += 1
        folder = backups / f"{taken}-{number}"
    folder.mkdir(parents=True, exist_ok=True)
    backup = Path(shutil.copy2(original, folder))
    Origin(original, Stamp.of(original)).write(backup)
    return backup


def replace(original: Path, edited: Path) -> None:
    """원본을 고친 표로 바꿉니다. 바꾸지 못하면 원본을 그대로 두고 `BoardError` 를 발생시킵니다."""
    # 쓰다 만 원본이 남지 않게, 같은 폴더의 임시 파일에 복사한 뒤 이름을 바꿉니다.
    staging = original.with_name(f"{original.name}.tmp-{os.getpid()}")
    try:
        shutil.copyfile(edited, staging)
        # 여러 사람이 쓰는 폴더에서 원본의 권한과 그룹이 바뀌면 다른 사람이 원본을 읽거나 쓰지 못합니다.
        shutil.copymode(original, staging)
        _keep_group(original, staging)
        os.replace(staging, original)
    except OSError as error:
        raise BoardError(
            f"Could not replace the original: {original} ({error}). The original is unchanged. If another program "
            "has this file open, close it and apply again."
        ) from error
    finally:
        with contextlib.suppress(OSError):
            staging.unlink(missing_ok=True)


def _keep_group(original: Path, staging: Path) -> None:
    """새 파일의 그룹을 원본의 그룹으로 바꿉니다. Windows 에서는 폴더의 권한을 물려받으므로 하지 않습니다."""
    if os.name != "posix":
        return
    group = original.stat().st_gid
    if staging.stat().st_gid == group:
        return
    try:
        os.chown(staging, -1, group)
    except OSError as error:
        raise BoardError(
            f"The new original file could not be given the original's group (gid {group}), so nothing was applied: "
            f"{original} ({error}). The original is unchanged. Have a member of that group apply it, or set setgid on "
            "the original's folder."
        ) from error
