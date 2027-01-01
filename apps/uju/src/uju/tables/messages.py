"""표 읽기의 예외 문구입니다.

격자 참조의 예외는 문구와 정수만 담습니다(`uju.tables.codes`). 이 모듈은 그 정수를 표의 이름과 달로 바꿉니다.
"""

from __future__ import annotations

from collections.abc import Sequence

from uju.plural import counted

from . import codes
from .reader import SET_INDEX_ADVICE
from .strings import StringPool


def describe_error(error: BaseException, strings: StringPool) -> str:
    """격자 참조의 예외를 표의 이름과 달로 설명합니다. 격자 참조의 예외가 아니면 빈 문자열입니다."""
    # 모델이 낸 예외의 인자는 무엇이든 될 수 있습니다. 배열은 문구와 견주지 못합니다.
    if not error.args or not isinstance(error.args[0], str):
        return ""
    message, *values = error.args
    match message, values:
        case codes.LANE_MISMATCH, [name, count, lanes]:
            return lane_mismatch_message(strings.text(name), count, lanes)
        case codes.SCENARIO_KEY_COUNT, [name, given, levels]:
            return _scenario_key_count_message(strings.text(name), given, levels)
        case codes.GRID_MONTH_MISSING, [month, first, columns]:
            return f"{message}: month {_yyyymm(month)}, table months {_yyyymm(first)}~{_yyyymm(first + columns - 1)}"
        case codes.GRID_MONTH_MISSING, [month]:
            # C 엔진은 읽은 달만 남깁니다. 표의 달은 `uju inspect policy` 가 출력합니다.
            return f"{message.split(';')[0]}: month {_yyyymm(month)}"
        case codes.GRID_SCENARIO_OUTSIDE, [scenario, count]:
            return _scenario_outside_message(scenario, count)
        case codes.GRID_CELL_NOT_NUMBER, [month, first]:
            return f"{message}: month {_yyyymm(month)}, first month of the table {_yyyymm(first)}"
        # C 엔진은 준 키 수를 남기지 않아 표 이름만 줍니다.
        case _, [name] if message in codes.TABLE_MESSAGES or message == codes.SCENARIO_KEY_COUNT:
            if 0 <= name < len(strings):
                return f"{message}: table {strings.text(name)!r}"
            return f"{message}: table code {name} (name not in the dictionary)"
        case _:
            return ""


def lane_mismatch_message(table: str, count: int, lanes: int) -> str:
    """표의 시나리오가 실행의 시나리오 수보다 적다는 문구입니다."""
    return (
        f"The scenario axis (first key level) of table {table!r} has {counted(count, 'value')}, fewer than the lane "
        f"count {lanes} ([run] num_scenarios). Replace the table with one that has at least num_scenarios trials, or "
        "lower [run] num_scenarios"
    )


def _scenario_outside_message(scenario: int, count: int) -> str:
    return (
        f"{codes.GRID_SCENARIO_OUTSIDE.split(';')[0]}: scenario number {scenario}, and the table has "
        f"{counted(count, 'scenario')}, numbered 0 to {count - 1}. Pass a number counted from 0, such as "
        "self.scenario_id"
    )


def _scenario_key_count_message(table: str, given: int, levels: int) -> str:
    return (
        f"{codes.SCENARIO_KEY_COUNT}: table {table!r}, {counted(given, 'key')} given, {counted(levels, 'key level')}. "
        f"Give {counted(levels, 'key')} for a table without a scenario axis and {max(levels - 1, 0)} for a table whose "
        f"first level is the scenario axis. {SET_INDEX_ADVICE}"
    )


def missing_field_message(name: str, fields: Sequence[str] = ()) -> str:
    """계약 파일에 없는 필드를 기본값 없이 읽었다는 문구입니다. `fields` 는 계약 파일의 필드입니다."""
    message = (
        f"Policy field '{name}' is not in the policy file and cannot be read (no default); match the columns of the "
        "policy file or give that read a literal default in the model"
    )
    return f"{message}. Fields of the policy file: {list(fields)}" if fields else message


def _yyyymm(month: int) -> str:
    """`연 * 12 + 월` 을 표의 컬럼 이름처럼 적습니다."""
    year, index = divmod(month - 1, 12)
    return f"{year:04d}{index + 1:02d}"
