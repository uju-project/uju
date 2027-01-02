"""이어 붙인 표 풀을 저장하고 여는 모듈(`uju.tables.poolcache`)과 그 락(`uju.tables.buildlock`)을 확인합니다."""

from __future__ import annotations

import os
import shutil
import threading
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from uju import cacheroot
from uju.core import Uju
from uju.tables import buildlock, poolcache, signatures
from uju.tables.buildlock import BuildLock
from uju.tables.flat import FlatTables, build_flat_tables
from uju.tables.pool import TablePool
from uju.tables.poolcache import (
    POOL_MANIFEST,
    current_table_digests,
    load_flat_tables,
    open_flat_tables,
    pool_fingerprint,
    prune_cache,
)


@pytest.fixture
def folder(tmp_path) -> Path:
    """표 둘이 있는 폴더입니다."""
    folder = tmp_path / "tables"
    folder.mkdir()
    _write_base(folder, 0.1)
    pd.DataFrame({"MONTH": [0, 1], "V": [1.0, 2.0]}).set_index("MONTH").to_parquet(folder / "Rider.parquet")
    return folder


def _write_base(folder: Path, rate: float) -> None:
    frame = pd.DataFrame({"PLAN": ["A", "B"], "RATE": [rate, 0.2], "NEXT_TABLE": ["Rider", "Rider"]})
    frame.set_index("PLAN").to_parquet(folder / "Base.parquet")


@pytest.fixture
def root(tmp_path, monkeypatch) -> Path:
    """표 풀의 캐시 폴더입니다."""
    monkeypatch.setenv(cacheroot.CACHE_DIR_ENV, str(tmp_path / "cache"))
    return poolcache.cache_root()


def _pools(root: Path) -> list[Path]:
    return sorted(path.parent for path in root.glob(f"*/{POOL_MANIFEST}"))


def _is_mapped(tables: FlatTables) -> bool:
    return all(isinstance(array, np.memmap) for array in tables if array.size)


def _assert_same(tables: FlatTables, expected: FlatTables) -> None:
    for name, array, other in zip(tables._fields, tables, expected):
        assert array.dtype == other.dtype, name
        np.testing.assert_array_equal(array, other, err_msg=name)
    assert not any(array.flags.writeable for array in tables)


# =============================================================================
# 저장하고 열기
# =============================================================================
def test_the_saved_pool_has_the_arrays_built_in_memory(folder, root) -> None:
    built, opened, in_memory = (TablePool([folder]) for _ in range(3))
    first, second = open_flat_tables(built), open_flat_tables(opened)
    expected = build_flat_tables(in_memory)
    for tables in (first, second):
        _assert_same(tables, expected)
        assert _is_mapped(tables)
    assert built.strings.texts() == opened.strings.texts() == in_memory.strings.texts()
    assert built.signatures() and not opened.signatures()  # 둘째는 표 파일을 읽지 않습니다.
    assert built.loaded() == {}


def test_the_pools_are_under_the_cache_folder(folder, root, tmp_path) -> None:
    open_flat_tables(TablePool([folder]))
    entry = root / pool_fingerprint(current_table_digests([folder]).files, [])
    assert root == tmp_path / "cache" / cacheroot.POOL_DIR
    assert _pools(root) == [entry]
    assert {path.suffix for path in entry.iterdir()} == {".bin", ".json"}


def test_a_pool_belongs_to_the_strings_already_in_the_dictionary(folder, root) -> None:
    """문자열의 코드는 사전에 넣은 순서입니다."""
    seeded = TablePool([folder])
    seeded.strings.intern("KRW")
    open_flat_tables(TablePool([folder]))
    tables = open_flat_tables(seeded)
    assert len(_pools(root)) == 2
    assert tables.code_table[seeded.strings.get("Base")] == 0


def test_a_changed_table_gets_a_new_pool(folder, root) -> None:
    open_flat_tables(TablePool([folder]))
    _write_base(folder, 0.5)
    tables = open_flat_tables(TablePool([folder]))
    assert tables.numeric[0] == 0.5
    assert len(_pools(root)) == 2


def test_a_digest_from_the_parent_skips_the_table_files(folder, root, monkeypatch) -> None:
    digests = current_table_digests([folder])
    open_flat_tables(TablePool([folder]))
    monkeypatch.setattr(poolcache, "table_signatures", None)

    class Model(Uju):
        pass

    model = Model(table_dirs=[folder], table_digest=digests.files)
    assert _is_mapped(model._get_flat_tables())

    # 폴더가 바뀌면 넘겨받은 다이제스트는 맞지 않습니다.
    model.table_dirs = [folder.parent]
    with pytest.raises(TypeError):
        model._get_flat_tables()


@pytest.mark.parametrize("damage", ["truncated array", "older version", "no array", "broken json"])
def test_a_damaged_pool_is_replaced(folder, root, damage) -> None:
    open_flat_tables(TablePool([folder]))
    (entry,) = _pools(root)
    manifest = entry / POOL_MANIFEST
    match damage:
        case "truncated array":
            (entry / "numeric.bin").write_bytes(b"\0" * 8)
        case "older version":
            manifest.write_text(manifest.read_text().replace(f'"version": {poolcache.CACHE_VERSION}', '"version": 0'))
        case "no array":
            (entry / "numeric.bin").unlink()
        case "broken json":
            manifest.write_text("{")
    assert load_flat_tables(entry) is None

    pool = TablePool([folder])
    assert _is_mapped(open_flat_tables(pool))
    assert pool.signatures()
    assert load_flat_tables(entry) is not None
    assert _pools(root) == [entry]


@pytest.mark.parametrize("broken", ["_FileStore", "_publish"])
def test_a_pool_that_cannot_be_saved_is_built_in_memory(folder, root, monkeypatch, broken) -> None:
    def full(*_args) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(poolcache, broken, full if broken == "_FileStore" else lambda staging, entry: None)
    pool = TablePool([folder])
    tables = open_flat_tables(pool)
    assert not _is_mapped(tables)
    assert _pools(root) == [] or broken == "_publish"
    _assert_same(tables, build_flat_tables(TablePool([folder])))


def test_a_table_changed_after_the_digest_is_saved_under_its_own_digest(folder, root, caplog) -> None:
    """바뀌기 전 표의 지문으로 저장하면 다음 실행이 다른 표의 값을 읽습니다."""
    os.utime(folder / "Base.parquet", (1e9, 1e9))
    before = current_table_digests([folder]).files
    _write_base(folder, 0.5)
    tables = open_flat_tables(TablePool([folder]), before)
    assert tables.numeric[0] == 0.5
    assert [path.name for path in _pools(root)] == [pool_fingerprint(current_table_digests([folder]).files, [])]
    (warning,) = [record.getMessage() for record in caplog.records if record.levelname == "WARNING"]
    assert "Changed tables: Base.parquet (table folders:" in warning


# =============================================================================
# 여러 프로세스가 함께 시작할 때
# =============================================================================
@pytest.fixture
def short_waits(monkeypatch) -> None:
    monkeypatch.setattr(buildlock, "HEARTBEAT", 0.05)
    # 바쁜 기계에서는 갱신이 0.4초 넘게 밀린 적이 있습니다. 넉넉히 길어야 살아 있는 락을 중단된 것으로 보지 않습니다.
    monkeypatch.setattr(buildlock, "STALE", 2.0)
    monkeypatch.setattr(poolcache, "WAIT_POLL", 0.05)


def test_one_process_holds_the_lock(tmp_path) -> None:
    entry = tmp_path / "root" / "entry"
    first, second = BuildLock(entry), BuildLock(entry)
    assert first.acquire() and not second.acquire()
    with first:
        assert second.held()
    assert not second.held() and second.acquire()


def test_a_lock_is_fresh_while_it_is_held(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(buildlock, "HEARTBEAT", 0.05)
    lock, other = BuildLock(tmp_path / "entry"), BuildLock(tmp_path / "entry")
    assert lock.acquire()
    old = time.time() - buildlock.STALE - 60
    os.utime(lock.path, (old, old))
    assert not other.held()
    with lock:
        give_up = time.monotonic() + 60
        while not other.held() and time.monotonic() < give_up:
            time.sleep(0.01)
        assert other.held() and not other.acquire()


def test_the_lock_of_a_dead_process_is_taken_over(tmp_path) -> None:
    dead, other = BuildLock(tmp_path / "entry"), BuildLock(tmp_path / "entry")
    assert dead.acquire()
    old = time.time() - buildlock.STALE - 60
    os.utime(dead.path, (old, old))
    assert not other.held() and other.acquire()


def test_a_folder_that_cannot_hold_a_lock_does_not_stop_the_build(tmp_path) -> None:
    file = tmp_path / "file"
    file.write_text("", encoding="utf-8")
    assert BuildLock(file / "entry").acquire()


def test_a_second_process_waits_for_the_first(folder, root, tmp_path, short_waits) -> None:
    """만드는 데 락의 유효 시간보다 오래 걸려도 기다립니다. 각자 만들면 메모리가 프로세스 수만큼 듭니다."""
    digest = current_table_digests([folder]).files
    open_flat_tables(TablePool([folder]), digest)
    (entry,) = _pools(root)
    staging = root / f"{entry.name}.1"
    entry.rename(staging)
    lock = BuildLock(entry)
    assert lock.acquire()

    def build() -> None:
        with lock:
            time.sleep(1.5 * buildlock.STALE)
            staging.rename(entry)

    builder = threading.Thread(target=build)
    builder.start()
    pool = TablePool([folder])
    tables = open_flat_tables(pool, digest)
    builder.join()
    assert _is_mapped(tables)
    assert pool.signatures() == {}


def test_a_waiting_process_builds_when_the_first_dies(folder, root, short_waits, caplog) -> None:
    digest = current_table_digests([folder]).files
    entry = root / pool_fingerprint(digest, [])
    dead = BuildLock(entry)
    assert dead.acquire()
    pool = TablePool([folder])
    assert _is_mapped(open_flat_tables(pool, digest))
    assert pool.signatures()
    assert "The building process may have been interrupted" in caplog.text
    assert not dead.path.exists()


# =============================================================================
# 정리
# =============================================================================
def _make_pool(root: Path, name: str, age: float = 0.0, size: int = 10, finished: bool = True) -> Path:
    """`age` 초 전에 쓴 풀을 만듭니다."""
    entry = root / name
    entry.mkdir(parents=True)
    (entry / "numeric.bin").write_bytes(b"\0" * size)
    if finished:
        (entry / POOL_MANIFEST).touch()
    used = time.time() - age
    os.utime(entry, (used, used))
    return entry


def _names(root: Path) -> list[str]:
    return sorted(path.name for path in root.iterdir())


HOUR = 3600.0
DAY = 24 * HOUR


def test_the_pools_used_today_are_kept_up_to_a_limit(tmp_path) -> None:
    for at in range(poolcache.CACHE_KEEP_MAX + 2):
        _make_pool(tmp_path, f"pool{at:02d}", age=at * HOUR)
    prune_cache(tmp_path)
    assert _names(tmp_path) == [f"pool{at:02d}" for at in range(poolcache.CACHE_KEEP_MAX)]


def test_the_latest_pools_are_kept_however_old(tmp_path) -> None:
    for at in range(poolcache.CACHE_KEEP + 3):
        _make_pool(tmp_path, f"pool{at}", age=(2 + at) * DAY)
    prune_cache(tmp_path)
    assert _names(tmp_path) == [f"pool{at}" for at in range(poolcache.CACHE_KEEP)]


def test_the_total_size_is_limited(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(poolcache, "CACHE_BYTES_MAX", 1000)
    for at, size in enumerate([300, 300, 500, 300]):
        _make_pool(tmp_path, f"pool{at}", age=at, size=size)
    prune_cache(tmp_path)
    assert _names(tmp_path) == ["pool0", "pool1", "pool3"]


def test_the_latest_pool_is_kept_however_large(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(poolcache, "CACHE_BYTES_MAX", 1000)
    _make_pool(tmp_path, "latest", age=1, size=1500)
    _make_pool(tmp_path, "earlier", age=2)
    prune_cache(tmp_path)
    assert _names(tmp_path) == ["latest"]


def test_opening_a_pool_makes_it_the_latest(folder, root) -> None:
    open_flat_tables(TablePool([folder]))
    (entry,) = _pools(root)
    os.utime(entry, (1e9, 1e9))
    open_flat_tables(TablePool([folder]))
    assert time.time() - entry.stat().st_mtime < HOUR


@pytest.mark.parametrize(("name", "finished"), [("pool.4242", True), ("pool.4242", False), ("pool", False)])
def test_an_unfinished_folder_is_kept_for_a_day(tmp_path, name, finished) -> None:
    """다른 프로세스가 쓰는 중이거나, Windows 에서 일부만 지운 폴더입니다."""
    entry = _make_pool(tmp_path, name, age=HOUR, finished=finished)
    prune_cache(tmp_path)
    assert entry.exists()
    os.utime(entry, (time.time() - 2 * DAY,) * 2)
    prune_cache(tmp_path)
    assert not entry.exists()


def test_a_pool_that_another_process_removed_is_skipped(tmp_path, monkeypatch) -> None:
    for at in range(3):
        _make_pool(tmp_path, f"pool{at}")
    gone = tmp_path / "pool1"
    is_file = Path.is_file

    def removed_after_the_check(path: Path) -> bool:
        found = is_file(path)
        if path.parent == gone:
            shutil.rmtree(gone)
        return found

    monkeypatch.setattr(Path, "is_file", removed_after_the_check)
    prune_cache(tmp_path)
    assert _names(tmp_path) == ["pool0", "pool2"]


def test_the_memo_is_next_to_the_pools(folder, root) -> None:
    current_table_digests([folder])
    assert (root / signatures.MEMO_FILENAME).is_file()
