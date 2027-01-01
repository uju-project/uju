"""변수가 읽는 표를 찾습니다. 「이 변수의 표」가 씁니다.

정의의 소스에 적힌 표 이름은 문자열 상수에서 찾습니다(`names_in_source`). `self.table_lookup(self.rate_table, …)` 처럼
이름이 계산 중에 정해지는 조회는 소스에서 찾을 수 없습니다. 그래서 계산하는 모델 인스턴스가 읽은 표도 기록합니다
(`TableReads`).
"""

from __future__ import annotations

import re
import sys
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable
from types import CodeType
from typing import Any

from uju.core import Uju
from uju.tablemethods import global_table_of

_STRING = re.compile(r"""(?P<quote>["'])(?P<text>[^"'\\\n]+)(?P=quote)""")

#: 표 이름을 받는 메서드마다 그 인자의 순서입니다.
_TABLE_ARGUMENTS = {
    "table_lookup": 0,
    "table_lookup_text": 0,
    "table_cell": 0,
    "table_cell_text": 0,
    "table_row_count": 0,
    "table_column_count": 0,
    "scenario_column": 0,
    "scenario_column_date": 0,
    "grid_ref": 1,
}

#: 호출 스택에서 변수를 찾을 때 거슬러 올라가는 단계 수입니다.
_MAX_DEPTH = 12


def names_in_source(source: str, tables: Iterable[str]) -> list[str]:
    """소스의 문자열 상수에 있는 표 이름입니다. 소스에 나온 순서이고, 대소문자를 구별하지 않습니다."""
    by_key = {table.casefold(): table for table in tables}
    texts = (match["text"].casefold() for match in _STRING.finditer(source))
    return list(dict.fromkeys(by_key[text] for text in texts if text in by_key))


class TableReads:
    """모델 인스턴스가 계산하면서 읽은 표를 변수마다 기록합니다.

    인스턴스에만 표 메서드를 감싼 함수를 둡니다. 모델 클래스는 바꾸지 않습니다. 계약과 시나리오에 따라 다른 표를 읽는
    변수는 이번 계산에서 읽은 표만 기록합니다.
    """

    def __init__(self, model: Uju, variables: Collection[str]) -> None:
        self._variables = variables
        self._tables: defaultdict[str, set[str]] = defaultdict(set)
        self._owners: dict[CodeType, str | None] = {}
        for name, position in _TABLE_ARGUMENTS.items():
            setattr(model, name, self._recorded(getattr(model, name), position))
        model.global_value = self._recorded_global(model)

    def tables_of(self, variable: str) -> list[str]:
        """변수가 읽은 표의 이름입니다. 이름 순입니다."""
        return sorted(self._tables.get(variable, ()), key=str.casefold)

    def _recorded(self, method: Callable[..., Any], position: int) -> Callable[..., Any]:
        def read(*args: Any, **kwargs: Any) -> Any:
            self._record(args[position] if len(args) > position else kwargs.get("table_name"))
            return method(*args, **kwargs)

        return read

    def _recorded_global(self, model: Uju) -> Callable[..., Any]:
        method = model.global_value

        def read(*args: Any, **kwargs: Any) -> Any:
            self._record(global_table_of(model))
            return method(*args, **kwargs)

        return read

    def _record(self, table: Any) -> None:
        """호출 스택에서 가장 가까운 변수에 표를 기록합니다."""
        frame = sys._getframe(2)
        for _ in range(_MAX_DEPTH):
            if frame is None:
                return
            if variable := self._owner(frame.f_code):
                self._tables[variable].add(str(table))
                return
            frame = frame.f_back

    def _owner(self, code: CodeType) -> str | None:
        """함수가 정의의 본문이면 그 변수의 이름입니다. 해석기는 정의의 본문을 정의와 이름이 같은 함수로 실행합니다."""
        if code not in self._owners:
            self._owners[code] = code.co_name if code.co_name in self._variables else None
        return self._owners[code]
