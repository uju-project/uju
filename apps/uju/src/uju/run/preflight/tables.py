"""모델이 리터럴 이름으로 읽는 표가 표 폴더에 있고, 키 수와 컬럼이 호출과 맞는지 판정합니다."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from pyarrow import parquet

from uju.analysis.info import TableReadSite
from uju.analysis.tablereads import TABLE_SCENARIO_METHODS
from uju.plural import counted, listed
from uju.tables import files as tablefiles
from uju.tables.pool import TablePool
from uju.tables.reader import SET_INDEX_ADVICE, key_count_ok


@dataclass
class TableCheck:
    """표 하나를 읽는 호출들과 표 파일을 비교한 결과입니다."""

    #: 표 파일. 표 폴더에 없으면 `None`.
    path: Path | None
    #: 이 표를 읽는 속성들.
    readers: list[str]
    #: 모든 계약이 실패하는 문제들.
    problems: list[str] = field(default_factory=list)
    #: 그 읽기를 지나는 계약만 실패하는 문제들.
    warnings: list[str] = field(default_factory=list)
    #: 실행을 막지 않는 사실들.
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _TableFile:
    """parquet 메타데이터에서 읽은 표의 모양입니다."""

    name: str
    path: Path
    keys: Sequence[str]
    columns: Sequence[str]


def check_table(
    dirs: Collection[str | Path], name: str, sites: Sequence[TableReadSite], num_scenarios: int | None
) -> TableCheck:
    """표 하나를 표 폴더에서 찾아 읽는 호출마다 키 수와 컬럼을 비교합니다.

    엔진은 가지 밖의 읽기를 모든 계약에서 계산하므로 표가 없으면 모든 계약이 실패합니다. 가지 안에서만 읽는 표는 그
    가지를 지나는 계약만 실패하므로 실행을 막지 않습니다. 시나리오 읽기(`grid_ref`)의 문제도 그 읽기를 지나는 계약만
    실패합니다.
    """
    check = TableCheck(
        TablePool([Path(folder) for folder in dirs]).path_of(name), sorted({site.reader for site in sites})
    )
    if check.path is None:
        where = f"(read by: {listed(check.readers)}); folders searched: {', '.join(map(str, dirs)) or 'none'}"
        absent = f"Table {name!r} is in none of [run] table_dirs"
        if all(site.guarded for site in sites):
            check.notes.append(f"{absent}; the read is inside a branch, so only policies that take it fail {where}")
        else:
            check.problems.append(f"{absent} {where}")
        return check
    try:
        keys = tablefiles.parquet_keys(parquet.read_schema(check.path))
    except Exception as error:
        check.problems.append(f"Could not read the parquet file of table {name!r}: {check.path}: {error}")
        return check
    file = _TableFile(name, check.path, keys.names, keys.value_fields)
    for site in sites:
        if site.method in TABLE_SCENARIO_METHODS:
            check.warnings.extend(
                f"{problem} A policy that takes that read is left as failed." for problem in _mismatches(file, site)
            )
        else:
            check.problems.extend(_mismatches(file, site))
    if num_scenarios is not None and (warning := _short_scenario_axis(file, sites, num_scenarios)):
        check.warnings.append(warning)
    return check


def _mismatches(file: _TableFile, site: TableReadSite) -> Iterator[str]:
    """호출 하나가 표의 키 수나 컬럼과 맞지 않는 점들입니다."""
    if site.keys is not None and (problem := _key_count_problem(file, site)):
        yield problem
    if site.column is not None and (problem := _column_problem(file, site)):
        yield problem


def _key_count_problem(file: _TableFile, site: TableReadSite) -> str | None:
    levels = len(file.keys)
    shown = f"Table {file.name!r} has {levels}" + (f"({', '.join(file.keys)})" if file.keys else "") + " key levels"
    if site.method in TABLE_SCENARIO_METHODS:
        # 시나리오 읽기는 첫 키 레벨을 시나리오 축으로 쓸 수 있습니다.
        if site.keys in (levels, levels - 1):
            return None
        return (
            f"{shown} ≠ the {counted(site.keys, 'key')} given by the {site.method} call of {site.reader}. The keys of "
            "a scenario read must number the key levels (no scenario axis) or one fewer (the first level is the "
            f"scenario axis). {SET_INDEX_ADVICE} ({file.path.name})"
        )
    if key_count_ok(site.keys, levels):
        return None
    if site.keys == 0:
        given = "0"
    elif site.column is not None:
        given = f"{site.keys - 1} + value column {site.column!r}"
    else:
        given = f"{site.keys} ({site.keys - 1} if the last one is the value column)"
    return (
        f"{shown} ≠ the keys given by the {site.method} call of {site.reader}: {given}. {SET_INDEX_ADVICE} "
        f"({file.path.name})"
    )


def _column_problem(file: _TableFile, site: TableReadSite) -> str | None:
    if site.keys is None:
        # `table_cell` 은 키 컬럼도 이름으로 읽습니다.
        names, noun = [*file.keys, *file.columns], "column"
    elif site.keys == len(file.keys) + 1:
        names, noun = file.columns, "value column"
    else:
        # 마지막 인자가 값 컬럼이 아니라 키입니다.
        return None
    if _has_name(names, site.column):
        return None
    return (
        f"Table {file.name!r} has no column {site.column!r}: the {site.method} call of {site.reader} "
        f"({counted(len(names), noun)}: {', '.join(names[:8])})"
    )


def _has_name(names: Iterable[str], wanted: str) -> bool:
    """이름이 있는지 봅니다. 표를 읽을 때처럼 대소문자를 가리지 않습니다."""
    return any(name.upper() == wanted.upper() for name in names)


def _short_scenario_axis(file: _TableFile, sites: Sequence[TableReadSite], num_scenarios: int) -> str | None:
    """표의 시나리오가 `[run] num_scenarios` 보다 적으면 그 문제입니다.

    시나리오가 하나인 표는 모든 시나리오가 함께 읽습니다.
    """
    readers = sorted(
        {
            site.reader
            for site in sites
            if site.method in TABLE_SCENARIO_METHODS and site.keys is not None and site.keys + 1 == len(file.keys)
        }
    )
    if not readers:
        return None
    count = tablefiles.first_level_count(file.path)
    if count is None or count == 1 or count >= num_scenarios:
        return None
    return (
        f"The scenario axis ({file.keys[0]}) of table {file.name!r} has {counted(count, 'value')}, fewer than [run] "
        f"num_scenarios = {num_scenarios} (read by: {listed(readers)}). A policy that reads that table is left as "
        "failed (it is computed if the table is not read)."
    )
