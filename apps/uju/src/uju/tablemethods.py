"""모델이 `self.` 로 부르는 표 메서드입니다.

표를 읽는 규칙은 `uju.tables.reader` 와 `uju.tables.grid` 에 있고, 이 모듈은 모델이 쓰는 이름과 서명을 정합니다.
메서드는 `Uju` 가 상속하는 내부 기반 `_TableReader` 에 있으며, IR 해석기와 C 엔진의 호스트도 이 메서드를 부릅니다.

    rate = self.table_lookup("mortality", plan, sex, "qx")               # 찾지 못하면 중단합니다
    rate = self.table_lookup("mortality", plan, sex, "qx", default=0.0)

찾지 못했을 때의 동작은 `default` 가 정합니다. 주지 않으면 계약 필드 읽기(`self.policy_field`)와 같이 중단합니다. 문자를
읽는 메서드(`*_text`)는 따로 있습니다. `default` 가 없는 호출은 이름을 보아야 반환하는 자료형을 알 수 있기 때문입니다.
"""

from __future__ import annotations

import numpy as np

from uju.plural import counted

from .lanes import current_lanes
from .markers import RAISE
from .spec import model_spec
from .tables import grid, reader
from .tables.codes import LaneMismatchError
from .tables.messages import describe_error, lane_mismatch_message
from .tables.table import Table

#: `[run] global_table_name` 을 적지 않았을 때 `global_value` 가 읽는 표의 이름입니다.
DEFAULT_GLOBAL_TABLE_NAME = "run_settings"


def global_table_of(model) -> str:
    """모델이 `global_value` 로 읽는 표의 이름을 반환합니다."""
    return model.global_table_name or DEFAULT_GLOBAL_TABLE_NAME


class _TableReader:
    """`Uju` 가 상속하는 표 메서드입니다. 표 풀은 `Uju._get_table_pool` 과 `Uju._get_grid_tables` 가 제공합니다.

    `uju` 패키지의 클래스라 여기 이름은 전부 프레임워크 이름입니다. 모델이 다시 정의하면 클래스를 만들 때
    중단합니다(`uju.frameworknames.validate_framework_names`). 분석기는 이 클래스를 모델 속성을 주는 클래스로
    세지 않습니다(`uju.frameworknames.model_classes`).
    """

    #: 인스턴스에 넣는 상태의 이름입니다. 클래스 `__dict__` 에 없으므로 이름 검사가 여기서 읽습니다
    #: (`uju.frameworknames._instance_state_attribute`).
    _TABLEREADER_INSTANCE_NAMES: frozenset[str] = frozenset({"_month_grids", "_uju_labeled_rows"})

    # =========================================================================
    # 원소 하나
    # =========================================================================
    def table_lookup(self, table_name: str, *keys, default=RAISE):
        """Looks up one value in a table by keys.

        The keys choose the row. One key more than the table has key levels chooses the value column by name;
        without it the first value column is read. A blank cell reads as 0. If nothing is found it returns
        `default`; without a default it stops.
        """
        cell = self._find_cell(table_name, keys)
        if cell is not None:
            return cell.number()
        if default is RAISE:
            raise KeyError(self._lookup_failure(table_name, keys))
        return default

    def table_lookup_text(self, table_name: str, *keys, default=RAISE) -> str:
        """The text version of `table_lookup`. `default` is a string as well."""
        cell = self._find_cell(table_name, keys)
        if cell is not None:
            return cell.text()
        if default is RAISE:
            raise KeyError(self._lookup_failure(table_name, keys))
        return default

    def _find_cell(self, table_name, keys):
        """키로 원소를 찾습니다. `uju inspect policy` 는 이 메서드를 바꿔 조회를 기록합니다."""
        return reader.locate(self._read_table(table_name), keys)

    def _lookup_failure(self, table_name, keys) -> str:
        """키로 찾지 못했을 때의 문구입니다. 표의 키 레벨 수와 준 키의 수를 함께 적습니다."""
        levels = self._read_table(table_name).n_keys
        # numpy 스칼라의 repr 은 `np.str_('A')` 입니다.
        plain = tuple(key.item() if isinstance(key, np.generic) else key for key in keys)
        text = (
            f"{table_name}: lookup failed keys={plain} (the table has {counted(levels, 'key level')}, {len(keys)} "
            "arguments given)"
        )
        if not reader.key_count_ok(len(keys), levels):
            text += (
                "; the number of arguments differs from the number of key levels of the table "
                f"({reader.SET_INDEX_ADVICE})"
            )
        return text

    def table_cell(self, table_name: str, row, column, *, default=RAISE):
        """Reads one cell by a 1-based row number, unlike `table_lookup`, which finds the row by keys.

        `table_cell(t, table_row_count(t), 'X')` reads the last row. Row 0 is also the last row, and a negative
        number counts back from it (-1 is the row before the last).
        """
        cell = reader.locate_row(self._read_table(table_name), row, column)
        if cell is not None:
            return cell.number()
        if default is RAISE:
            raise KeyError(f"{table_name}: lookup failed row={row} column={column}")
        return default

    def table_cell_text(self, table_name: str, row, column, *, default=RAISE) -> str:
        """The text version of `table_cell`. `default` is a string as well."""
        cell = reader.locate_row(self._read_table(table_name), row, column)
        if cell is not None:
            return cell.text()
        if default is RAISE:
            raise KeyError(f"{table_name}: lookup failed row={row} column={column}")
        return default

    def table_row_count(self, table_name: str) -> int:
        """The number of rows of the table."""
        return self._read_table(table_name).n_rows

    def table_column_count(self, table_name: str) -> int:
        """The number of value columns of the table (key columns excluded)."""
        return self._read_table(table_name).n_cols

    def _read_table(self, name: object) -> Table:
        """표를 찾고, 모델이 읽은 표로 기록합니다. 표가 없으면 `FileNotFoundError` 입니다."""
        pool = self._get_table_pool()
        table = pool.table(str(name))
        pool.mark_read(table.name)
        return table

    # =========================================================================
    # 전역 표
    # =========================================================================
    def global_value(self, name: str, *, default=RAISE):
        """Reads one variable of the global table. If it is missing it returns `default`; without a default it stops.

        The global table has one row per variable and one column per run. It is the table named by
        `global_table_name` (`[run] global_table_name`), or `run_settings` when that is not set. The column is
        `uju_spec.run_column` with the run_id in place of `{id}` (`run_7` for run_id 7 by default).

        The type of `default` decides the expected type (text for a string, a number for a number). Without a
        default the cell decides: a text cell that does not read as a number is text, and anything else is a number.
        """
        table, column, rows = self._labeled_rows()
        return reader.labeled_value(table, rows, column, name, default)

    def _labeled_rows(self) -> tuple[Table, int, dict[str, int]]:
        """전역 표와, 이 실행의 컬럼 번호와, 변수마다의 행입니다. 표나 run_id 가 바뀌면 다시 찾습니다."""
        table = self._read_table(global_table_of(self))
        cached = self.__dict__.get("_uju_labeled_rows")
        if cached is None or cached[0] != (table, self.run_id):
            column = reader.run_column(table, self.run_id, model_spec(type(self)).run_column)
            cached = (table, self.run_id), (table, column, reader.label_rows(table))
            self.__dict__["_uju_labeled_rows"] = cached
        return cached[1]

    # =========================================================================
    # 시나리오 전부의 한 달
    # =========================================================================
    def scenario_column(self, table_name: str, *keys):
        """Returns the values of every scenario at one point in time, as an array of shape `(scenarios,)`.

        It reads the whole scenario axis rather than one cell. The last two keys are the year and the month, and
        the keys before them are the index keys. The cost does not depend on the number of scenarios.

        The length can be 1. A table without a scenario axis (a discount curve indexed by currency, for example)
        has one row, which means the value is the same for every scenario; numpy broadcasts it when the caller
        assigns it with `arr[:, i, j] = ...`.

        A point outside the table is NaN, because 0 could not be told apart from a computed 0.

        The width is the number of scenarios of this run. If the table has more, only the first ones are
        returned; if it has fewer, the read stops.
        """
        *keys, year, month = keys
        return self._month_column(table_name, tuple(keys), int(year) * 12 + int(month))

    def scenario_column_date(self, table_name: str, *keys):
        """The version of `scenario_column` that takes the year and month as one last key, `YYYYMM`."""
        *keys, date = keys
        year, month = divmod(int(date), 100)
        return self._month_column(table_name, tuple(keys), year * 12 + month)

    def _month_column(self, table_name, keys, month: int):
        """월 격자에서 한 달의 값을 이번 실행의 시나리오 수만큼 읽습니다. 읽은 격자는 표와 키마다 보관합니다.

        시나리오가 하나인 표는 그대로 반환합니다. 모든 시나리오가 같은 값을 씁니다.
        """
        table = self._read_table(table_name)
        grids = self.__dict__.setdefault("_month_grids", {})
        if (table, keys) not in grids:
            grids[table, keys] = reader.month_grid(table, keys)
        values = grids[table, keys].at(month)
        lanes = current_lanes()
        if 1 != len(values) < lanes:
            raise LaneMismatchError(lane_mismatch_message(str(table_name), len(values), lanes))
        return values[:lanes]

    # =========================================================================
    # 격자 참조
    # =========================================================================
    def grid_ref(self, out, table_name: str, *keys):
        """Fills `out` (five integers) with a reference to a monthly grid of a table, and returns `out`.

        Instead of copying the grid, it records `(table, first row, row step, count, first month)` once per
        policy, and the time loop reads one cell of that table with `grid_cell`. If the table or the row is
        missing, or the count is neither 1 nor at least the number of scenarios of this run, it does not stop
        here: it leaves a reference that cannot be read. A reference is made even for a table no branch reads,
        so stopping and failing is left to the reader, `grid_cell`.

        `out` is an integer array of `Shape(5)`. The property declares its return type as
        `Annotated[Array[int], Shape(5)]`.
        """
        name = str(table_name)
        pool = self._get_table_pool()
        pool.mark_read(name)
        # 풀을 만들면서 표의 이름과 키가 문자열 사전에 들어가므로 참조보다 먼저 만듭니다.
        tables = self._get_grid_tables(name)
        return grid.grid_ref(out, tables, pool.strings, name, keys, current_lanes())

    def grid_cell(self, ref, scenario_id, month, *, default=RAISE) -> float:
        """Reads the cell `(scenario, month)` of the grid a reference points to.

        If the cell cannot be read it returns `default`; without a default it stops.

        `month` is `year * 12 + month`. `scenario_id` is a number counted from 0, as `self.scenario_id` is,
        not a value of the scenario level of the table. A reference whose count is 1 points to the same row
        whatever the scenario. For a table without a scenario axis, pass `0` as `scenario_id` so that the time
        method does not depend on the scenario.

        Failures are handled like `table_lookup`. A reference without a row and a month the table does not
        cover give `default` (`KeyError` without one); a missing table is `FileNotFoundError` whatever the
        default; a cell that is not a number (blank, text) is `ValueError`. A reference whose count is short of
        the number of scenarios is `LaneMismatchError` whatever the default and the scenario number, as in
        `scenario_column`. A scenario number outside the scenarios of the table is `IndexError` whatever the
        default and the month.
        """
        try:
            return grid.grid_cell(self._get_grid_tables().numeric, ref, int(scenario_id), int(month), default)
        except (KeyError, IndexError, FileNotFoundError, ValueError, LaneMismatchError) as error:
            if detail := describe_error(error, self._get_table_pool().strings):
                error.add_note(detail)
            raise
