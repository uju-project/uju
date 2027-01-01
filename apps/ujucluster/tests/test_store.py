"""조정자의 SQLite 저장소를 확인합니다."""

from __future__ import annotations

import sqlite3

import pytest

from ujucluster.coordinator.store import Store
from ujucluster.errors import ClusterError


def test_audit_records_cannot_be_changed() -> None:
    store = Store(":memory:")
    with store.tx() as tx:
        tx.audit("job_submit", actor="corp\\alice")
    for statement in ("UPDATE audit SET actor = ''", "DELETE FROM audit"):
        with pytest.raises(sqlite3.DatabaseError, match="append-only"), store.tx() as tx:
            tx.execute(statement)


def test_a_failed_transaction_leaves_nothing() -> None:
    store = Store(":memory:")
    with pytest.raises(ZeroDivisionError), store.tx() as tx:
        tx.audit("job_submit")
        _ = 1 / 0
    with store.tx() as tx:
        assert tx.all("SELECT * FROM audit") == []


def test_a_database_with_another_schema_is_refused(tmp_path) -> None:
    path = tmp_path / "coordinator.db"
    store = Store(path)
    with store.tx() as tx:
        tx.execute("UPDATE meta SET value = '3' WHERE key = 'schema_version'")
    store.close()
    with pytest.raises(ClusterError, match="schema version of the coordinator DB is 3"):
        Store(path)
