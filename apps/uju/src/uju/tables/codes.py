"""표를 읽는 모듈이 함께 쓰는 코드 값과 예외 문구입니다."""

from __future__ import annotations

# =============================================================================
# 찾은 결과와 컬럼의 종류
# =============================================================================
#: 행 번호, 컬럼 번호, 문자 코드를 찾지 못했을 때의 값입니다.
MISSING = -1

#: 키 레벨과 값 컬럼의 종류입니다. 키 행렬에는 문자 키의 문자 코드와 수 키의 값을 담습니다.
KIND_TEXT = 0
KIND_INT = 1
KIND_FLOAT = 2

# =============================================================================
# 월 격자와 시나리오 축
# =============================================================================
#: 컬럼이 연속된 달이 아니어서 월 격자로 읽을 수 없는 표의 첫 달입니다.
NOT_MONTHS = -(2**62)

#: 시나리오 축의 행 간격이 음수일 때의 뜻입니다. 앞은 첫 키 레벨이 정수가 아니라는 뜻이고, 뒤는 시나리오마다의 행이
#: 일정한 간격이 아니라는 뜻입니다.
SIM_NONE = -1
SIM_IRREGULAR = -2

# =============================================================================
# 격자 참조
#
# 표 풀의 월 격자 하나를 가리키는 정수 다섯입니다. C 런타임(`uju_prep.h`, `uju_rt.h`)이 같은 값을 씁니다.
# =============================================================================
GRID_REF_WIDTH = 5

#: 첫 행의 첫 원소가 값 배열에서 몇 번째인지입니다. 읽을 수 없는 참조에는 아래의 음수를 적습니다.
REF_BASE = 0
#: 다음 시나리오까지의 원소 수입니다. 시나리오가 하나이면 0 입니다.
REF_STRIDE = 1
#: 시나리오의 수입니다.
REF_COUNT = 2
#: 첫 달(`연 * 12 + 월`)입니다.
REF_START = 3
#: 컬럼 수, 곧 달의 수입니다.
REF_NCOLS = 4

#: 읽을 수 없는 참조에서는 같은 위치에 표 이름의 코드와, 레인 수 또는 표의 키 레벨 수를 적습니다.
REF_NAME = 1
REF_LANES = 3

#: 키에 맞는 행이 없습니다.
REF_ROW_ABSENT = -1
#: 표가 없습니다.
REF_TABLE_ABSENT = -2
#: 표의 시나리오가 레인 수보다 적습니다.
REF_LANES_SHORT = -3
#: 키 수가 표의 키 레벨 수와 맞지 않습니다.
REF_KEY_COUNT = -4
#: 시나리오 축으로 읽을 첫 키 레벨이 정수가 아닙니다.
REF_NOT_INTEGER = -5
#: 시나리오마다의 행이 일정한 간격이 아닙니다.
REF_IRREGULAR = -6

# =============================================================================
# 예외 문구
# =============================================================================
# 격자 참조의 예외는 문구 다음의 인자로 정수를 줍니다. 표 이름은 문자열 사전의 코드입니다. `uju.tables.messages` 의
# `describe_error` 가 그 정수를 이름과 달로 바꿉니다.

#: 다음 인자는 표 이름의 코드입니다.
TABLE_MISSING = "The table file is in none of table_dirs"
GRID_ROW_MISSING = "No row found to build the month grid from"
NOT_MONTH_GRID = "The columns of the table are not consecutive months, so it cannot be read as a month grid"
SIM_NOT_REGULAR = (
    "The rows of the scenario axis are not in ascending order at even spacing, so the grid cannot be computed"
)
SIM_NOT_INTEGER = "The first key level is not an integer, so it cannot be read as the scenario axis"
TABLE_MESSAGES = frozenset({TABLE_MISSING, GRID_ROW_MISSING, NOT_MONTH_GRID, SIM_NOT_REGULAR, SIM_NOT_INTEGER})

#: 다음 인자는 읽으려던 시나리오 번호와 참조의 시나리오 수입니다.
GRID_SCENARIO_OUTSIDE = "The scenario number of grid_cell is outside the table; scenario number, scenario count"

#: 다음 인자는 표 이름의 코드, 시나리오 수, 레인 수입니다.
LANE_MISMATCH = "The scenario axis has fewer values than the lane count"

#: 다음 인자는 표 이름의 코드, 준 키 수, 표의 키 레벨 수입니다.
SCENARIO_KEY_COUNT = "The number of keys of the scenario read does not match the number of key levels of the table"

#: 다음 인자는 읽은 달, 표의 첫 달, 컬럼 수입니다. C 엔진은 달만 줍니다.
GRID_MONTH_MISSING = (
    "The month grid has no column for that month (miss handling: stop); month, first month of the table, column count"
)

#: 다음 인자는 읽은 달과 표의 첫 달입니다.
GRID_CELL_NOT_NUMBER = "A cell of the month grid is not a number (blank or text); month, first month of the table"


class TableMissingError(FileNotFoundError):
    """격자 참조가 가리키는 표가 없습니다. 인자는 `(TABLE_MISSING, 표 이름의 코드)` 입니다."""

    def __str__(self) -> str:
        # `OSError` 는 인자가 둘이면 첫 인자를 errno 로 적습니다.
        if len(self.args) == 2 and isinstance(self.args[0], str):
            return f"{self.args[0]} (table code {self.args[1]})"
        return super().__str__()


class LaneMismatchError(RuntimeError):
    """표의 시나리오가 레인 수(`[run] num_scenarios`)보다 적습니다.

    표에 값이 없다는 예외(`KeyError`, `ValueError`, `FileNotFoundError`)가 아닙니다. 모델은 그 예외들을 잡아 기본값을 쓸
    수 있는데, 실행 설정이 틀린 것을 기본값으로 덮으면 잘못된 결과가 나옵니다.

    격자 참조가 낸 예외의 인자는 `(LANE_MISMATCH, 표 이름의 코드, 시나리오 수, 레인 수)` 이고, 시나리오 열이 낸 예외의
    인자는 문장 하나입니다.
    """

    def __str__(self) -> str:
        if len(self.args) == 4 and isinstance(self.args[0], str):
            return f"{self.args[0]} (table code {self.args[1]}, values {self.args[2]}, lane count {self.args[3]})"
        return super().__str__()
