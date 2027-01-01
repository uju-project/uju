"""parquet 파일의 바이트를 표(`uju.tables.table.Table`)로 바꿉니다.

파일을 읽는 일(:func:`read_file`)은 스레드에서 해도 되고, 표를 만드는 일(:func:`build_table`)은 순서대로 해야 합니다.
문자열이 사전에 들어가는 순서가 그 문자열의 코드이기 때문입니다.
"""

from __future__ import annotations

import math
import sys
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

import numpy as np
import pandas as pd
from numpy.typing import NDArray

from .codes import KIND_FLOAT, KIND_INT, KIND_TEXT, MISSING
from .files import ParquetKeys, parquet_keys, read_buffer
from .signatures import content_signature
from .strings import StringPool, canonical_text, number_of
from .table import Table

if TYPE_CHECKING:
    import pyarrow

#: float64 로 정확히 적을 수 있는 정수의 한계입니다.
_EXACT_INT = 2**53


# =============================================================================
# 파일
# =============================================================================
class TableFile(NamedTuple):
    """읽은 parquet 파일 하나입니다."""

    name: str
    arrow: pyarrow.Table
    #: 읽은 바이트의 내용 서명입니다. 읽은 뒤에 파일이 바뀌어도 표와 서명은 짝이 맞습니다.
    signature: str


def read_file(path: Path) -> TableFile:
    """parquet 파일을 한 번 읽어 표와 내용 서명을 반환합니다."""
    import pyarrow
    from pyarrow import parquet

    data = read_buffer(path)
    # `parquet.read_table` 은 데이터셋 API 를 거쳐 작은 파일에서 두 배 넘게 느립니다.
    return TableFile(path.stem, parquet.ParquetFile(pyarrow.BufferReader(data)).read(), content_signature(data))


def release_arrow_memory() -> None:
    """arrow 가 갖고 있는 빈 메모리를 운영 체제에 반환합니다. 표를 많이 읽으면 수백 MiB 가 남습니다."""
    if arrow := sys.modules.get("pyarrow"):
        arrow.default_memory_pool().release_unused()


# =============================================================================
# 표 만들기
# =============================================================================
class _Column(NamedTuple):
    """키 레벨이나 값 컬럼 하나입니다. 문자이면 파이썬 값들이고, 수이면 배열입니다."""

    kind: int
    values: Iterable[object] | NDArray


def build_table(file: TableFile, strings: StringPool) -> Table:
    """읽은 파일을 표로 만듭니다.

    pandas 로 바꾸는 시간이 읽는 시간만큼 걸리므로, 바꾸지 않아도 결과가 같은 파일은 arrow 에서 바로 만듭니다.
    """
    arrow = file.arrow
    keys = parquet_keys(arrow.schema)
    if not _reads_without_pandas(arrow, keys):
        return table_from_frame(file.name, arrow.to_pandas(), strings)
    if keys.numbers is not None:
        levels = [_Column(KIND_INT, np.array(keys.numbers))]
    else:
        levels = [_arrow_column(arrow.column(field)) for field in keys.fields]
    columns = (_arrow_column(arrow.column(field)) for field in keys.value_fields)
    return _table(file.name, strings, arrow.num_rows, dict(zip(keys.names, levels)), keys.value_fields, columns)


def table_from_frame(name: str, frame: pd.DataFrame, strings: StringPool) -> Table:
    """DataFrame 을 표로 만듭니다. 인덱스가 키입니다.

    이름 없는 `RangeIndex` 는 키가 없는 표입니다. 이름이 있으면 키입니다. pandas 는 간격이 일정한 정수 키도
    `RangeIndex` 로 바꿉니다.
    """
    index = frame.index
    levels: dict[str, _Column] = {}
    if index.name is not None or not isinstance(index, pd.RangeIndex):
        for level, label in enumerate(index.names):
            levels[f"level_{level}" if label is None else str(label)] = _pandas_level(index.get_level_values(level))
    columns = (_pandas_column(frame.iloc[:, at]) for at in range(frame.shape[1]))
    return _table(name, strings, len(frame), levels, [str(label) for label in frame.columns], columns)


def _table(
    name: str,
    strings: StringPool,
    n_rows: int,
    levels: Mapping[str, _Column],
    col_names: Sequence[str],
    columns: Iterable[_Column],
) -> Table:
    """컬럼들을 행렬로 모읍니다. 문자열은 키 레벨의 순서로, 그다음 값 컬럼의 순서로 사전에 넣습니다."""
    keys = np.empty((n_rows, len(levels)), dtype=np.float64)
    for level, (label, (kind, values)) in enumerate(levels.items()):
        if kind == KIND_TEXT:
            values = [strings.intern(canonical_text(value)) for value in values]
        elif kind == KIND_INT and _largest(values) >= _EXACT_INT:
            raise ValueError(
                f"Key '{label}' of table '{name}' has an integer that float64 cannot hold exactly "
                f"({int(_largest(values))})"
            )
        keys[:, level] = values

    numeric = np.empty((n_rows, len(col_names)), dtype=np.float64)
    kinds: list[int] = []
    text_columns: dict[int, tuple[list[int], list[bool]]] = {}
    for at, (kind, values) in enumerate(columns):
        if kind == KIND_INT and _largest(values) >= _EXACT_INT:
            # 문자로 읽으면 정수의 표기를 잃지 않습니다.
            kind, values = KIND_TEXT, values.tolist()
        if kind == KIND_TEXT:
            cells = [_text_cell(value) for value in values]
            text_columns[at] = [strings.intern(text) for text, _, _ in cells], [blank for _, _, blank in cells]
            values = [number for _, number, _ in cells]
        numeric[:, at] = values
        kinds.append(kind)

    texts = blank = None
    if text_columns:
        texts, blank = np.full(numeric.shape, MISSING, dtype=np.int32), np.isnan(numeric)
        for at, (codes, blanks) in text_columns.items():
            texts[:, at], blank[:, at] = codes, blanks
    return Table(
        name=name,
        strings=strings,
        key_names=tuple(levels),
        key_kinds=tuple(level.kind for level in levels.values()),
        keys=keys,
        col_names=tuple(col_names),
        col_kinds=tuple(kinds),
        numeric=numeric,
        texts=texts,
        blank=blank,
    )


def _text_cell(value: object) -> tuple[str, float, bool]:
    """문자 컬럼의 값 하나를 (문자, 수로 읽은 값, 빈칸인지)로 바꿉니다."""
    if value is None:
        return "", math.nan, True
    if isinstance(value, str):
        return value, number_of(value), not value.strip()
    if pd.api.types.is_scalar(value) and pd.isna(value):
        return str(value), math.nan, True
    try:
        return str(value), float(value), False
    except (TypeError, ValueError):
        return str(value), math.nan, False


def _largest(numbers: NDArray) -> float:
    """절댓값이 가장 큰 수입니다."""
    return float(np.abs(numbers.astype(np.float64)).max(initial=0.0))


# =============================================================================
# arrow 와 pandas 의 컬럼
# =============================================================================
def _reads_without_pandas(arrow: pyarrow.Table, keys: ParquetKeys) -> bool:
    """pandas 를 거치지 않아도 결과가 같은 파일인지 판정합니다. pandas 는 결측을 자료형에 따라 다른 값으로 바꿉니다."""
    names = arrow.schema.names
    return (
        len(set(names)) == len(names)
        and (keys.numbers is None or len(keys.numbers) == arrow.num_rows)
        and all(_arrow_kind(field.type) is not None for field in arrow.schema)
        and not any(column.null_count for column in arrow.columns)
    )


def _arrow_kind(dtype: pyarrow.DataType) -> int | None:
    """arrow 자료형의 종류입니다. pandas 가 값을 바꿀 수 있는 자료형이면 `None` 입니다."""
    from pyarrow import types

    if types.is_string(dtype) or types.is_large_string(dtype):
        return KIND_TEXT
    if types.is_integer(dtype) and not types.is_uint64(dtype):
        return KIND_INT
    return KIND_FLOAT if types.is_floating(dtype) else None


def _arrow_column(column: pyarrow.ChunkedArray) -> _Column:
    kind = _arrow_kind(column.type)
    return _Column(kind, column.to_pylist() if kind == KIND_TEXT else column.to_numpy())


def _pandas_column(values: pd.Series | pd.Index) -> _Column:
    if pd.api.types.is_integer_dtype(values.dtype):
        kind = KIND_INT
    elif pd.api.types.is_float_dtype(values.dtype):
        kind = KIND_FLOAT
    else:
        return _Column(KIND_TEXT, values.to_numpy(dtype=object))
    # 결측이 있는 정수 컬럼(`Int64`)은 실수 배열로만 적을 수 있습니다.
    return _Column(kind, values.to_numpy(dtype=np.float64, na_value=np.nan) if values.hasnans else values.to_numpy())


def _pandas_level(values: pd.Index) -> _Column:
    """키 레벨입니다. 값 컬럼의 참과 거짓은 문자로 읽지만 키는 0 과 1 로 읽습니다."""
    if pd.api.types.is_bool_dtype(values.dtype):
        return _Column(KIND_INT, values.to_numpy(dtype=np.int64))
    return _pandas_column(values)
