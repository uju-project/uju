"""표 파일의 내용 서명과 다이제스트(`uju.tables.signatures`)를 확인합니다.

다이제스트가 같으면 저장한 표 풀을 다시 쓰므로, 내용이 바뀐 표를 놓치면 앞 표의 값으로 계산합니다.
"""

from __future__ import annotations

import json
import os
import shutil
import time

import numpy as np
import pandas as pd
import pytest

from uju.tables import signatures
from uju.tables.signatures import (
    MEMO_FILENAME,
    SignatureMemo,
    file_signatures,
    table_content_digest,
    table_files_digest,
    table_signatures,
)


def _write(path, value: float = 1.0) -> None:
    path.parent.mkdir(exist_ok=True)
    pd.DataFrame({"MONTH": [0, 5, 6], "V": [0.0, value, 99.0]}).set_index("MONTH").to_parquet(path)


def _set_age(path, seconds: float = 3600.0) -> int:
    """파일을 `seconds` 초 전에 쓴 것으로 바꿉니다. 방금 쓴 파일은 기록이 있어도 다시 읽습니다."""
    stamp = time.time_ns() - int(seconds * 1e9)
    os.utime(path, ns=(stamp, stamp))
    return stamp


@pytest.fixture
def tables(tmp_path):
    folder = tmp_path / "tables"
    for name in ("Base", "Rider"):
        _write(folder / f"{name}.parquet")
        _set_age(folder / f"{name}.parquet")
    return folder


@pytest.fixture
def memo(tmp_path):
    return tmp_path / "cache" / MEMO_FILENAME


def _digest(folder, memo) -> str:
    return table_files_digest([folder], table_signatures([folder], memo))


# =============================================================================
# 내용
# =============================================================================
def test_a_new_table_changes_the_digest(tables, memo) -> None:
    before = _digest(tables, memo)
    assert _digest(tables, memo) == before == table_files_digest([tables])
    _write(tables / "New.parquet")
    assert _digest(tables, memo) == table_files_digest([tables]) != before


def test_a_copy_of_the_same_content_keeps_the_digest(tables, memo) -> None:
    before = _digest(tables, memo)
    path = tables / "Base.parquet"
    path.write_bytes(path.read_bytes())
    _set_age(path, -3600)
    assert _digest(tables, memo) == before


@pytest.mark.parametrize("rows", [3, 40_000])
def test_one_changed_value_changes_the_digest(tables, memo, rows) -> None:
    """가운데 값 하나를 바꾸면 parquet 의 크기와 통계는 그대로입니다."""
    path = tables / "Large.parquet"
    frame = pd.DataFrame({"V": np.sqrt(np.arange(rows) + 2.0)})
    frame.to_parquet(path, row_group_size=10_000)
    _set_age(path)
    size, before = path.stat().st_size, _digest(tables, memo)

    frame.iloc[rows // 2, 0] += 1e-6
    frame.to_parquet(path, row_group_size=10_000)
    assert path.stat().st_size == size
    assert _digest(tables, memo) != before


def test_a_file_that_is_not_parquet_is_signed_too(tables, memo) -> None:
    path = tables / "Base.parquet"
    digests = []
    for content in (b"not parquet", b"not PARQUET", b"not parquet"):
        path.write_bytes(content)
        digests.append(_digest(tables, memo))
    assert digests[0] == digests[2] != digests[1]


# =============================================================================
# 폴더
# =============================================================================
def test_the_digest_follows_the_folder_a_table_is_read_from(tmp_path) -> None:
    weekly, quarterly = tmp_path / "weekly", tmp_path / "quarterly"
    _write(weekly / "Curves.parquet", 1.0)
    _write(quarterly / "Curves.parquet", 2.0)
    _write(quarterly / "Only.parquet", 3.0)
    before = table_files_digest([weekly, quarterly])
    assert table_files_digest([quarterly, weekly]) != before

    # 뒤 폴더의 같은 이름 표는 읽지 않습니다.
    _write(quarterly / "Curves.parquet", 9.0)
    assert table_files_digest([weekly, quarterly]) == before
    _write(quarterly / "Only.parquet", 9.0)
    assert table_files_digest([weekly, quarterly]) != before


def test_the_content_digest_does_not_depend_on_the_path(tables, tmp_path) -> None:
    copied = tmp_path / "copied"
    shutil.copytree(tables, copied)
    assert table_files_digest([tables]) != table_files_digest([copied])
    content = table_content_digest(table_signatures([tables]))
    assert content == table_content_digest(table_signatures([copied]))

    (copied / "Base.parquet").rename(copied / "Renamed.parquet")
    assert table_content_digest(table_signatures([copied])) != content


# =============================================================================
# 서명 기록
# =============================================================================
def _record_hashing(monkeypatch) -> list[str]:
    """내용을 읽은 파일의 이름을 기록합니다."""
    hashed: list[str] = []
    original = signatures._file_signature
    monkeypatch.setattr(signatures, "_file_signature", lambda path: hashed.append(path.name) or original(path))
    return hashed


def test_files_like_the_memo_are_not_read(tables, memo, monkeypatch) -> None:
    before = _digest(tables, memo)
    hashed = _record_hashing(monkeypatch)
    assert _digest(tables, memo) == before
    assert hashed == []


def test_only_the_size_and_the_time_are_compared_with_the_memo(tables, memo) -> None:
    """git 의 인덱스와 같습니다. 크기와 수정 시각까지 같게 바꾼 파일은 알아보지 못합니다."""
    path = tables / "Rider.parquet"
    stamp, size, before = path.stat().st_mtime_ns, path.stat().st_size, _digest(tables, memo)
    _write(path, 9.0)
    os.utime(path, ns=(stamp, stamp))
    assert path.stat().st_size == size
    assert _digest(tables, memo) == before != table_files_digest([tables])


def test_a_file_written_just_now_is_read_again(tables, memo, monkeypatch) -> None:
    """시각의 단위가 큰 파일 체계에서는 바로 다시 쓴 파일의 수정 시각이 같을 수 있습니다."""
    _write(tables / "Rider.parquet")
    before = _digest(tables, memo)
    hashed = _record_hashing(monkeypatch)
    assert _digest(tables, memo) == before
    assert hashed == ["Rider.parquet"]


@pytest.mark.parametrize("content", ["{not json", "[]", '{"version": 0, "files": {}}', '{"version": 1}'])
def test_a_memo_that_cannot_be_read_is_replaced(tables, memo, content) -> None:
    memo.parent.mkdir()
    memo.write_text(content, encoding="utf-8")
    assert _digest(tables, memo) == table_files_digest([tables])
    assert len(json.loads(memo.read_text(encoding="utf-8"))["files"]) == 2


def test_a_memo_that_cannot_be_written_is_skipped(tables, tmp_path) -> None:
    file = tmp_path / "file"
    file.write_text("", encoding="utf-8")
    assert _digest(tables, file / "pools" / MEMO_FILENAME) == table_files_digest([tables])


def test_the_memo_keeps_the_files_of_the_last_call_when_it_is_full(tables, memo, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(signatures, "MEMO_LIMIT", 2)
    _digest(tables, memo)
    other = tmp_path / "other" / "Other.parquet"
    _write(other)
    file_signatures([other], memo)
    recorded = SignatureMemo(memo)
    assert recorded.recorded(tables / "Base.parquet") is None
    assert recorded.recorded(other) == file_signatures([other])[other]
