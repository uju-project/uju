"""표 폴더의 parquet 파일을 찾고, 파일이 선언한 키를 읽습니다."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from .strings import fold_text

if TYPE_CHECKING:
    import pandas as pd
    import pyarrow

#: 표 파일을 한꺼번에 읽는 스레드 수입니다. 공유 폴더에서는 파일마다의 지연이 겹쳐 열 배쯤 빨라집니다. 여러 노드가 함께
#: 시작하면 파일 서버가 이 수의 배수만큼 요청을 받으므로 더 늘리지 않습니다.
FILE_THREADS = 16


# =============================================================================
# 파일 찾기와 읽기
# =============================================================================
class SameTableNameError(RuntimeError):
    """한 표 폴더 안의 두 파일이 대소문자만 다른 이름입니다. 표 폴더를 고쳐야 하는 오류입니다.

    표에 값이 없다는 예외(`KeyError`, `ValueError`, `FileNotFoundError`)가 아닙니다. 모델은 그 예외들을 잡아 기본값을 쓸
    수 있는데, 표 폴더가 틀린 것을 기본값으로 덮으면 잘못된 결과가 나옵니다.
    """


def first_table_files(dirs: Iterable[Path | str]) -> dict[str, Path]:
    """표 이름마다의 parquet 파일입니다. 이름이 같은 파일이 여러 폴더에 있으면 앞 폴더의 파일입니다.

    표 이름은 대소문자를 가리지 않으므로, 앞 폴더의 `RATES.parquet` 은 뒤 폴더의 `rates.parquet` 도 가립니다. 한 폴더
    안에 대소문자만 다른 파일이 둘 있으면 어느 것이 그 표인지 정할 수 없어 `SameTableNameError` 입니다. 앞 폴더가
    가리는 이름이어도 같습니다.
    """
    found: dict[str, Path] = {}
    for folder in dirs:
        hidden = {fold_text(name) for name in found}
        in_folder: dict[str, Path] = {}
        for path in sorted(Path(folder).glob("*.parquet")):
            name = fold_text(path.stem)
            if (other := in_folder.setdefault(name, path)) is not path:
                raise SameTableNameError(
                    "Two table files in one folder have the same table name, because table names ignore case: "
                    f"{other.name} and {path.name} in {other.parent}. Keep one of them, or rename one"
                )
            if name not in hidden:
                found[path.stem] = path
    return found


def read_buffer(path: Path | str) -> pyarrow.Buffer:
    """파일의 바이트를 arrow 버퍼로 읽습니다.

    arrow 의 작업 스레드는 표를 다 읽은 뒤에 입력을 놓습니다. 입력이 파이썬 객체이면 그때 GIL 이 필요한데, 파이썬이
    종료하는 중이면 프로세스가 `terminate called without an active exception` 으로 중단됩니다.
    """
    import pyarrow

    with pyarrow.OSFile(str(path)) as source:
        return source.read_buffer()


def read_parquet_frame(path: Path | str) -> pd.DataFrame:
    """parquet 파일을 DataFrame 으로 읽습니다.

    `pd.read_parquet` 에 경로를 주면 :func:`read_buffer` 의 문제가 생깁니다.
    """
    import pandas as pd
    import pyarrow

    return pd.read_parquet(pyarrow.BufferReader(read_buffer(path)))


# =============================================================================
# 키
# =============================================================================
class ParquetKeys(NamedTuple):
    """parquet 파일이 선언한 키입니다. pandas 의 인덱스로 적은 컬럼이 키이고, 나머지가 값입니다."""

    #: 키 레벨의 이름입니다. 이름이 없는 레벨은 `level_0` 처럼 부릅니다.
    names: tuple[str, ...]
    #: 키 레벨을 적은 컬럼입니다. `numbers` 가 있으면 비어 있습니다.
    fields: tuple[str, ...]
    #: 컬럼 없이 적은 정수 키의 값입니다. pandas 는 간격이 일정한 정수 키의 시작과 끝과 간격만 적습니다.
    numbers: range | None
    #: 값 컬럼입니다.
    value_fields: tuple[str, ...]


def parquet_keys(schema: pyarrow.Schema) -> ParquetKeys:
    """스키마의 pandas 메타데이터에서 키를 읽습니다."""
    metadata = schema.pandas_metadata or {}
    index = metadata.get("index_columns") or []
    match index:
        case [{"kind": "range", "name": str(name), "start": start, "stop": stop, "step": step}]:
            return ParquetKeys((name,), (), range(start, stop, step), tuple(schema.names))
    labels = {column.get("field_name"): column.get("name") for column in metadata.get("columns") or []}
    levels = {field: level for level, field in enumerate(index) if isinstance(field, str) and field in schema.names}
    return ParquetKeys(
        names=tuple(labels.get(field) or f"level_{level}" for field, level in levels.items()),
        fields=tuple(levels),
        numbers=None,
        value_fields=tuple(name for name in schema.names if name not in levels),
    )


def first_level_count(path: Path) -> int | None:
    """첫 키 레벨의 서로 다른 값의 수입니다. 정수 키가 아니거나 읽을 수 없는 파일이면 `None` 입니다."""
    import pyarrow
    from pyarrow import compute, parquet

    try:
        schema = parquet.read_schema(path)
        keys = parquet_keys(schema)
        if keys.numbers is not None:
            return len(keys.numbers)
        if not keys.fields or not pyarrow.types.is_integer(schema.field(keys.fields[0]).type):
            return None
        column = parquet.read_table(path, columns=[keys.fields[0]]).column(0)
    except (OSError, pyarrow.ArrowException):
        return None
    return compute.count_distinct(column, mode="all").as_py()


def duplicate_key_rows(keys: pd.DataFrame) -> int:
    """키 컬럼만 담은 DataFrame 에서 앞에 같은 키가 있는 행의 수입니다. NaN 이 있는 키는 어느 키와도 같지 않습니다."""
    return int(keys.dropna().duplicated().sum())


def duplicate_key_counts(dirs: Iterable[Path | str]) -> dict[str, int]:
    """같은 키가 여러 행에 있는 표마다의 :func:`duplicate_key_rows` 입니다. 키 컬럼만 읽습니다."""
    import pyarrow
    from pyarrow import parquet

    counts: dict[str, int] = {}
    for name, path in first_table_files(dirs).items():
        try:
            fields = parquet_keys(parquet.read_schema(path)).fields
            if not fields:
                continue
            keys = parquet.read_table(path, columns=list(fields)).to_pandas(ignore_metadata=True)
        except (OSError, pyarrow.ArrowException):
            continue
        if duplicates := duplicate_key_rows(keys):
            counts[name] = duplicates
    return counts
