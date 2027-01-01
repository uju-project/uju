"""조정자의 상태를 담는 SQLite 저장소입니다.

DB 파일은 조정자 컴퓨터의 로컬 디스크에 둡니다. SMB 공유에 둔 SQLite 는 잠금을 보장하지 않습니다. 연결 하나를 잠금
하나로 보호해 HTTP 처리 스레드들이 함께 씁니다. 읽기와 쓰기는 모두 :meth:`Store.tx` 안에서 하므로 요청 하나가 트랜잭션
하나입니다.

`audit` 테이블에는 추가만 합니다. 고치거나 지우는 문장은 트리거가 거절합니다. `meta` 테이블은 키와 값이고, 스키마 버전과
HPC Pack 에서 빌린 노드의 기록(`ujucluster.coordinator.leases`)을 담습니다.
"""

from __future__ import annotations

import contextlib
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path

from ..errors import ClusterError

#: 스키마 버전입니다. 테이블이나 컬럼의 뜻이 바뀌면 올립니다. 버전이 다른 DB 는 열지 않고 중단합니다.
SCHEMA_VERSION = 4

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    owner TEXT NOT NULL,
    work_dir TEXT NOT NULL,
    out_dir TEXT NOT NULL,
    pieces INTEGER NOT NULL,
    node_count INTEGER NOT NULL,
    nodes TEXT NOT NULL DEFAULT '',
    jobs_arg INTEGER,
    merge INTEGER NOT NULL,
    force INTEGER NOT NULL DEFAULT 0,
    notify INTEGER NOT NULL DEFAULT 0,
    priority INTEGER NOT NULL,
    uju_version TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL,
    axis TEXT NOT NULL DEFAULT '',
    build_dir TEXT NOT NULL DEFAULT '',
    message TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL,
    started_at REAL,
    ended_at REAL
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    kind TEXT NOT NULL,
    idx INTEGER NOT NULL,
    slice_start INTEGER,
    slice_stop INTEGER,
    target TEXT NOT NULL DEFAULT '',
    node TEXT NOT NULL DEFAULT '',
    state TEXT NOT NULL,
    attempt INTEGER NOT NULL DEFAULT 0,
    auto_retries INTEGER NOT NULL DEFAULT 0,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    exit_code INTEGER,
    message TEXT NOT NULL DEFAULT '',
    result TEXT NOT NULL DEFAULT '',
    log_tail TEXT NOT NULL DEFAULT '',
    progress TEXT NOT NULL DEFAULT '',
    dispatched_at REAL,
    started_at REAL,
    ended_at REAL
);
CREATE INDEX IF NOT EXISTS tasks_job ON tasks(job_id);
CREATE INDEX IF NOT EXISTS tasks_state ON tasks(state);
CREATE TABLE IF NOT EXISTS nodes (
    name TEXT PRIMARY KEY,
    admin_state TEXT NOT NULL,
    approved INTEGER NOT NULL DEFAULT 0,
    public_key TEXT NOT NULL DEFAULT '',
    key_storage TEXT NOT NULL DEFAULT '',
    oaep_hash TEXT NOT NULL DEFAULT 'sha256',
    cores INTEGER,
    memory_total INTEGER,
    memory_available INTEGER,
    uju_version TEXT NOT NULL DEFAULT '',
    agent_version TEXT NOT NULL DEFAULT '',
    enrolled_at REAL NOT NULL,
    last_seen REAL
);
CREATE TABLE IF NOT EXISTS credentials (
    owner TEXT NOT NULL,
    node TEXT NOT NULL,
    ciphertext BLOB NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (owner, node)
);
CREATE TABLE IF NOT EXISTS credential_status (
    owner TEXT PRIMARY KEY,
    valid INTEGER NOT NULL,
    registered_at REAL NOT NULL,
    last_used REAL NOT NULL,
    reason TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS rewraps (
    target_node TEXT NOT NULL,
    owner TEXT NOT NULL,
    source_node TEXT NOT NULL DEFAULT '',
    sent_at REAL,
    PRIMARY KEY (target_node, owner)
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id),
    created_at REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    next_try_at REAL NOT NULL,
    sent_at REAL,
    error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    event TEXT NOT NULL,
    actor TEXT NOT NULL DEFAULT '',
    node TEXT NOT NULL DEFAULT '',
    owner TEXT NOT NULL DEFAULT '',
    job_id INTEGER,
    task_id INTEGER,
    detail TEXT NOT NULL DEFAULT '',
    alert INTEGER NOT NULL DEFAULT 0
);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
"""


def one_of(column: str, values: Iterable[str]) -> str:
    """`column` 의 값이 `values` 가운데 하나라는 SQL 조건입니다. 코드가 정한 상태 이름에만 씁니다."""
    quoted = ", ".join(f"'{value}'" for value in sorted(values))
    return f"{column} IN ({quoted})"


class Transaction:
    """트랜잭션 하나입니다. 한 트랜잭션이 적는 시각은 모두 `now` 입니다."""

    def __init__(self, connection: sqlite3.Connection, now: float) -> None:
        self._connection = connection
        #: 트랜잭션을 시작한 시각(유닉스 초)입니다.
        self.now = now

    def execute(self, sql: str, params: tuple | dict = ()) -> sqlite3.Cursor:
        """SQL 문장 하나를 실행합니다."""
        return self._connection.execute(sql, params)

    def all(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        """질의의 모든 행을 반환합니다."""
        return self.execute(sql, params).fetchall()

    def one(self, sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
        """질의의 첫 행을 반환합니다. 없으면 `None` 입니다."""
        return self.execute(sql, params).fetchone()

    def insert(self, table: str, **values: object) -> int:
        """행 하나를 추가하고 그 번호를 반환합니다. 적지 않은 컬럼은 스키마의 기본값입니다."""
        marks = ", ".join("?" * len(values))
        cursor = self.execute(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({marks})", tuple(values.values()))
        return cursor.lastrowid

    def update(self, table: str, row_id: int, **values: object) -> None:
        """`id` 가 `row_id` 인 행의 컬럼들을 바꿉니다."""
        columns = ", ".join(f"{column} = ?" for column in values)
        self.execute(f"UPDATE {table} SET {columns} WHERE id = ?", (*values.values(), row_id))

    def audit(self, event: str, **fields: object) -> None:
        """감사 기록 하나를 남깁니다. `fields` 는 `audit` 테이블의 컬럼(`actor`, `node`, `owner`, `job_id` 등)입니다."""
        self.insert("audit", ts=self.now, event=event, **fields)


class Store:
    """SQLite 연결 하나와 잠금 하나입니다. `path` 가 `":memory:"` 이면 테스트용 메모리 DB 입니다."""

    def __init__(self, path: str | Path, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        # 트랜잭션 안에서 또 시작하면 멈추지 않고 SQLite 가 오류를 내도록 재진입 잠금을 씁니다.
        self._lock = threading.RLock()
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("PRAGMA journal_mode = WAL")
        self._connection.executescript(_SCHEMA)
        self._check_version(path)

    def _check_version(self, path: str | Path) -> None:
        """새 DB 이면 스키마 버전을 적고, 버전이 다른 DB 이면 `ClusterError` 로 중단합니다."""
        with self.tx() as tx:
            tx.execute(
                "INSERT INTO meta (key, value) VALUES ('schema_version', ?) ON CONFLICT DO NOTHING",
                (str(SCHEMA_VERSION),),
            )
            found = tx.one("SELECT value FROM meta WHERE key = 'schema_version'")["value"]
        if found != str(SCHEMA_VERSION):
            self.close()
            raise ClusterError(
                f"The schema version of the coordinator DB is {found}. This ujucluster reads {SCHEMA_VERSION}: "
                f"{path}\n  → When no job is running, back up the DB, delete it and start again."
            )

    def close(self) -> None:
        """DB 연결을 닫습니다."""
        self._connection.close()

    @contextlib.contextmanager
    def tx(self) -> Iterator[Transaction]:
        """트랜잭션 하나를 시작합니다. 블록이 예외로 끝나면 되돌립니다."""
        with self._lock:
            self._connection.execute("BEGIN IMMEDIATE")
            try:
                yield Transaction(self._connection, self._clock())
            except BaseException:
                self._connection.execute("ROLLBACK")
                raise
            self._connection.execute("COMMIT")
