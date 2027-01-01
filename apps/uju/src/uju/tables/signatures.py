"""표 파일과 계약 파일의 내용 서명입니다.

서명은 파일 전체 바이트의 sha256 입니다. 파일의 수정 시각은 내용이 같은 파일을 복사해도 바뀌고, parquet 의 통계와 크기는
표 가운데의 값 하나를 고쳐도 그대로일 수 있어 서명으로 쓰지 않습니다.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from collections.abc import Buffer, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from typing import NamedTuple

from .files import FILE_THREADS, first_table_files

#: 서명 기록 파일의 이름과 형식 버전입니다. 버전이 다른 파일은 읽지 않습니다.
MEMO_FILENAME = "signatures.json"
MEMO_VERSION = 1

#: 기록하는 파일 수의 상한입니다. 넘으면 이번에 확인한 파일만 남깁니다.
MEMO_LIMIT = 20_000

#: 파일을 쓴 뒤 이 시간(나노초) 안에 계산한 서명은 다음에 다시 계산합니다. 수정 시각의 단위가 2초인 파일 체계에서는 그
#: 사이에 다시 쓴 파일의 크기와 수정 시각이 그대로일 수 있습니다.
_RACY_WINDOW_NS = 2_000_000_000


# =============================================================================
# 서명
# =============================================================================
def content_signature(data: Buffer) -> str:
    """바이트의 서명입니다."""
    return hashlib.sha256(data).hexdigest()


def _file_signature(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def file_signatures(paths: Iterable[Path], memo: Path | None = None) -> dict[Path, str]:
    """파일마다의 서명입니다. 서명 기록 `memo` 를 주면 바뀌지 않은 파일은 열지 않습니다."""
    paths = list(paths)
    if memo is not None:
        return SignatureMemo(memo).signatures(paths)
    with ThreadPoolExecutor(FILE_THREADS) as workers:
        return dict(zip(paths, workers.map(_file_signature, paths)))


def table_signatures(dirs: Iterable[Path | str], memo: Path | None = None) -> dict[Path, str]:
    """표 풀이 읽을 파일마다의 서명입니다."""
    return file_signatures(first_table_files(dirs).values(), memo)


# =============================================================================
# 다이제스트
# =============================================================================
def table_files_digest(dirs: Iterable[Path | str], signatures: Mapping[Path, str] | None = None) -> str:
    """표 폴더의 경로와 파일로 만든 다이제스트입니다. 표 풀의 캐시를 찾는 값입니다.

    `signatures` 는 표 풀이 읽을 파일마다의 서명입니다. 주지 않으면 계산합니다. 폴더의 순서를 바꿔 다른 폴더의 파일을
    읽게 되면 값이 바뀝니다.
    """
    folders = [Path(folder) for folder in dirs]
    if signatures is None:
        signatures = table_signatures(folders)
    resolved = {folder: str(folder.resolve()) for folder in folders}
    parts = sorted(resolved[folder] for folder in folders)
    for path in sorted(signatures):
        parts += [resolved[path.parent], path.name, signatures[path]]
    return _digest(parts)


def table_content_digest(signatures: Mapping[Path, str]) -> str:
    """파일 이름과 내용으로만 만든 다이제스트입니다. 같은 표를 다른 경로에서 읽은 샤드끼리 합칠 수 있습니다."""
    parts: list[str] = []
    for path in sorted(signatures, key=lambda path: path.name):
        parts += [path.name, signatures[path]]
    return _digest(parts)


def _digest(parts: Iterable[str]) -> str:
    digest = hashlib.sha256()
    for part in parts:
        digest.update(part.encode("utf-8"))
    return digest.hexdigest()


# =============================================================================
# 서명 기록
# =============================================================================
class Stamp(NamedTuple):
    """파일의 크기와 수정 시각입니다. 둘이 같으면 바뀌지 않은 파일로 봅니다."""

    size: int
    modified_ns: int

    @classmethod
    def of(cls, path: Path | os.DirEntry[str]) -> Stamp:
        stat = path.stat()
        return cls(stat.st_size, stat.st_mtime_ns)


class SignatureMemo:
    """파일마다 크기, 수정 시각, 서명을 적어 둔 기록입니다.

    크기와 수정 시각이 기록과 같은 파일은 바뀌지 않은 것으로 보고 열지 않습니다. git 의 인덱스와 같은 규칙입니다. 읽을
    수 없는 기록은 빈 기록이고, 쓸 수 없으면 다음에도 서명을 계산합니다.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        #: 폴더 경로를 이은 파일 이름 → [크기, 수정 시각, 서명]. 다시 계산해야 하는 파일은 수정 시각이 `None` 입니다.
        self._entries: dict[str, list] = _read_entries(path)
        self._folders: dict[Path, str] = {}

    def signatures(self, paths: list[Path]) -> dict[Path, str]:
        """파일마다의 서명입니다. 새로 계산한 서명은 기록합니다."""
        listings = {folder: folder_stamps(folder) for folder in {path.parent for path in paths}}
        stamps = {path: listings[path.parent].get(path.name) for path in paths}
        changed = [path for path in paths if stamps[path] is None or stamps[path] != self._stamp(path)]
        if changed:
            with ThreadPoolExecutor(FILE_THREADS) as workers:
                entries = workers.map(_new_entry, changed, [stamps[path] for path in changed])
                self._entries.update(zip(map(self._key, changed), entries))
            self._save(paths)
        return {path: self._entries[self._key(path)][2] for path in paths}

    def recorded(self, path: Path) -> str | None:
        """마지막으로 기록한 서명입니다. 없으면 `None` 입니다."""
        entry = self._entries.get(self._key(path))
        return None if entry is None else entry[2]

    def _stamp(self, path: Path) -> Stamp | None:
        entry = self._entries.get(self._key(path))
        return None if entry is None else Stamp(entry[0], entry[1])

    def _key(self, path: Path) -> str:
        # 경로를 해석할 때마다 파일 서버에 요청이 가므로 폴더마다 한 번만 해석합니다.
        if path.parent not in self._folders:
            self._folders[path.parent] = str(path.parent.resolve())
        return os.path.join(self._folders[path.parent], path.name)

    def _save(self, seen: list[Path]) -> None:
        if len(self._entries) > MEMO_LIMIT:
            self._entries = {key: self._entries[key] for key in map(self._key, seen)}
        document = json.dumps({"version": MEMO_VERSION, "files": self._entries}, ensure_ascii=False)
        staging = self.path.with_name(f"{self.path.name}.{os.getpid()}.{threading.get_ident()}")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            staging.write_text(document, encoding="utf-8")
            staging.replace(self.path)
        except OSError:
            with suppress(OSError):
                staging.unlink(missing_ok=True)


def _read_entries(path: Path) -> dict[str, list]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        return document["files"] if document["version"] == MEMO_VERSION else {}
    except (OSError, ValueError, LookupError, TypeError):
        return {}


def folder_stamps(folder: Path) -> dict[str, Stamp]:
    """폴더에 있는 파일마다의 크기와 수정 시각입니다. Windows 는 폴더 목록이 함께 주므로 파일마다 묻지 않습니다."""
    found: dict[str, Stamp] = {}
    with suppress(OSError), os.scandir(folder) as entries:
        for entry in entries:
            with suppress(OSError):
                found[entry.name] = Stamp.of(entry)
    return found


def _new_entry(path: Path, listed: Stamp | None) -> list:
    """서명을 계산해 기록할 항목을 만듭니다. 계산하는 동안이나 바로 앞에 바뀐 파일은 다음에 다시 계산합니다."""
    started = time.time_ns()
    signature = _file_signature(path)
    stamp = Stamp.of(path)
    settled = listed == stamp and started - stamp.modified_ns > _RACY_WINDOW_NS
    return [stamp.size, stamp.modified_ns if settled else None, signature]
