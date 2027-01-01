"""표 파일을 읽고, 표의 값을 화면과 주고받는 값으로 바꿉니다."""

from __future__ import annotations

import functools
import math
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pandas as pd

from uju.tables.files import read_parquet_frame
from uju.tables.signatures import Stamp

from ...errors import BoardError

#: 열의 종류입니다. `other` 는 불리언과 날짜처럼 보기만 하고 고칠 수 없는 열입니다.
type ColumnKind = Literal["integer", "number", "text", "other"]
#: 화면에 보내는 값입니다. 빈칸은 `None` 이고, JSON 에 없는 무한대는 글자입니다.
type CellValue = str | int | float | bool | None


@dataclass(frozen=True)
class TableData:
    """읽은 표입니다. 키 열은 pandas 인덱스이고, 값 열은 위치 번호로 가리킵니다."""

    frame: pd.DataFrame
    #: 키 열의 이름입니다. 키가 없는 표이면 비어 있습니다.
    keys: list[str]
    #: 값 열마다의 종류입니다.
    kinds: list[ColumnKind]

    @classmethod
    def of(cls, frame: pd.DataFrame) -> TableData:
        index = frame.index
        unnamed = isinstance(index, pd.RangeIndex) and index.name is None
        names = (
            []
            if unnamed
            else [f"level_{level}" if name is None else str(name) for level, name in enumerate(index.names)]
        )
        return cls(frame, names, [kind_of(dtype) for dtype in frame.dtypes])

    def copy(self) -> TableData:
        """값을 고쳐도 원래 표가 바뀌지 않는 사본입니다."""
        return TableData(self.frame.copy(), self.keys, self.kinds)


def read_table(path: Path) -> TableData:
    """표를 읽습니다. 바뀌지 않은 파일은 읽어 둔 것을 반환하므로 받은 표를 고치면 안 됩니다."""
    return _read(path, Stamp.of(path))


# 시나리오 표는 수십 MB 라 많이 두지 않습니다.
@functools.lru_cache(maxsize=4)
def _read(path: Path, _stamp: Stamp) -> TableData:
    try:
        return TableData.of(read_parquet_frame(path))
    except Exception as error:
        raise BoardError(f"Could not read the table: {path} ({error})") from error


def kind_of(dtype: Any) -> ColumnKind:
    if pd.api.types.is_bool_dtype(dtype):
        return "other"
    if pd.api.types.is_integer_dtype(dtype):
        return "integer"
    if pd.api.types.is_float_dtype(dtype):
        return "number"
    if pd.api.types.is_object_dtype(dtype) or pd.api.types.is_string_dtype(dtype):
        return "text"
    return "other"


def cell(value: Any) -> CellValue:
    """화면에 보내는 값으로 바꿉니다."""
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float):
        if math.isnan(value):
            return None
        return value if math.isfinite(value) else str(value)
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    return value if isinstance(value, (int, str)) else str(value)


def same(a: Any, b: Any) -> bool:
    """화면에서 같은 값인지 확인합니다. 빈칸끼리 같고, 1 과 1.0 도 같습니다."""
    return cell(a) == cell(b)


def parse(text: str, kind: ColumnKind, column: str, before: Any) -> Any:
    """화면에서 받은 글자를 열의 값으로 바꿉니다. 바꿀 수 없으면 `BoardError` 입니다."""
    # 문자 열에 숫자가 섞여 있으면 그 값은 숫자로 둡니다. 모델은 표의 값마다 숫자인지 문자인지 구별합니다.
    if kind == "text" and not _is_number(before):
        return text
    digits = text.strip().replace(",", "")
    try:
        return _integer(digits) if kind == "integer" else float(digits or "nan")
    except (ValueError, OverflowError):
        if kind == "text":
            return text
        wanted = "integers" if kind == "integer" else "numbers"
        raise BoardError(f"Column {column} holds {wanted}. Got: {text!r}") from None


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float, np.number)) and not isinstance(value, bool)


def _integer(digits: str) -> int:
    """정수입니다. `1e3` 과 `2.0` 도 받습니다. 정수가 아니면 `ValueError` 나 `OverflowError` 입니다."""
    with suppress(ValueError):
        return int(digits)
    number = int(float(digits))
    if number != float(digits):
        raise ValueError(digits)
    return number
