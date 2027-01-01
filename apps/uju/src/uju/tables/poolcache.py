"""이어 붙인 표 풀을 디스크에 저장하고, 프로세스들이 함께 씁니다.

격자 참조가 읽을 표는 계약마다 다르므로 풀에는 표 폴더의 표가 전부 들어갑니다. 표가 많으면 만드는 데 수 분이 걸리지만,
저장한 풀은 0.1초쯤이면 엽니다.

캐시 폴더(`uju.cacheroot`)의 `pools/` 아래에 풀마다 지문을 이름으로 쓰는 폴더를 둡니다. 배열은 필드마다의 파일
`<필드>.bin`, 문자열 사전은 `strings.json`, 자료형과 길이는 `pool.json` 에 적습니다. `pool.json` 을 마지막에 쓰므로 이
파일이 없는 폴더는 완성되지 않은 것입니다.

배열은 읽기 전용으로 매핑합니다. 워커들이 물리 메모리 한 벌을 함께 쓰고, Windows 의 커밋 한도에도 들어가지 않습니다.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import time
from collections.abc import Iterable, Mapping, Sequence
from contextlib import closing, suppress
from pathlib import Path
from typing import BinaryIO, NamedTuple

import numpy as np
from numpy.typing import NDArray

from uju import cacheroot
from uju.plural import listed

from .buildlock import BuildLock
from .decode import release_arrow_memory
from .flat import TABLE_FIELDS, FlatBuilder, FlatTables, build_flat_tables
from .pool import TablePool
from .signatures import (
    MEMO_FILENAME,
    SignatureMemo,
    file_signatures,
    table_content_digest,
    table_files_digest,
    table_signatures,
)
from .strings import StringPool

logger = logging.getLogger(__name__)

#: 저장하는 형식의 버전입니다. 배열의 뜻이나 저장하는 방법이 달라지면 올립니다. 지문에 들어가므로 이전 버전의 풀은 찾지
#: 않습니다.
CACHE_VERSION = 11

POOL_MANIFEST = "pool.json"
STRINGS_FILENAME = "strings.json"

#: 배열을 이어 쓰는 파일마다의 버퍼 크기입니다.
WRITE_BUFFER = 2**20

#: 다른 프로세스가 만드는 풀이 완성됐는지 확인하는 간격과, 기다린다고 로그를 남기는 간격(초)입니다.
WAIT_POLL = 0.5
WAIT_LOG = 60.0

#: 언제 썼는지와 관계없이 남기는 최근 풀의 수입니다.
CACHE_KEEP = 3

#: 이 시간(초) 안에 쓴 풀은 :data:`CACHE_KEEP_MAX` 개까지 남깁니다. 모델과 표의 조합 여럿을 하루에 번갈아 실행해도 매번
#: 다시 만들지 않습니다.
CACHE_KEEP_FRESH = 24 * 3600.0
CACHE_KEEP_MAX = 8

#: 남기는 풀의 크기 합의 상한입니다. 가장 최근에 쓴 풀은 이보다 커도 남깁니다.
CACHE_BYTES_MAX = 20 * 2**30

#: 완성되지 않은 폴더를 지우기 전에 기다리는 시간(초)입니다. 다른 프로세스가 쓰는 중일 수 있습니다.
UNFINISHED_KEEP = 24 * 3600.0


# =============================================================================
# 지문
# =============================================================================
class TableDigests(NamedTuple):
    """표 폴더의 다이제스트 둘입니다. 뜻은 `uju.tables.signatures` 의 같은 이름의 함수에 있습니다."""

    files: str
    content: str


def cache_root() -> Path:
    """표 풀의 폴더입니다."""
    return cacheroot.cache_root().pools


def _memo_path() -> Path:
    return cache_root() / MEMO_FILENAME


def current_table_digests(dirs: Iterable[Path | str]) -> TableDigests:
    """표 폴더의 지금 내용으로 계산한 다이제스트입니다. 서명 기록이 있어 바뀌지 않은 파일은 읽지 않습니다."""
    dirs = list(dirs)
    signatures = table_signatures(dirs, _memo_path())
    return TableDigests(table_files_digest(dirs, signatures), table_content_digest(signatures))


def current_file_signatures(paths: Iterable[Path]) -> dict[Path, str]:
    """파일마다의 서명입니다. 표 파일과 같은 서명 기록을 씁니다."""
    return file_signatures(paths, _memo_path())


def pool_fingerprint(files_digest: str, texts: Sequence[str]) -> str:
    """풀의 지문입니다. `texts` 는 풀을 만들기 전에 이미 사전에 있던 문자열입니다.

    문자열의 코드는 사전에 넣은 순서이므로, 앞서 넣은 문자열이 다르면 같은 표로 만든 풀도 다릅니다.
    """
    digest = hashlib.sha256(f"v{CACHE_VERSION}{files_digest}strings:{len(texts)}".encode())
    for text in texts:
        digest.update(text.encode("utf-8"))
    return digest.hexdigest()[:32]


# =============================================================================
# 열기
# =============================================================================
def open_flat_tables(pool: TablePool, files_digest: str | None = None) -> FlatTables:
    """표 폴더의 풀을 엽니다. 저장한 풀이 없으면 만들어 저장합니다.

    `files_digest` 는 표 폴더의 `TableDigests.files` 입니다. `uju run` 이 한 번 계산해 워커에 넘깁니다. 주지 않으면 이
    프로세스가 계산하는데, 공유 폴더에서는 몇 초가 걸립니다.

    여러 프로세스가 함께 시작하면 락을 잡은 하나만 만들고 나머지는 끝날 때까지 기다립니다. 각자 만들면 메모리가 프로세스
    수만큼 들기 때문에 기다리는 시간에 상한을 두지 않습니다.
    """
    if files_digest is None:
        logger.info(
            "table digest: computed by this process (hashed the content of table files that differ from the memo)"
        )
        files_digest = current_table_digests(pool.dirs).files
    else:
        logger.info("table digest: passed by the parent")
    entry = cache_root() / pool_fingerprint(files_digest, pool.strings.texts())
    tables = _restore(entry, pool.strings)
    while tables is None:
        lock = BuildLock(entry)
        if lock.acquire():
            with lock:
                # 락을 잡기 직전에 다른 프로세스가 끝냈을 수 있습니다.
                tables = _restore(entry, pool.strings) or build_and_save(entry, pool, files_digest)
        else:
            tables = _await_builder(entry, pool.strings, lock)
    return tables


def _restore(entry: Path, strings: StringPool) -> FlatTables | None:
    """저장한 풀을 열고 사전도 풀의 사전으로 바꿉니다. 쓸 수 있는 풀이 없으면 `None` 입니다."""
    loaded = load_flat_tables(entry)
    if loaded is None or not strings.restore(loaded[1]):
        return None
    logger.info("table pool cache hit: %s", entry)
    return loaded[0]


def _await_builder(entry: Path, strings: StringPool, lock: BuildLock) -> FlatTables | None:
    """다른 프로세스가 만드는 풀이 완성되기를 기다립니다. 완성하지 않고 락을 놓으면 `None` 입니다."""
    logger.info("another process is building the table pool; waiting: %s", entry)
    started = logged = time.monotonic()
    while True:
        time.sleep(WAIT_POLL)
        # 풀을 저장한 뒤에 락을 놓으므로 락을 먼저 확인합니다.
        building = lock.held()
        tables = _restore(entry, strings)
        now = time.monotonic()
        if tables is not None:
            logger.info("received after waiting (%.1f s)", now - started)
            return tables
        if not building:
            logger.warning(
                "the table pool lock was released but there is no pool. "
                "The building process may have been interrupted. "
                "Trying to take the lock again (waited %.0f s): %s",
                now - started,
                entry,
            )
            return None
        if now - logged >= WAIT_LOG:
            logger.info("still waiting for the table pool (%.0f s): %s", now - started, entry)
            logged = now


def load_flat_tables(entry: Path) -> tuple[FlatTables, list[str]] | None:
    """저장한 풀과 그 사전의 문자열입니다. 없거나 읽을 수 없으면 `None` 입니다."""
    try:
        manifest = json.loads((entry / POOL_MANIFEST).read_text(encoding="utf-8"))
        if manifest["version"] != CACHE_VERSION:
            return None
        arrays = {name: _map_array(_field_path(entry, name), dtype, size) for name, dtype, size in manifest["fields"]}
        tables = FlatTables(**arrays)
        texts = json.loads((entry / STRINGS_FILENAME).read_text(encoding="utf-8"))
    except (OSError, ValueError, LookupError, TypeError):
        return None
    with suppress(OSError):
        os.utime(entry)  # `prune_cache` 가 마지막으로 쓴 시각으로 읽습니다.
    return tables, texts


def _map_array(path: Path, dtype: str, size: int) -> NDArray:
    """배열 파일을 읽기 전용으로 매핑합니다. 크기가 적힌 것과 다르면 `ValueError` 입니다."""
    if path.stat().st_size != size * np.dtype(dtype).itemsize:
        raise ValueError(f"A table pool field file has the wrong size: {path}")
    if size:
        return np.memmap(path, dtype=dtype, mode="r", shape=(size,))
    # 빈 파일은 매핑할 수 없습니다.
    empty = np.empty(0, dtype=dtype)
    empty.flags.writeable = False
    return empty


def _field_path(entry: Path, name: str) -> Path:
    return entry / f"{name}.bin"


# =============================================================================
# 만들기
# =============================================================================
def build_and_save(entry: Path, pool: TablePool, files_digest: str) -> FlatTables:
    """풀을 만들어 `entry` 에 저장하고, 저장한 것을 엽니다. 저장할 수 없으면 메모리에서 만듭니다.

    `entry` 의 이름은 `files_digest` 로 만든 지문입니다. 그 뒤에 표 파일이 바뀌었으면 경고하고, 읽은 내용의 지문을
    이름으로 저장합니다. `entry` 에 저장하면 다음 실행이 바뀌기 전의 표를 찾다가 바뀐 표를 읽습니다.
    """
    started = time.perf_counter()
    texts = pool.strings.texts()
    staging = entry.with_name(f"{entry.name}.{os.getpid()}")
    try:
        staging.mkdir(parents=True, exist_ok=True)
        count = _write_tables(staging, pool)
    except OSError as error:
        shutil.rmtree(staging, ignore_errors=True)
        logger.warning("cannot store the table pool (%s); reading all tables into memory instead: %s", error, entry)
        return build_flat_tables(pool)
    finally:
        release_arrow_memory()

    read_digest = table_files_digest(pool.dirs, pool.signatures())
    if read_digest != files_digest:
        logger.warning(_changed_tables_warning(pool))
        entry = entry.with_name(pool_fingerprint(read_digest, texts))
    logger.info("built the table pool: %d tables, %.1f s -> %s", count, time.perf_counter() - started, entry)
    _publish(staging, entry)
    prune_cache(entry.parent)
    tables = _restore(entry, pool.strings)
    if tables is None:
        logger.warning("cannot reopen the stored table pool; reading all tables into memory instead: %s", entry)
        return build_flat_tables(pool)
    return tables


def _write_tables(folder: Path, pool: TablePool) -> int:
    """표를 하나씩 읽어 풀을 `folder` 에 쓰고 표의 수를 반환합니다."""
    with closing(_FileStore(folder)) as store:
        builder = FlatBuilder(store.write)
        for table in pool.stream_tables():
            builder.add(table)
        for field, array in builder.finish(pool.strings).items():
            store.write(field, array)
        manifest = {"version": CACHE_VERSION, "fields": store.fields()}
    texts = json.dumps(pool.strings.texts(), ensure_ascii=False)
    (folder / STRINGS_FILENAME).write_text(texts, encoding="utf-8")
    (folder / POOL_MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    return len(builder)


class _FileStore:
    """:class:`FlatBuilder` 가 넘긴 배열을 필드마다의 파일 끝에 씁니다."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._files: dict[str, tuple[BinaryIO, np.dtype]] = {}
        # 배열을 하나도 받지 않는 필드도 빈 파일이 있어야 합니다.
        for field, dtype in TABLE_FIELDS.items():
            self.write(field, np.empty(0, dtype=dtype))

    def write(self, field: str, array: NDArray) -> None:
        if field not in self._files:
            self._files[field] = _field_path(self._folder, field).open("wb", buffering=WRITE_BUFFER), array.dtype
        # `tofile` 은 버퍼를 거치지 않으므로 작은 표가 많으면 느립니다.
        self._files[field][0].write(np.ascontiguousarray(array).data)

    def fields(self) -> list[tuple[str, str, int]]:
        """필드마다의 이름, 자료형, 길이입니다."""
        return [(field, dtype.str, file.tell() // dtype.itemsize) for field, (file, dtype) in self._files.items()]

    def close(self) -> None:
        for file, _dtype in self._files.values():
            file.close()


def _publish(staging: Path, entry: Path) -> None:
    """다 쓴 폴더를 `entry` 로 옮깁니다. 다른 프로세스가 먼저 저장했으면 내용이 같으므로 버립니다."""
    if entry.exists() and load_flat_tables(entry) is None:
        shutil.rmtree(entry, ignore_errors=True)
    try:
        staging.replace(entry)
    except OSError:
        shutil.rmtree(staging, ignore_errors=True)


def _changed_tables_warning(pool: TablePool) -> str:
    """다이제스트를 계산한 뒤에 표 파일이 바뀌었다는 경고입니다."""
    changed = _files_unlike_memo(pool.signatures())
    if changed:
        which = f"Changed tables: {listed(changed, limit=10)}"
    else:
        which = "The changed tables could not be identified (the fingerprint memo has no earlier signature)"
    return (
        "[warning] Table files changed after the table digest was computed. This process computes with the tables it "
        f"read, but other processes of the same run may have read the earlier tables. {which} (table folders: "
        f"{', '.join(map(str, pool.dirs))})\n"
        "  → Run again after the table files are fully written."
    )


def _files_unlike_memo(signatures: Mapping[Path, str]) -> list[str]:
    """읽은 내용이 서명 기록과 다른 파일의 이름입니다."""
    memo = SignatureMemo(_memo_path())
    return [path.name for path in sorted(signatures) if memo.recorded(path) not in (None, signatures[path])]


# =============================================================================
# 정리
# =============================================================================
def prune_cache(root: Path) -> None:
    """오래 쓰지 않은 풀을 지웁니다. 남기는 기준은 이 모듈의 `CACHE_*` 입니다.

    Windows 에서는 다른 프로세스가 쓰는 풀을 지울 수 없습니다. 일부만 지운 폴더는 다음에 완성되지 않은 폴더로 지웁니다.
    """
    try:
        folders = [folder for folder in root.iterdir() if folder.is_dir()]
    except OSError:
        return
    pools: list[tuple[float, Path]] = []
    for folder in folders:
        # 쓰는 중인 폴더의 이름은 `<지문>.<프로세스 번호>` 입니다.
        finished = "." not in folder.name and (folder / POOL_MANIFEST).is_file()
        try:
            used = folder.stat().st_mtime
        except OSError:
            continue  # 다른 프로세스가 먼저 지웠습니다.
        if finished:
            pools.append((used, folder))
        elif time.time() - used > UNFINISHED_KEEP:
            shutil.rmtree(folder, ignore_errors=True)
    kept = 0
    for rank, (_used, folder) in enumerate(sorted(pools, reverse=True)):
        size = _folder_bytes(folder)
        fits = rank == 0 or kept + size <= CACHE_BYTES_MAX
        if fits and (rank < CACHE_KEEP or (rank < CACHE_KEEP_MAX and _used_recently(folder))):
            kept += size
        else:
            shutil.rmtree(folder, ignore_errors=True)


def _used_recently(folder: Path) -> bool:
    """:data:`CACHE_KEEP_FRESH` 안에 썼는지 확인합니다.

    정리하는 동안 다른 프로세스가 열 수 있어 시각을 다시 읽습니다.
    """
    try:
        return time.time() - folder.stat().st_mtime < CACHE_KEEP_FRESH
    except OSError:
        return False


def _folder_bytes(folder: Path) -> int:
    with suppress(OSError):
        return sum(file.stat().st_size for file in folder.iterdir())
    return 0
