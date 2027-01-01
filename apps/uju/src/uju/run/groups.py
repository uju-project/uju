"""집계 그룹입니다. `by_scenario` 와 `by_month` 를 계약 파일의 컬럼 값으로 나눠 더합니다.

`[run] group_by = ['product_code']` 처럼 컬럼 이름을 적으면 그 값이 같은 계약을 한 그룹으로 더합니다. 컬럼이 여럿이면
값의 조합이 한 그룹이고, 적지 않으면 모든 계약이 한 그룹입니다. `by_policy` 는 더하지 않고 인덱스에 그룹 값을 붙입니다.

`uju run` 은 워커를 시작하기 전에 계약 파일 전부에서 그 컬럼을 읽어 그룹의 목록(:class:`GroupTable`)을 만들고 실행
입력에 넣습니다. 모든 샤드가 같은 그룹을 같은 순서로 가지므로 샤드의 집계를 그대로 더할 수 있습니다.

집계 배열은 그룹마다 이어 붙인 1차원 배열입니다. 그룹 g 의 시나리오 s 는 `by_scenario[g * num_scenarios + s]` 입니다.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Any, Self

import numpy as np
import pandas as pd
from pyarrow import parquet

from uju.plural import counted
from uju.tables.strings import fold_text

#: 실행 입력의 키. 컬럼 이름과 그룹의 목록입니다.
COLUMNS_KEY = "group_by"
ROWS_KEY = "groups"

#: 그룹 하나의 값들. 컬럼 순서입니다.
Group = tuple[Any, ...]


@dataclass(frozen=True)
class GroupTable:
    """그룹의 목록입니다. 그룹의 번호는 목록에서의 위치입니다."""

    columns: tuple[str, ...] = ()
    rows: tuple[Group, ...] = ()

    @classmethod
    def build(cls, columns: Iterable[str], files: Iterable[Path]) -> Self:
        """계약 파일들에 있는 값의 조합을 모아 정렬합니다. 빈 값은 맨 뒤입니다."""
        names = tuple(columns)
        if not names:
            return cls()
        found = {row for path in files for row in _read_rows(path, names)}
        try:
            rows = sorted(found, key=lambda row: [(value is None, value) for value in row])
        except TypeError as error:
            raise ValueError(
                f"The value kind of aggregation columns {', '.join(names)} differs between files ({error}). "
                "A column must have the same kind in every policy file."
            ) from None
        return cls(names, tuple(rows))

    @classmethod
    def from_job(cls, job: Mapping[str, Any]) -> Self:
        """실행 입력에서 읽습니다."""
        return cls(tuple(job.get(COLUMNS_KEY, ())), tuple(tuple(row) for row in job.get(ROWS_KEY, ())))

    def to_job(self) -> dict[str, Any]:
        """실행 입력에 넣을 값입니다. 그룹이 없으면 비어 있습니다."""
        if not self.columns:
            return {}
        return {COLUMNS_KEY: list(self.columns), ROWS_KEY: [list(row) for row in self.rows]}

    @property
    def count(self) -> int:
        """그룹의 수입니다. 컬럼을 적지 않았으면 1 입니다."""
        return len(self.rows) if self.columns else 1

    def describe(self) -> str:
        """로그에 적을 문구입니다(`product_code: 23 groups`)."""
        return f"{', '.join(self.columns)}: {len(self.rows)} groups" if self.columns else ""

    @cached_property
    def _position_of(self) -> dict[Group, int]:
        return {row: position for position, row in enumerate(self.rows)}

    def positions(self, path: Path, policy_ids: Sequence[int]) -> np.ndarray:
        """계약 파일에서 고른 계약마다의 그룹 번호입니다."""
        if not self.columns:
            return np.zeros(len(policy_ids), dtype=np.int64)
        rows = _read_rows(path, self.columns)
        found = np.empty(len(policy_ids), dtype=np.int64)
        for index, policy_id in enumerate(policy_ids):
            position = self._position_of.get(rows[policy_id])
            if position is None:
                raise ValueError(
                    f"The aggregation key {rows[policy_id]!r} of policy {policy_id} in {path.name} is not in the group "
                    "table. The policy files changed after planning. Run again."
                )
            found[index] = position
        return found

    def index(self, groups: np.ndarray, ids: Sequence[int], name: str) -> pd.Index:
        """행마다 그룹의 값과 번호를 붙인 인덱스입니다. `(그룹 컬럼들…, name)` 이고, 그룹이 없으면 `name` 하나입니다.

        그룹의 값을 데이터 컬럼에 두면 `uju merge` 가 그 값까지 더하므로 인덱스에 둡니다.
        """
        ids = np.asarray(ids, dtype=np.int64)
        if not self.columns:
            return pd.Index(ids, name=name)
        levels = [pd.Index(values).take(groups) for values in zip(*self.rows, strict=True)]
        return pd.MultiIndex.from_arrays([*levels, ids], names=[*self.columns, name])

    def aggregate_index(self, size: int, name: str) -> pd.Index:
        """집계 배열의 인덱스입니다. 그룹마다 0 부터 ``size - 1`` 까지의 번호가 있습니다."""
        if not self.columns:
            return pd.RangeIndex(size, name=name)
        return self.index(np.repeat(np.arange(self.count), size), np.tile(np.arange(size), self.count), name)


def _read_rows(path: Path, columns: Sequence[str]) -> list[Group]:
    """계약 파일에서 집계 컬럼만 읽어 계약마다의 값을 반환합니다. 컬럼 이름은 대소문자를 가리지 않습니다."""
    names = parquet.read_schema(path).names
    by_folded = {name.casefold(): name for name in reversed(names)}
    resolved = [column if column in names else by_folded.get(column.casefold()) for column in columns]
    if None in resolved:
        missing = [column for column, name in zip(columns, resolved, strict=True) if name is None]
        raise ValueError(
            f"Policy file {path.name} has no aggregation columns: {', '.join(missing)} "
            f"({counted(len(names), 'column')} in the file). [run] group_by holds column names of the policy parquet."
        )
    table = parquet.read_table(path, columns=resolved)
    return list(zip(*([_group_value(value) for value in table.column(name).to_pylist()] for name in resolved)))


def _group_value(value: Any) -> Any:
    """값을 실행 입력과 샤드 기록의 JSON 에 적을 수 있게 바꿉니다.

    문자는 모델이 계약 필드를 읽을 때처럼 대문자로 맞춥니다. NaN 은 자신과 같지 않아 그룹으로 모이지 않으므로 `None`
    으로 바꿉니다.
    """
    if isinstance(value, str):
        return fold_text(value)
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    return value if isinstance(value, (bool, int, float)) else str(value)
