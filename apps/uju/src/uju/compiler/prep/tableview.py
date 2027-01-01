"""준비 프로그램에 넘기는 표 풀입니다."""

from __future__ import annotations

import ctypes

import numpy as np

from ...tables.flat import FlatTables
from ...tables.strings import StringPool


class _Tables(ctypes.Structure):
    """`uju_tables` 입니다(`runtime/uju_prep_table.h`)."""

    _fields_ = [
        *((name, ctypes.c_void_p) for name in FlatTables._fields),
        *((name, ctypes.c_void_p) for name in ("cols_collide", "flat_collide", "pool_blob", "pool_off")),
        *((name, ctypes.c_int64) for name in ("names_collide", "n_codes", "n_canon", "n_tables")),
    ]


class TableView:
    """표 풀의 배열과 표 사전의 문자를 C 가 읽는 구조체로 묶습니다. 표의 배열은 복사하지 않습니다."""

    def __init__(self, tables: FlatTables, strings: StringPool) -> None:
        self.tables = tables
        # 풀을 만든 뒤에 사전에 들어온 문자는 어느 표에도 없으므로 넘기지 않습니다.
        texts = strings.texts()[: len(tables.code_table)]
        encoded = [text.encode("utf-8", "surrogatepass") for text in texts]
        named = np.flatnonzero(tables.code_table >= 0)
        #: 표 번호마다의 이름입니다.
        self.names = {int(tables.code_table[code]): texts[code] for code in named}
        # 이름은 대문자로 바꿔 사전에 넣습니다. 코드가 표나 컬럼보다 적으면 대소문자만 다른 이름이 있습니다.
        self._arrays = (
            *tables,
            np.diff(tables.cols_off) < tables.n_cols,
            np.diff(tables.flat_off) < tables.n_keys + tables.n_cols,
            np.frombuffer(b"".join([*encoded, b"\0"]), dtype=np.uint8),
            np.cumsum([0, *map(len, encoded)], dtype=np.int64),
        )
        counts = (len(named) < len(tables.n_rows), len(texts), len(tables.canon_value), len(tables.n_rows))
        self.struct = _Tables(*(array.ctypes.data for array in self._arrays), *counts)
