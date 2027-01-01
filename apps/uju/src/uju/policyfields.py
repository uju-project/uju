"""계약(모델 포인트) 파일을 구조화 배열로 읽고, 그 배열에서 필드 하나를 읽습니다.

- `NAME(1)`, `NAME(2)` 컬럼은 배열 필드 `NAME` 하나로 묶습니다. 컬럼의 첨자가 원소의 번호입니다.
- 이름은 대소문자를 가리지 않습니다.
- 문자열은 대문자로 바꿉니다. 표의 문자열(`uju.tables.strings.StringPool`)도 대문자라서, 파이썬 경로의 `==` 와 엔진의
  문자 코드 비교가 같은 결과를 냅니다.
- 수는 컬럼의 자료형과 상관없이 float64 로 읽습니다. 엔진도 수를 float64 로 저장합니다.
- 배열 필드의 자료형은 그 필드의 컬럼을 모두 담는 자료형입니다. 컬럼마다 문자의 길이나 수의 자료형이 달라도 값이
  바뀌지 않습니다.
- 빈 값은 0 이고, 문자 컬럼에서는 빈 문자입니다. 값이 하나도 없고 파일에 자료형도 없는 컬럼(pandas 의 `None` 컬럼)은
  읽는 쪽을 따릅니다. 수로 읽으면 0 이고 문자로 읽으면 빈 문자입니다.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from pandas.api.types import infer_dtype, is_bool_dtype, is_float_dtype, is_integer_dtype, is_string_dtype

from .markers import RAISE
from .tables.files import read_parquet_frame
from .tables.messages import missing_field_message
from .tables.strings import fold_text

# =============================================================================
# 적재
# =============================================================================


class PolicyFileError(ValueError):
    """계약 파일의 컬럼을 계약 레코드로 묶을 수 없습니다. 문구가 어긋난 컬럼과 고칠 것을 알립니다."""


#: 배열 필드의 컬럼 이름 `NAME(1)`, `NAME(1, 2)` 입니다.
_ARRAY_COLUMN = re.compile(r"(.+?)\((\d+(?:\s*,\s*\d+)*)\)")


def split_array_column(column: str) -> tuple[str, tuple[int, ...]]:
    """컬럼 이름을 `(필드 이름, 첨자)` 로 나눕니다.

    `NAME(1, 2)` 는 `("NAME", (1, 2))`, 그 밖은 `(column, ())` 입니다.
    """
    match = _ARRAY_COLUMN.fullmatch(column)
    if match is None:
        return column, ()
    return match[1], tuple(int(index) for index in match[2].split(","))


def record_field_names(columns: Iterable[str]) -> tuple[str, ...]:
    """이 컬럼들로 만든 계약 레코드의 필드 이름입니다(:func:`dataframe_to_structured_array` 와 같은 규칙)."""
    return tuple(dict.fromkeys(split_array_column(str(column))[0] for column in columns))


def _resolve_policy_path(value: Path, table_dirs: Iterable[Path]) -> Path:
    """계약 파일의 실제 경로를 찾습니다. 적은 경로를 먼저 보고 `table_dirs` 아래를 봅니다.

    확장자가 없으면 `.parquet` 을 붙인 이름도 찾습니다. 어디에도 없으면 `FileNotFoundError` 입니다.
    """
    table_dirs = list(table_dirs)
    names = [value] if value.suffix else [value, value.with_suffix(".parquet")]
    for folder in (Path(), *table_dirs):
        for name in names:
            if (folder / name).exists():
                return folder / name
    raise FileNotFoundError(f"File not found: {value} (search path: {[str(folder) for folder in table_dirs]})")


def read_policy_table(value: Path, table_dirs: Iterable[Path]) -> NDArray[np.void]:
    """계약 파일을 찾아 구조화 배열로 읽습니다."""
    path = _resolve_policy_path(value, table_dirs)
    try:
        return dataframe_to_structured_array(*_frame_of_the_file(path))
    except PolicyFileError as error:
        raise PolicyFileError(f"{path.name}: {error}") from None


def _frame_of_the_file(path: Path) -> tuple[pd.DataFrame, frozenset[str]]:
    """계약 파일의 표와, 그 컬럼 가운데 파일에 자료형이 없는 것들의 이름을 반환합니다.

    값이 하나도 없는 컬럼은 pandas 가 읽은 표로는 종류를 알 수 없어 문자 컬럼으로 담게 됩니다. 파일의 스키마는 값이
    없어도 decimal·bool 이 수의 컬럼임을 압니다. 이 컬럼은 빈 값의 수 컬럼으로 바꿉니다. pandas 의 `None` 컬럼은
    파일에도 자료형이 없습니다(null). 수인지 문자인지는 읽는 쪽이 정하므로 이름을 알립니다.
    """
    from pyarrow import parquet, types

    df = _with_index_columns(read_parquet_frame(path))
    untyped = set()
    for column in parquet.read_schema(path):
        if column.name not in df.columns or df[column.name].notna().any():
            continue
        kind = column.type.value_type if types.is_dictionary(column.type) else column.type
        if types.is_null(kind):
            untyped.add(column.name)
        elif types.is_decimal(kind) or types.is_boolean(kind):
            df[column.name] = np.nan
    return df, frozenset(untyped)


def _with_index_columns(df: pd.DataFrame) -> pd.DataFrame:
    """인덱스를 컬럼으로 넣은 표입니다. 행 번호뿐인 인덱스는 넣지 않습니다."""
    return df if isinstance(df.index, pd.RangeIndex) else df.reset_index()


#: 구조화 배열의 dtype 에 적어 두는 이름입니다. 파일에 자료형이 없는 컬럼으로만 이루어진 필드들입니다.
_UNTYPED_FIELDS = "uju_untyped_fields"


def dataframe_to_structured_array(df: pd.DataFrame, untyped: frozenset[str] = frozenset()) -> NDArray[np.void]:
    """계약 표를 구조화 배열로 바꿉니다. 행 하나가 계약 하나입니다.

    이름 있는 인덱스는 컬럼으로 넣습니다. 배열 필드의 길이는 가장 큰 첨자에 맞추고, 컬럼이 없는 원소와 빈 값(NA)은 0
    이나 빈 문자열입니다. `untyped` 는 파일에 자료형이 없는 컬럼의 이름입니다. 이 컬럼으로만 이루어진 필드는 빈 문자로
    담고 dtype 의 `metadata` 에 이름을 적어, :func:`policy_value` 가 수로 읽을 때 0 을 주게 합니다.
    """
    df = _with_index_columns(df)

    #: 필드 이름 → {첨자: 컬럼의 값}. 배열이 아닌 필드의 첨자는 `()` 입니다.
    fields: dict[str, dict[tuple[int, ...], pd.Series]] = {}
    for column in df.columns:
        field, index = split_array_column(str(column))
        fields.setdefault(field, {})[index] = _plain(df[column])

    dtype = []
    for field, cells in fields.items():
        if len({len(index) for index in cells}) > 1:
            raise PolicyFileError(
                f"The policy columns of field {field} do not have the same number of indices: "
                f"{[column.name for column in cells.values()]}"
            )
        shape = tuple(max(axis) + 1 for axis in zip(*cells, strict=True))
        dtype.append((field, _field_dtype(field, list(cells.values()), untyped), shape))

    unknown = frozenset(
        field for field, cells in fields.items() if all(column.name in untyped for column in cells.values())
    )
    policies = np.zeros(len(df), dtype=np.dtype(dtype, metadata={_UNTYPED_FIELDS: unknown}) if unknown else dtype)
    for field, cells in fields.items():
        element = policies.dtype[field].base
        for index, column in cells.items():
            policies[field][(..., *index)] = _column_values(column, element)
    return policies


def _plain(series: pd.Series) -> pd.Series:
    """사전으로 부호화한 컬럼(pandas 의 category)을 값의 컬럼으로 바꿉니다. 다른 컬럼은 그대로입니다."""
    return series.astype(object) if isinstance(series.dtype, pd.CategoricalDtype) else series


def _field_dtype(field: str, columns: list[pd.Series], untyped: frozenset[str]) -> np.dtype:
    """필드 하나를 담을 numpy dtype 입니다. 배열 필드는 컬럼을 모두 담는 자료형입니다.

    첫 컬럼의 자료형으로만 담으면 다른 컬럼의 더 긴 문자가 잘리고, 정수 컬럼 옆의 실수가 소수부를 잃고, 좁은 정수 옆의
    큰 정수가 넘칩니다. 문자끼리는 가장 긴 폭, 수끼리와 단위가 다른 시각끼리는 모두를 담는 자료형입니다. 빈 값뿐인
    컬럼은 자료형을 정하지 않습니다. 모든 컬럼이 빈 값뿐이면 파일에 자료형이 있는(`untyped` 에 없는) 첫 컬럼이
    정합니다. 문자와 수를 한 필드에 담을 수는 없습니다.
    """
    filled = [column for column in columns if column.notna().any()] if len(columns) > 1 else columns
    typed = [column for column in columns if column.name not in untyped]
    dtypes = [_column_dtype(column) for column in filled or typed[:1] or columns[:1]]
    if len(set(dtypes)) == 1:
        return dtypes[0]
    kinds = {dtype.kind for dtype in dtypes}
    if kinds == {"U"}:
        return max(dtypes, key=lambda dtype: dtype.itemsize)
    if kinds <= set(_NUMERIC_KINDS) or kinds in ({"M"}, {"m"}):
        return np.result_type(*dtypes)
    held = ", ".join(f"{column.name} ({_kind_name(dtype)})" for column, dtype in zip(filled, dtypes, strict=True))
    raise PolicyFileError(
        f"The policy columns of field {field} hold different kinds of values: {held}; store the columns of one "
        "field all as numbers or all as text"
    )


def _kind_name(dtype: np.dtype) -> str:
    if dtype.kind == "U":
        return "text"
    return "number" if dtype.kind in _NUMERIC_KINDS else str(dtype)


#: pandas 가 object 컬럼으로 읽은 값의 종류(`pandas.api.types.infer_dtype`)마다의 자료형입니다. parquet 의 decimal 과 빈
#: 값이 있는 bool, 사전으로 부호화한 수가 object 컬럼입니다. 여기에 없는 종류는 문자로 읽습니다.
_OBJECT_DTYPES = {
    "boolean": np.dtype(np.bool_),
    **dict.fromkeys(("decimal", "integer", "floating", "mixed-integer-float"), np.dtype(np.float64)),
}


def _column_dtype(series: pd.Series) -> np.dtype:
    """계약 컬럼을 담을 numpy dtype 입니다. 문자는 가장 긴 값에 맞춘 고정폭, 실수는 float64 입니다."""
    dtype = series.dtype
    if dtype == object and (held := _OBJECT_DTYPES.get(infer_dtype(series, skipna=True))) is not None:
        # 문자로 담으면 수로 읽는 모델이 `"20" * 12` 를 계산합니다.
        return held
    if is_string_dtype(dtype):
        longest = series.fillna("").astype(str).str.len().max() if len(series) else 0
        return np.dtype(f"<U{max(int(longest), 1)}")
    if is_bool_dtype(dtype):
        return np.dtype(np.bool_)
    if is_integer_dtype(dtype):
        # 폭과 부호를 그대로 둡니다. uint16 을 int16 에 담으면 65535 가 -1 이 됩니다.
        return np.dtype(getattr(dtype, "numpy_dtype", dtype))
    if is_float_dtype(dtype):
        return np.dtype(np.float64)
    try:
        return np.dtype(dtype)
    except TypeError:
        return np.dtype(object)


def _column_values(series: pd.Series, dtype: np.dtype) -> np.ndarray:
    """컬럼 값을 `dtype` 의 numpy 배열로 바꿉니다. 빈 값은 0 이나 빈 문자열입니다."""
    if not series.notna().any():
        # 빈 값뿐인 컬럼은 자료형이 필드의 자료형과 달라도 됩니다. 문자 컬럼의 빈 값은 수로 바꿀 수 없습니다.
        return np.zeros(len(series), dtype=dtype)
    if dtype.kind == "U":
        return series.fillna("").astype(str).to_numpy().astype(dtype)
    return series.to_numpy(dtype=dtype, na_value=0)


# =============================================================================
# 필드 읽기
# =============================================================================

#: float64 로 읽는 dtype 종류입니다. bool, 부호 있는 정수, 부호 없는 정수, 실수입니다.
_NUMERIC_KINDS = "biuf"


@cache
def _folded_fields(names: tuple[str, ...]) -> dict[str, str]:
    """필드 이름의 casefold → 원래 이름. 겹치면 앞의 필드입니다."""
    folded: dict[str, str] = {}
    for field in names:
        folded.setdefault(field.casefold(), field)
    return folded


@cache
def _locate(names: tuple[str, ...], name: str) -> tuple[str, int | None] | None:
    """`name` 이 가리키는 `(필드, 원소 번호)` 입니다. 필드 전체를 가리키면 번호가 `None` 입니다. 없는 이름은 `None`
    입니다.

    같은 이름, 대소문자만 다른 이름, `NAME(i)` 이면 배열 필드 `NAME` 의 `i` 번 원소의 순서로 찾습니다.
    """

    def field_named(text: str) -> str | None:
        return text if text in names else _folded_fields(names).get(text.casefold())

    field = field_named(name)
    if field is not None:
        return field, None
    head, _, index = name.removesuffix(")").partition("(")
    if not name.endswith(")") or not index.lstrip("-").isdigit():
        return None
    field = field_named(head)
    return None if field is None else (field, int(index))


def has_policy_field(names: tuple[str, ...], name: str) -> bool:
    """이 필드들을 가진 계약 레코드에서 `Uju.policy_field(name)` 이 필드를 찾을 수 있는지입니다.

    찾을 수 없는 이름을 읽는 계약은 기본값으로 계산하거나, 기본값이 없으면 실패합니다. `NAME(i)` 의 번호가 배열의 길이를
    넘는지는 스키마로 알 수 없어 검사하지 않습니다.
    """
    return _locate(names, name) is not None


def policy_value(row: np.void, name: str, default: Any = RAISE) -> Any:
    """계약 레코드에서 필드 하나를 읽습니다. `Uju.policy_field` 가 부릅니다.

    수는 float64 이고 문자열은 대문자입니다. `default` 가 문자열이면 수도 원래의 값으로 반환합니다. `str(3)` 은 `'3'`
    이지만 float64 로 바꾸면 `'3.0'` 이기 때문입니다.

    필드가 없으면 `default` 입니다. `default` 를 주지 않았거나(`RAISE`) NaN 이면 `KeyError` 입니다. NaN 으로 계산하면
    `max(nan, …) != 0` 같은 비교가 오류 없이 참이 되므로 「기본값 없음」으로 다룹니다.
    """
    names = row.dtype.names or ()
    try:
        value = _stored_value(row, names, name)
    except (KeyError, IndexError):
        if default is RAISE or _is_nan(default):
            raise KeyError(missing_field_message(name, names)) from None
        return _folded(default)
    if not isinstance(default, str):
        if _has_no_type(row, names, name) and _is_number(default):
            # 문자 컬럼으로 담은 빈 문자입니다. 수로 읽으면 다른 빈 값처럼 0 입니다.
            return np.float64(0) if np.ndim(value) == 0 else np.zeros(np.shape(value))
        return _folded(_policy_number(value))
    text = _folded(value)
    # 문자로 읽은 배열은 `text_array` 처럼 객체 배열입니다. 파일에서 가장 긴 값의 폭으로 두면, 모델이 그 배열의 사본에
    # 써 넣는 더 긴 문자를 Python 경로만 자릅니다.
    return text.astype(object) if isinstance(text, np.ndarray) and text.dtype.kind == "U" else text


def _stored_value(row: np.void, names: tuple[str, ...], name: str) -> Any:
    """레코드에 담긴 값 그대로 읽습니다. 없는 이름은 `KeyError`, 배열 길이를 넘는 번호는 `IndexError` 입니다."""
    found = _locate(names, name)
    if found is None:
        raise KeyError(name)
    field, index = found
    return row[field] if index is None else row[field][index]


def _has_no_type(row: np.void, names: tuple[str, ...], name: str) -> bool:
    """레코드에 있는 `name` 이 파일에 자료형이 없는 컬럼의 필드인지입니다(:data:`_UNTYPED_FIELDS`)."""
    untyped = (row.dtype.metadata or {}).get(_UNTYPED_FIELDS)
    if not untyped:
        return False
    found = _locate(names, name)
    return found is not None and found[0] in untyped


#: 수 하나의 자료형입니다.
_NUMBERS = (bool, int, float, np.bool_, np.integer, np.floating)


def _is_number(default: Any) -> bool:
    """수로 읽겠다는 기본값인지입니다. 수, 수의 배열, NaN(「기본값 없음」)입니다. 기본값을 주지 않은 읽기는 아닙니다."""
    if isinstance(default, (np.ndarray, tuple, list)):
        return np.asarray(default).dtype.kind in _NUMERIC_KINDS
    return isinstance(default, _NUMBERS)


def _policy_number(value: Any) -> Any:
    """수를 float64 로 바꿉니다. 그 밖의 값은 그대로 둡니다.

    numpy 스칼라를 그대로 쓰면 bool 의 `+` 는 논리합이 되고 int8 의 곱은 넘쳐서, 계산한 값이 필드의 자료형에 따라
    달라집니다. 2^53 을 넘는 정수는 반올림됩니다.
    """
    if isinstance(value, np.ndarray):
        return value.astype(np.float64, copy=False) if value.dtype.kind in _NUMERIC_KINDS else value
    if isinstance(value, _NUMBERS):
        return np.float64(value)
    return value


def _folded(value: Any) -> Any:
    """문자 값을 대문자로 바꿉니다. 그 밖의 값은 그대로 둡니다."""
    if isinstance(value, str):
        return fold_text(value)
    if isinstance(value, np.ndarray) and value.dtype.kind in "US":
        return np.char.upper(value)
    return value


def _is_nan(value: Any) -> bool:
    return isinstance(value, (float, np.floating)) and math.isnan(value)
