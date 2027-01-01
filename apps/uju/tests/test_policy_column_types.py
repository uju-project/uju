"""계약 파일의 컬럼을 파일의 값 그대로 읽는지 확인합니다.

배열 필드 `NAME(1)`, `NAME(2)` 의 컬럼은 자료형이 서로 달라도 값이 바뀌지 않습니다. pandas 가 object 컬럼으로 읽는
decimal 과 빈 값이 있는 bool, 사전으로 부호화한 컬럼도 수는 수로, 문자는 문자로 읽습니다. 빈 값은 0 이나 빈 문자입니다.
값이 하나도 없는 컬럼도 같습니다.
엔진과 Python 경로는 모두 `uju.policyfields.read_policy_table` 이 읽은 값을 쓰므로, 여기서는 읽은 값을 파일의 값과
견줍니다.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pyarrow as pa
import pytest
from modelfolder import write_work_folder
from pyarrow import parquet

from uju.analysis.info import PolicyFields
from uju.markers import RAISE
from uju.policyfields import PolicyFileError, policy_value, read_policy_table
from uju.run.preflight.policyfields import mixed_fields, numeric_notes

MODEL = '''"""decimal 필드에 수를 곱하고, 배열 필드의 둘째 컬럼을 읽는 모델입니다."""
from uju import Uju


class Model(Uju):
    @property
    def months(self) -> float:
        return self.policy_field("TERM", default=0) * 12

    @property
    def share_2(self) -> float:
        return self.policy_field("SHARE(2)", default=0.0)

    @property
    def bond(self) -> float:
        return 1000.0 if self.policy_field("FUND(2)", default="") == "BOND" else 0.0

    def out(self, t: int) -> float:
        return self.months + self.share_2 + self.bond + t
'''


EMPTY_COLUMNS_MODEL = '''"""값이 하나도 없는 컬럼을 종류마다 읽는 모델입니다."""
from uju import Uju, policy_field


class Model(Uju):
    base = policy_field(float)
    extra = policy_field(float)
    count = policy_field(int)
    waived = policy_field(bool)
    plan = policy_field(str)

    @property
    def unplanned(self) -> float:
        return 100.0 if self.plan == "" else 0.0

    def out(self, t: int) -> float:
        return self.base + self.extra + self.count + (10.0 if self.waived else 0.0) + self.unplanned
'''


def _read(folder: Path, columns: dict[str, pa.Array]) -> np.ndarray:
    path = folder / "policies.parquet"
    parquet.write_table(pa.table(columns), path)
    return read_policy_table(path, [])


def _values(policies: np.ndarray, name: str, default: Any = 0.0) -> list[Any]:
    return [policy_value(row, name, default) for row in policies]


def test_the_columns_of_an_array_field_keep_their_values(tmp_path: Path) -> None:
    policies = _read(
        tmp_path,
        {
            "FUND(1)": pa.array(["eq", "eq"]),
            "FUND(2)": pa.array(["bond", None]),
            "SHARE(1)": pa.array([1, 1], pa.int64()),
            "SHARE(2)": pa.array([0.25, 0.5], pa.float64()),
            "COUNT(1)": pa.array([1, 2], pa.int8()),
            "COUNT(2)": pa.array([100, 200], pa.int64()),
            "FLAG(1)": pa.array([True, False], pa.bool_()),
            "FLAG(2)": pa.array([0.25, 2.5], pa.float64()),
        },
    )
    # 첫 컬럼의 폭 두 글자로 담으면 `BO` 입니다.
    assert _values(policies, "FUND(2)", "") == ["BOND", ""]
    # 첫 컬럼의 정수로 담으면 0 입니다.
    assert _values(policies, "SHARE(2)") == [0.25, 0.5]
    # 첫 컬럼의 int8 로 담으면 200 이 -56 입니다.
    assert _values(policies, "COUNT(2)") == [100.0, 200.0]
    assert _values(policies, "FLAG(2)") == [0.25, 2.5]
    assert _values(policies, "FLAG(1)") == [1.0, 0.0]
    # 정수끼리는 정수로 둡니다. 문자로 읽는 모델이 `200` 을 받습니다.
    assert policies.dtype["COUNT"].base == np.int64
    assert _values(policies, "COUNT(2)", "") == [100, 200]


def test_a_column_without_values_does_not_decide_the_type(tmp_path: Path) -> None:
    policies = _read(
        tmp_path,
        {
            "FUND(1)": pa.array([None, None], pa.null()),
            "FUND(2)": pa.array(["bond", "eq"]),
            "SHARE(1)": pa.array([None, None], pa.string()),
            "SHARE(2)": pa.array([0.25, None], pa.float64()),
        },
    )
    assert _values(policies, "FUND(1)", "") == ["", ""]
    assert _values(policies, "FUND(2)", "") == ["BOND", "EQ"]
    assert _values(policies, "SHARE(1)") == [0.0, 0.0]
    assert _values(policies, "SHARE(2)") == [0.25, 0.0]


def test_a_field_of_text_and_numbers_is_refused(tmp_path: Path) -> None:
    columns = {"FUND(1)": pa.array([1.5, 2.5]), "FUND(2)": pa.array(["eq", "bond"])}
    message = (
        r"policies\.parquet: The policy columns of field FUND hold different kinds of values: "
        r"FUND\(1\) \(number\), FUND\(2\) \(text\); store the columns of one field all as numbers or all as text"
    )
    with pytest.raises(PolicyFileError, match=message):
        _read(tmp_path, columns)


@pytest.mark.parametrize(
    ("column", "expected"),
    [
        (pa.array([Decimal(20), None, Decimal(7)], pa.decimal128(10, 0)), [20.0, 0.0, 7.0]),
        (pa.array([Decimal("100.50"), None, Decimal("-0.25")], pa.decimal128(18, 2)), [100.5, 0.0, -0.25]),
        (pa.array([True, None, False], pa.bool_()), [1.0, 0.0, 0.0]),
        (pa.array([5, None, 6], pa.int64()).dictionary_encode(), [5.0, 0.0, 6.0]),
        (pa.array([0.5, None, 1.5], pa.float64()).dictionary_encode(), [0.5, 0.0, 1.5]),
    ],
    ids=["decimal", "decimal-with-a-fraction", "bool-with-an-empty-value", "dictionary-of-integers", "dictionary"],
)
def test_a_number_that_pandas_reads_as_objects_is_a_number(
    column: pa.Array, expected: list[float], tmp_path: Path
) -> None:
    policies = _read(tmp_path, {"TERM": column})
    values = _values(policies, "TERM")
    assert values == expected
    assert all(type(value) is np.float64 for value in values)
    # 문자로 읽으면 `"20" * 12` 는 `"20"` 을 열두 번 이어 붙인 문자입니다.
    assert [value * 12 for value in values] == [number * 12 for number in expected]


@pytest.mark.parametrize(
    "column",
    [
        pa.array([None, None], pa.decimal128(12, 2)),
        pa.array([None, None], pa.bool_()),
        pa.array([None, None], pa.decimal128(12, 2)).dictionary_encode(),
    ],
    ids=["decimal", "bool", "dictionary-of-decimals"],
)
def test_a_number_column_without_values_is_zero(column: pa.Array, tmp_path: Path) -> None:
    """pandas 는 이 컬럼을 object 로 읽고 값의 종류를 볼 값이 없습니다. 파일의 스키마가 수의 컬럼임을 압니다."""
    policies = _read(tmp_path, {"EXTRA": column})
    # 문자 컬럼으로 담으면 기본값 없이 읽은 값이 빈 문자이고, `!= 0` 이 참입니다.
    for default in (0.0, float("nan"), RAISE):
        values = _values(policies, "EXTRA", default)
        assert values == [0.0, 0.0]
        assert all(type(value) is np.float64 for value in values)


def test_a_number_index_without_values_is_zero(tmp_path: Path) -> None:
    """인덱스로 적은 컬럼도 계약의 필드입니다."""
    frame = pd.DataFrame({"ID": [1, 2], "WAIVED": pd.array([None, None], dtype="boolean"), "BASE": [1.0, 2.0]})
    frame.set_index(["ID", "WAIVED"]).to_parquet(tmp_path / "policies.parquet")
    policies = read_policy_table(tmp_path / "policies.parquet", [])
    assert _values(policies, "WAIVED", RAISE) == [0.0, 0.0]
    assert _values(policies, "ID") == [1.0, 2.0]


def test_a_column_without_a_type_is_zero_as_a_number_and_empty_as_text(tmp_path: Path) -> None:
    """pandas 의 `None` 컬럼은 파일에 자료형이 없습니다. 읽는 쪽이 수로 읽으면 0, 문자로 읽으면 빈 문자입니다."""
    nothing = pa.array([None, None], pa.null())
    policies = _read(tmp_path, {"EXTRA": nothing, "FUND(1)": nothing, "FUND(2)": nothing})
    for default in (0.0, 0, False, float("nan")):
        values = _values(policies, "EXTRA", default)
        assert values == [0.0, 0.0]
        assert all(type(value) is np.float64 for value in values)
    # 문자로 읽거나 기본값 없이 읽으면 고치기 전과 같습니다.
    for default in ("", RAISE, None):
        assert _values(policies, "EXTRA", default) == ["", ""]
    for default in (0.0, np.zeros(3), (0.0, 0.0, 0.0)):
        numbers = policy_value(policies[0], "FUND", default)
        assert numbers.dtype == np.float64
        assert numbers.tolist() == [0.0, 0.0, 0.0]
    assert policy_value(policies[0], "FUND", "").tolist() == ["", "", ""]
    assert policy_value(policies[0], "fund(2)", 0.0) == 0.0


@pytest.mark.parametrize(
    "order", [("FUND(1)", "FUND(2)"), ("FUND(2)", "FUND(1)")], ids=["no-type-first", "number-first"]
)
def test_an_array_of_columns_without_values_takes_the_type_the_file_has(order: tuple[str, str], tmp_path: Path) -> None:
    """자료형이 없는 컬럼이 앞에 있어도, 값이 없는 decimal 컬럼이 필드를 수의 필드로 정합니다."""
    columns = dict(zip(order, [pa.array([None], pa.null()), pa.array([None], pa.decimal128(12, 2))], strict=True))
    policies = _read(tmp_path, columns)
    for default in (0.0, float("nan"), RAISE):
        assert policy_value(policies[0], "FUND", default).tolist() == [0.0, 0.0, 0.0]


def test_only_a_column_without_a_type_follows_the_read(tmp_path: Path) -> None:
    """문자 컬럼은 값이 하나도 없어도 문자 컬럼이고, 값이 있는 문자 컬럼의 빈 값은 수로 읽어도 빈 문자입니다.

    빈 문자를 읽을 때마다 0 으로 바꾸면, 문자 컬럼을 수의 기본값으로 읽고 `== ""` 로 견주던 모델의 값이 조용히 바뀝니다.
    """
    columns = {
        "PLAN": pa.array(["a", None, ""]),
        "NOTE": pa.array([None, None, None], pa.string()),
        "FUND(1)": pa.array([None, None, None], pa.null()),
        "FUND(2)": pa.array(["eq", None, None]),
    }
    policies = _read(tmp_path, columns)
    for default in (0, float("nan"), RAISE):
        assert _values(policies, "PLAN", default) == ["A", "", ""]
        assert _values(policies, "NOTE", default) == ["", "", ""]
        assert _values(policies, "FUND(1)", default) == ["", "", ""]
    # 행마다 배열의 종류가 달라지지 않습니다.
    assert [policy_value(row, "FUND", 0.0).tolist() for row in policies] == [["", "", "EQ"], ["", "", ""], ["", "", ""]]


def test_a_dictionary_of_text_is_text_and_its_empty_value_is_empty(tmp_path: Path) -> None:
    policies = _read(tmp_path, {"PLAN": pa.array(["eq", None, "bond"]).dictionary_encode()})
    assert _values(policies, "PLAN", "") == ["EQ", "", "BOND"]


def test_an_array_of_texts_takes_a_longer_text_later(tmp_path: Path) -> None:
    policies = _read(tmp_path, {"FUND(1)": pa.array(["eq"]), "FUND(2)": pa.array(["bond"])})
    held = policy_value(policies[0], "FUND", "")
    assert held.tolist() == ["", "EQ", "BOND"]
    # 파일에서 가장 긴 값의 폭으로 돌려주면 사본에 써 넣은 더 긴 문자가 `LONG` 으로 잘립니다. 커널은 자르지 않습니다.
    held[1] = "LONGER"
    assert held[1] == "LONGER"


def test_an_array_of_texts_read_as_numbers_keeps_its_width(tmp_path: Path) -> None:
    """수의 기본값으로 읽은 문자 배열은 폭이 정해진 배열입니다. 객체 배열이면 `np.sum` 이 오류 없이 문자를 이어 붙입니다."""
    policies = _read(tmp_path, {"SCORE(1)": pa.array(["20"]), "SCORE(2)": pa.array(["30"])})
    held = policy_value(policies[0], "SCORE", 0.0)
    assert held.dtype.kind == "U"
    with pytest.raises(TypeError):
        np.sum(held)


def test_time_columns_of_different_units_are_one_field(tmp_path: Path) -> None:
    days = [np.datetime64("2027-01-31"), np.datetime64("2027-02-28")]
    columns = {
        "WHEN(1)": pa.array(np.array(days[:1], dtype="datetime64[ns]")),
        "WHEN(2)": pa.array(np.array(days[1:], dtype="datetime64[us]")),
    }
    policies = _read(tmp_path, columns)
    assert list(policies["WHEN"][0][1:]) == days


# =============================================================================
# 실행 전 점검
# =============================================================================
def test_the_check_reports_a_field_of_text_and_numbers(tmp_path: Path) -> None:
    """문자 컬럼과 수 컬럼이 섞인 배열 필드는 읽을 때 실행을 중단하므로 실행 전 점검이 먼저 알립니다."""
    path = tmp_path / "policies.parquet"
    columns = {
        "FUND(1)": pa.array([1.5, 2.5]),
        "FUND(2)": pa.array(["eq", "bond"]),
        # 값이 없는 컬럼은 읽을 때도 자료형을 묻지 않습니다.
        "SHARE(1)": pa.array([None, None], pa.string()),
        "SHARE(2)": pa.array([0.25, 0.5]),
    }
    parquet.write_table(pa.table(columns), path)
    [mixed] = mixed_fields(path, parquet.read_schema(path))
    assert mixed.name == "FUND" and mixed.columns == {"FUND(1)": "double", "FUND(2)": "string"}
    assert mixed.message == (
        "Field FUND of policy file policies.parquet has text columns and number columns: FUND(1) (number), "
        "FUND(2) (text). The run stops when it reads this file; store the columns of one field all as numbers or "
        "all as text."
    )
    with pytest.raises(PolicyFileError, match="field FUND"):
        read_policy_table(path, [])


def test_the_check_reports_a_decimal_that_float64_cannot_hold(tmp_path: Path) -> None:
    """decimal 컬럼도 float64 로 읽으므로, 2^53 을 넘는 식별자는 끝자리가 달라집니다."""
    path = tmp_path / "policies.parquet"
    columns = {
        "POLNO": pa.array([Decimal(12345678901234567890), Decimal(3)], pa.decimal128(20, 0)),
        "RATE": pa.array([Decimal("0.25"), None], pa.decimal128(10, 2)),
    }
    parquet.write_table(pa.table(columns), path)
    fields = PolicyFields({"": dict.fromkeys(("POLNO", "RATE"), ())})
    [note] = numeric_notes(path, parquet.read_schema(path), fields)
    assert note.fields == {"POLNO": "decimal128(20, 0)"} and note.max_abs == 12345678901234567890
    assert "store it as a string field" in note.message


@pytest.mark.slow
def test_a_run_computes_with_the_values_of_the_file(tmp_path: Path) -> None:
    """`uju run` 과 Python 경로는 같은 값을 읽으므로 서로 견주어서는 틀린 값이 드러나지 않습니다. 값을 적어 둡니다."""
    columns = {
        "TERM": [Decimal(20), None],
        "SHARE(1)": [1, 1],
        "SHARE(2)": [0.25, 0.5],
        "FUND(1)": ["eq", "eq"],
        "FUND(2)": ["bond", None],
    }
    folder = write_work_folder(tmp_path / "work", MODEL, vars={"out": [0]}, policies={"P": columns})
    assert "[warning]" not in folder.uju("check").stderr
    folder.uju("run")
    # 고치기 전에는 `"20" * 12` 가 2.02e23 이고, 정수로 담은 0.25 가 0 이고, `BOND` 가 `BO` 였습니다.
    assert folder.output("by_policy")["out"].tolist() == [240.0 + 0.25 + 1000.0, 0.5]
    assert folder.matches_python().all()


@pytest.mark.parametrize(
    "empty",
    [
        pa.array([None, None], pa.null()),
        pa.array([None, None], pa.decimal128(12, 2)),
        pa.array([None, None], pa.bool_()),
    ],
    ids=["no-type", "decimal", "bool"],
)
def test_a_run_reads_columns_without_values(empty: pa.Array, tmp_path: Path) -> None:
    """고치기 전에는 실행이 모든 계약을 `could not convert string to float: ''` 로 실패시켰습니다."""
    folder = write_work_folder(
        tmp_path / "work", EMPTY_COLUMNS_MODEL, vars={"out": [0]}, policies={"P": {"BASE": [1.0]}}
    )
    columns = {"BASE": pa.array([100.5, 200.0]), "EXTRA": empty, "COUNT": empty, "WAIVED": empty}
    parquet.write_table(
        pa.table({**columns, "PLAN": pa.array([None, None], pa.null())}), folder.root / "policies" / "P.parquet"
    )
    assert "[warning]" not in folder.uju("check").stderr
    folder.uju("run")
    assert folder.output("by_policy")["out"].tolist() == [200.5, 300.0]
    assert folder.matches_python().all()


@pytest.mark.slow
def test_a_run_reports_a_field_of_text_and_numbers_in_one_line(tmp_path: Path) -> None:
    columns = {"TERM": [20.0], "SHARE(1)": [1], "SHARE(2)": [0.5], "FUND(1)": [1.5], "FUND(2)": ["bond"]}
    folder = write_work_folder(tmp_path / "work", MODEL, vars={"out": [0]}, policies={"P": columns})
    assert "[warning] Field FUND of policy file P.parquet has text columns and number columns" in (
        folder.uju("check").stderr
    )
    done = folder.uju("run", code=1)
    printed = done.stdout + done.stderr
    assert "ERROR: P.parquet: The policy columns of field FUND hold different kinds of values" in printed
    assert "Traceback" not in printed
