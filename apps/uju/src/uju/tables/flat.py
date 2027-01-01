"""표들을 이어 붙인 배열입니다. 격자 참조와 C 엔진이 읽습니다.

표 이름, 컬럼 이름, 문자 값은 모두 문자열 사전(`StringPool`)의 코드이고, 표마다의 배열은 시작 위치(`*_off`)로 찾습니다.
그래서 배열만 넘기면 C 가 표를 찾아 읽을 수 있고, 격자 참조는 이 배열 안의 위치를 정수로 적습니다(`uju.tables.grid`).

배열은 전부 읽기 전용입니다. 디스크에 저장한 풀은 읽기 전용으로 매핑하고(`uju.tables.poolcache`), 메모리에서 만든 풀은
:func:`readonly_tables` 가 같은 상태로 만듭니다.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Iterable
from typing import NamedTuple

import numpy as np
from numpy.typing import ArrayLike, NDArray

from .codes import KIND_INT, MISSING
from .pool import TablePool
from .strings import StringPool, canonical_text, number_of
from .table import ScenarioAxis, Table

logger = logging.getLogger(__name__)


class FlatTables(NamedTuple):
    """이어 붙인 표들입니다. 표 `t` 의 배열은 `*_off[t]` 에서 시작합니다."""

    #: 문자열의 코드마다, 그 이름의 표 번호입니다. 표의 이름이 아니면 `MISSING` 입니다. 풀을 만든 뒤에 사전에 들어온
    #: 문자열은 어느 표에도 없고 이 배열에도 없습니다.
    code_table: NDArray[np.int32]

    # 수를 이름이나 문자 키로 쓸 때 그 표기(`canonical_text`)의 코드를 찾는 배열입니다. 수의 오름차순입니다.
    canon_value: NDArray[np.float64]
    canon_code: NDArray[np.int32]

    # 표마다의 크기
    n_rows: NDArray[np.int64]
    n_keys: NDArray[np.int64]
    n_cols: NDArray[np.int64]

    #: 월 격자의 첫 달(`연 * 12 + 월`)입니다. 월 격자가 아닌 표는 `NOT_MONTHS` 입니다.
    month_start: NDArray[np.int64]

    # 첫 키 레벨을 시나리오 축으로 읽을 때의 행 배치입니다(`uju.tables.table.ScenarioAxis`).
    sim_stride: NDArray[np.int64]
    sim_count: NDArray[np.int64]
    sim_first: NDArray[np.float64]

    # 키 레벨의 종류
    kind_off: NDArray[np.int64]
    key_kinds: NDArray[np.int8]

    # 키 행렬과, 키의 사전순으로 정렬한 키 행렬입니다. 레벨 하나의 값이 이어지도록 `key_off + 레벨 * 행 수 + 행` 에
    # 적습니다. 이진 탐색은 대부분 첫 레벨만 읽으므로, 행 하나의 키를 이어 적으면 캐시 줄을 두세 배 더 읽습니다.
    key_off: NDArray[np.int64]
    keys: NDArray[np.float64]
    sorted_keys: NDArray[np.float64]
    #: 정렬한 행마다의 원래 행 번호입니다.
    row_off: NDArray[np.int64]
    sorted_rows: NDArray[np.int64]

    # 값 행렬입니다. `val_off + 행 * 컬럼 수 + 컬럼` 에 적습니다.
    val_off: NDArray[np.int64]
    numeric: NDArray[np.float64]
    # 같은 순서의 문자 코드와 빈칸 표시입니다. 문자 컬럼이 없는 표는 적지 않고 `tx_off` 가 -1 입니다. 그런 표의 빈칸은
    # NaN 입니다.
    texts: NDArray[np.int32]
    blank: NDArray[np.bool_]
    tx_off: NDArray[np.int64]

    # 값 컬럼이 정수 컬럼인지
    col_off: NDArray[np.int64]
    col_is_int: NDArray[np.bool_]

    # 컬럼 이름의 코드와 컬럼 번호입니다. 이진 탐색하도록 코드의 오름차순입니다. `cols_*` 는 값 컬럼만이고, `flat_*` 는
    # 키 레벨(음수 번호)과 값 컬럼입니다.
    cols_off: NDArray[np.int64]
    cols_code: NDArray[np.int32]
    cols_index: NDArray[np.int32]
    flat_off: NDArray[np.int64]
    flat_code: NDArray[np.int32]
    flat_index: NDArray[np.int32]

    #: 키에 NaN 이 있는 표입니다. C 준비 프로그램은 그런 표의 키를 찾지 않고 해석기에
    #: 넘깁니다(`uju.compiler.prep.inputs`).
    key_nan: NDArray[np.bool_]


#: 표를 받을 때마다 이어 붙이는 필드와 자료형입니다. 나머지 필드는 표를 다 받은 뒤에 만듭니다.
TABLE_FIELDS: dict[str, type[np.generic]] = {
    "key_kinds": np.int8,
    "keys": np.float64,
    "sorted_keys": np.float64,
    "sorted_rows": np.int64,
    "numeric": np.float64,
    "texts": np.int32,
    "blank": np.bool_,
    "col_is_int": np.bool_,
}


def readonly_tables(tables: FlatTables) -> FlatTables:
    """배열을 전부 읽기 전용으로 표시하고 그대로 반환합니다.

    풀의 배열을 새로 만드는 함수는 이 함수를 거쳐 반환합니다.
    """
    for array in tables:
        array.flags.writeable = False
    return tables


# =============================================================================
# 만들기
# =============================================================================
class _TableFacts(NamedTuple):
    """표를 놓은 뒤에도 필요한 사실입니다. 이것으로 :meth:`FlatBuilder.finish` 가 나머지 필드를 만듭니다."""

    name: str
    key_names: tuple[str, ...]
    col_names: tuple[str, ...]
    n_rows: int
    has_text: bool
    month_start: int
    axis: ScenarioAxis
    key_nan: bool


class FlatBuilder:
    """표를 하나씩 받아 이어 붙입니다.

    :data:`TABLE_FIELDS` 의 배열은 받는 즉시 `write(필드, 배열)` 로 넘기고 표는 갖고 있지 않습니다. 그래서 `write` 가
    파일에 쓰면 표 전부의 크기와 관계없이 가장 큰 표만큼의 메모리로 풀을 만듭니다. 표 번호는 받은 순서입니다.
    """

    def __init__(self, write: Callable[[str, NDArray], None]) -> None:
        self._write = write
        self._tables: list[_TableFacts] = []

    def __len__(self) -> int:
        return len(self._tables)

    def add(self, table: Table) -> None:
        """표 하나를 이어 붙입니다."""
        write = self._write
        write("key_kinds", np.array(table.key_kinds, dtype=np.int8))
        write("keys", table.keys.ravel(order="F"))
        write("sorted_keys", table.sorted_keys.ravel(order="F"))
        write("sorted_rows", table.sorted_rows)
        write("numeric", table.numeric.ravel())
        write("col_is_int", np.array([kind == KIND_INT for kind in table.col_kinds], dtype=np.bool_))
        if table.texts is not None:
            write("texts", table.texts.ravel())
            write("blank", table.blank.ravel())
        if duplicates := table.duplicate_keys:
            logger.info("[info] Table %r has %d duplicate keys; the first row is read", table.name, duplicates)
        self._tables.append(
            _TableFacts(
                name=table.name,
                key_names=table.key_names,
                col_names=table.col_names,
                n_rows=table.n_rows,
                has_text=table.texts is not None,
                month_start=table.month_start,
                axis=table.scenario_axis,
                key_nan=bool(np.isnan(table.keys).any()),
            )
        )

    def finish(self, strings: StringPool) -> dict[str, NDArray]:
        """:data:`TABLE_FIELDS` 밖의 필드를 만듭니다. 표를 더 받은 뒤에 다시 부를 수 있습니다."""
        tables = self._tables
        for table in tables:
            for name in (table.name, *table.col_names, *table.key_names):
                strings.intern(name)
        n_rows = np.array([table.n_rows for table in tables], dtype=np.int64)
        n_keys = np.array([len(table.key_names) for table in tables], dtype=np.int64)
        n_cols = np.array([len(table.col_names) for table in tables], dtype=np.int64)
        has_text = np.array([table.has_text for table in tables], dtype=np.bool_)

        code_table = np.full(len(strings), MISSING, dtype=np.int32)
        for number, table in enumerate(tables):
            code_table[strings.get(table.name)] = number
        columns, levels_and_columns = [], []
        for table in tables:
            values = list(enumerate(table.col_names))
            columns.append(_by_code(strings, values))
            levels = [(-level - 1, label) for level, label in enumerate(table.key_names)]
            levels_and_columns.append(_by_code(strings, levels + values))
        return {
            "code_table": code_table,
            **_canonical_numbers(strings),
            "n_rows": n_rows,
            "n_keys": n_keys,
            "n_cols": n_cols,
            "month_start": np.array([table.month_start for table in tables], dtype=np.int64),
            "sim_stride": np.array([table.axis.stride for table in tables], dtype=np.int64),
            "sim_count": np.array([table.axis.count for table in tables], dtype=np.int64),
            "sim_first": np.array([table.axis.first for table in tables], dtype=np.float64),
            "kind_off": _offsets(n_keys),
            "key_off": _offsets(n_rows * n_keys),
            "row_off": _offsets(n_rows),
            "val_off": _offsets(n_rows * n_cols),
            "tx_off": np.where(has_text, _offsets(n_rows * n_cols * has_text)[:-1], -1),
            "col_off": _offsets(n_cols),
            **_joined("cols", columns),
            **_joined("flat", levels_and_columns),
            "key_nan": np.array([table.key_nan for table in tables], dtype=np.bool_),
        }


def _canonical_numbers(strings: StringPool) -> dict[str, NDArray]:
    """수의 표기인 문자열을 그 수로 찾는 배열입니다."""
    canon = sorted(
        (number, code)
        for code, number in enumerate(map(number_of, strings.texts()))
        if not math.isnan(number) and strings.get(canonical_text(number)) == code
    )
    return {
        "canon_value": np.array([number for number, _code in canon], dtype=np.float64),
        "canon_code": np.array([code for _number, code in canon], dtype=np.int32),
    }


def _by_code(strings: StringPool, columns: Iterable[tuple[int, str]]) -> list[tuple[int, int]]:
    """`(이름의 코드, 컬럼 번호)` 를 코드의 순서로 정렬합니다. 이름이 같은 컬럼은 앞의 것만 남깁니다."""
    found: dict[int, int] = {}
    for column, label in columns:
        found.setdefault(strings.get(label), column)
    return sorted(found.items())


def _joined(prefix: str, tables: list[list[tuple[int, int]]]) -> dict[str, NDArray]:
    pairs = [pair for table in tables for pair in table]
    return {
        f"{prefix}_off": _offsets([len(table) for table in tables]),
        f"{prefix}_code": np.array([code for code, _column in pairs], dtype=np.int32),
        f"{prefix}_index": np.array([column for _code, column in pairs], dtype=np.int32),
    }


def _offsets(sizes: ArrayLike) -> NDArray[np.int64]:
    """표마다의 시작 위치입니다. 마지막 표의 끝도 읽을 수 있도록 하나 더 적습니다."""
    return np.concatenate([[0], np.cumsum(sizes, dtype=np.int64)], dtype=np.int64)


# =============================================================================
# 메모리에서 만들기
# =============================================================================
class _MemoryStore:
    """:class:`FlatBuilder` 가 넘긴 배열을 메모리에 모읍니다."""

    def __init__(self) -> None:
        self._arrays: dict[str, list[NDArray]] = {field: [] for field in TABLE_FIELDS}

    def write(self, field: str, array: NDArray) -> None:
        self._arrays[field].append(array)

    def tables(self, fields: dict[str, NDArray]) -> FlatTables:
        """모은 배열과 `fields` 로 풀을 만듭니다."""
        joined = {
            field: np.concatenate([np.empty(0, dtype=dtype), *self._arrays[field]])
            for field, dtype in TABLE_FIELDS.items()
        }
        return readonly_tables(FlatTables(**fields, **joined))


def build_flat_tables(pool: TablePool) -> FlatTables:
    """표 폴더의 표 전부를 메모리에서 이어 붙입니다. 표 번호는 이름 순서입니다.

    실행이 여는 풀은 디스크에 저장해 프로세스들이 함께 씁니다(`uju.tables.poolcache.open_flat_tables`). 배열은 같습니다.
    """
    store = _MemoryStore()
    builder = FlatBuilder(store.write)
    for table in pool.stream_tables():
        builder.add(table)
    return store.tables(builder.finish(pool.strings))


class GridTables:
    """격자 참조가 찾은 표만 담는 풀입니다. 계약 하나를 계산하는 파이썬 경로(ujuboard, `uju inspect policy`)가 씁니다.

    그런 계산이 격자로 읽는 표는 몇 개뿐이므로 표 폴더 전부를 읽지 않고, 표를 처음 찾을 때 읽어 끝에 덧붙입니다. 앞서
    담은 표의 위치가 바뀌지 않아, 이미 만든 참조로 나중 풀을 읽어도 됩니다. 표 번호가 찾은 순서라 참조의 위치는 표
    전부의 풀과 다르지만, 참조가 가리키는 값은 같습니다.
    """

    def __init__(self, pool: TablePool) -> None:
        self.pool = pool
        self._store = _MemoryStore()
        self._builder = FlatBuilder(self._store.write)
        #: 찾아본 이름과, 담은 표의 이름입니다.
        self._asked: set[str] = set()
        self._added: set[str] = set()
        self._tables: FlatTables | None = None

    def tables_for(self, name: str) -> FlatTables:
        """`name` 의 표가 들어 있는 풀입니다. 없는 표는 담지 않습니다."""
        if name not in self._asked:
            self._asked.add(name)
            table = self.pool.get(name)
            if table is not None and table.name not in self._added:
                self._added.add(table.name)
                self._builder.add(table)
                self._tables = None
        return self.current()

    def current(self) -> FlatTables:
        """지금까지 담은 표의 풀입니다."""
        if self._tables is None:
            self._tables = self._store.tables(self._builder.finish(self.pool.strings))
        return self._tables
