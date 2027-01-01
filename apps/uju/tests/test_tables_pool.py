"""표 폴더의 표를 이름으로 찾아 읽는 표 풀(`uju.tables.pool.TablePool`)과 문자열 사전을 확인합니다."""

from __future__ import annotations

import pandas as pd
import pytest

from uju.ir.vocabulary import CATCHABLE_ERRORS
from uju.tables import pool as pool_module
from uju.tables.codes import MISSING
from uju.tables.files import SameTableNameError
from uju.tables.pool import TablePool
from uju.tables.signatures import file_signatures
from uju.tables.strings import NameIndex, StringPool


def _write(path, value: float = 1.0) -> None:
    path.parent.mkdir(exist_ok=True)
    pd.DataFrame({"PLAN": ["A"], "V": [value], "NOTE": [path.stem]}).set_index("PLAN").to_parquet(path)


@pytest.fixture
def dirs(tmp_path):
    """두 폴더에 이름이 같은 표와 대소문자만 다른 표가 있습니다. 값은 폴더와 이름마다 다릅니다."""
    first, second = tmp_path / "first", tmp_path / "second"
    for value, path in enumerate(
        [first / "Dup", first / "Case", first / "A", first / "A-1", second / "Dup", second / "CASE", second / "Only"]
    ):
        _write(path.with_suffix(".parquet"), float(value))
    return [first, second]


# =============================================================================
# 이름으로 찾기
# =============================================================================
def test_a_name_finds_the_file_of_the_first_folder(dirs) -> None:
    pool = TablePool(dirs)
    assert pool.path_of("Dup") == dirs[0] / "Dup.parquet"
    assert pool.table("Dup").numeric[0, 0] == 0.0
    assert pool.path_of("Only") == dirs[1] / "Only.parquet"


def test_a_name_ignores_case(dirs) -> None:
    pool = TablePool(dirs)
    assert pool.get("only") is pool.get("ONLY") is pool.get("Only")


def test_the_first_folder_hides_a_name_that_differs_only_in_case(dirs) -> None:
    """모델이 뒤 폴더의 파일과 글자까지 같게 적어도 앞 폴더의 표입니다."""
    pool = TablePool(dirs)
    assert pool.path_of("CASE") == pool.path_of("Case") == pool.path_of("case") == dirs[0] / "Case.parquet"
    assert pool.table("CASE").numeric[0, 0] == 1.0


def test_a_name_spelled_exactly_is_found_first() -> None:
    """표의 컬럼처럼 대소문자만 다른 이름이 함께 있을 수 있는 곳에서는 글자까지 같은 이름을 먼저 찾습니다."""
    names = NameIndex([("Pair", 1), ("PAIR", 2)])
    assert (names.get("Pair"), names.get("PAIR"), names.get("pair")) == (1, 2, 1)


def test_two_files_of_one_folder_that_differ_only_in_case_stop_the_lookup(tmp_path) -> None:
    """표 이름은 대소문자를 가리지 않아 어느 파일이 그 표인지 정할 수 없습니다. 앞 폴더가 가리는 이름이어도 멈춥니다."""
    first, second = tmp_path / "first", tmp_path / "second"
    for path in (first / "Pair", second / "Pair", second / "PAIR"):
        _write(path.with_suffix(".parquet"))
    if len(list(second.iterdir())) == 1:
        pytest.skip("this file system ignores case, so one folder cannot hold the two files")
    with pytest.raises(SameTableNameError, match="PAIR.parquet and Pair.parquet in .*second. Keep one of them"):
        TablePool([first, second]).path_of("pair")
    assert TablePool([first]).path_of("pair") == first / "Pair.parquet"


def test_a_model_cannot_catch_the_error_of_the_table_folder() -> None:
    """조회 실패를 잡는 모델의 `except` 가 표 폴더의 오류를 기본값으로 덮으면 잘못된 결과가 나옵니다."""
    assert not issubclass(SameTableNameError, tuple(CATCHABLE_ERRORS))


def test_a_table_that_is_not_there(dirs) -> None:
    pool = TablePool(dirs)
    assert pool.path_of("Nowhere") is None
    assert pool.get("Nowhere") is None
    with pytest.raises(FileNotFoundError, match=r"Table 'Nowhere' not found \(search path: .*first.*second"):
        pool.table("Nowhere")


def test_the_tables_share_one_dictionary(dirs) -> None:
    pool = TablePool(dirs)
    first, second = pool.table("Dup"), pool.table("Only")
    assert first.strings is second.strings is pool.strings
    assert first.keys[0, 0] == second.keys[0, 0] == pool.strings.get("A")


def test_the_pool_lists_the_tables_the_model_read(dirs) -> None:
    """이어 붙인 풀을 만들려고 읽은 표와 없는 표는 들어가지 않습니다."""
    pool = TablePool(dirs)
    list(pool.stream_tables())
    for name in ("only", "Only", "Dup", "Nowhere"):
        pool.mark_read(name)
    assert pool.tables_read() == {"Dup": dirs[0] / "Dup.parquet", "Only": dirs[1] / "Only.parquet"}


# =============================================================================
# 표 전부를 차례로 읽기
# =============================================================================
@pytest.mark.parametrize("limits", [{}, {"SMALL_FILE_BYTES": 0}, {"READ_AHEAD_FILES": 1}, {"READ_AHEAD_BYTES": 1}])
def test_the_tables_come_in_the_order_of_their_names(dirs, monkeypatch, limits) -> None:
    """미리 읽는 방법과 관계없이 표와 문자열 사전의 순서가 같습니다."""
    for name, value in limits.items():
        monkeypatch.setattr(pool_module, name, value)
    pool = TablePool(dirs)
    names = ["A", "A-1", "Case", "Dup", "Only"]
    assert [table.name for table in pool.stream_tables()] == names
    assert pool.loaded() == {}

    by_name = TablePool(dirs)
    for name in names:
        by_name.table(name)
    assert pool.strings.texts() == by_name.strings.texts()


def test_streaming_does_not_read_a_file_twice(dirs, monkeypatch) -> None:
    """이미 읽은 표는 다시 읽지 않고, 뒤 폴더의 같은 이름 파일은 열지 않습니다."""
    pool = TablePool(dirs)
    only = pool.table("Only")
    opened: list = []
    original = pool_module.read_file
    monkeypatch.setattr(pool_module, "read_file", lambda path: opened.append(path) or original(path))
    tables = {table.name: table for table in pool.stream_tables()}
    assert tables["Only"] is only
    assert list(pool.loaded()) == ["Only"]
    assert sorted(opened) == sorted(dirs[0].glob("*.parquet"))


def test_an_unreadable_file_stops_the_stream(dirs) -> None:
    (dirs[0] / "Broken.parquet").write_bytes(b"not parquet")
    with pytest.raises(ValueError, match="Parquet"):
        list(TablePool(dirs).stream_tables())


def test_the_signatures_are_of_the_bytes_that_were_read(tmp_path) -> None:
    """읽은 뒤에 파일이 바뀌어도 읽은 내용의 서명이 남습니다."""
    early, late = tmp_path / "Early.parquet", tmp_path / "Late.parquet"
    _write(early)
    _write(late)
    pool = TablePool([tmp_path])
    pool.table("Early")
    list(pool.stream_tables())
    read = pool.signatures()
    assert read == file_signatures([early, late])

    _write(late, 9.0)
    assert pool.signatures() == read != file_signatures([early, late])


# =============================================================================
# 문자열 사전
# =============================================================================
def test_the_dictionary_numbers_strings_in_order_and_ignores_case() -> None:
    strings = StringPool()
    assert [strings.intern(text) for text in ("krw", "USD", "KRW")] == [0, 1, 0]
    assert strings.texts() == ["KRW", "USD"]
    assert strings.get("usd") == 1


def test_looking_up_a_string_does_not_add_it() -> None:
    strings = StringPool()
    assert strings.get("KRW") == MISSING
    assert len(strings) == 0


def test_a_saved_dictionary_is_restored_only_when_the_codes_stay() -> None:
    strings = StringPool()
    strings.intern("KRW")
    strings.intern("USD")
    assert not strings.restore(["USD", "KRW", "EUR"])
    assert not strings.restore(["KRW"])
    assert strings.texts() == ["KRW", "USD"]
    assert strings.restore(["KRW", "USD", "EUR"])
    assert strings.get("EUR") == 2
