"""계약의 수 필드를 두 경로가 모두 float64 로 읽는지 확인합니다.

커널은 `self.policy_field("X", default=…)` 로 읽는 수를 자료형과 관계없이 float64 로 계산합니다(`uju.ir.infer`). 파이썬
경로도 같게 바꿉니다(`uju.policyfields.policy_value`). numpy 의 bool 끼리 더하면 논리합이고 int8 의 곱은 넘칠 수 있기
때문입니다. `-> int` 프로퍼티의 값은 두 경로 모두 int64 입니다.

실행 전 점검은 2^53 을 넘는 정수를 `[warning]`, float64 와 int64 가 아닌 수 필드를 `[info]` 로 적습니다
(`uju.run.preflight.policyfields.numeric_notes`).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pyarrow as pa
from pyarrow import parquet

from uju import Uju
from uju.analysis.info import PolicyFields
from uju.cli import gate
from uju.policyfields import dataframe_to_structured_array, policy_value
from uju.run.preflight.policyfields import NumericNote, numeric_notes

BIG = 12345678901234567


def _policies() -> np.ndarray:
    return dataframe_to_structured_array(
        pd.DataFrame(
            {
                "F": np.array([True, False]),
                "G": np.array([True, True]),
                "AG8": np.array([45, 10], dtype=np.int8),
                "POLNO": np.array([BIG, 7], dtype=np.int64),
                "U16": np.array([65535, 1], dtype=np.uint16),
                "F32": np.array([0.1, 0.5], dtype=np.float32),
                "CODE": ["ab", "c"],
                "V(1)": [1, 2],
                "V(2)": [3, 4],
            }
        )
    )


class Model(Uju):
    @property
    def polno(self) -> int:
        return self.policy_field("POLNO", default=0)

    @property
    def both(self) -> float:
        return self.policy_field("F", default=0) + self.policy_field("G", default=0)

    @property
    def age3(self) -> float:
        return self.policy_field("AG8", default=0) * 3


def _model(row: int = 0) -> Model:
    model = Model()
    model._set_policies(_policies())
    model.policy_id = row
    return model


def test_text_cells_and_text_reads_and_defaults_stay() -> None:
    row = _policies()[0]
    assert policy_value(row, "CODE", "") == "AB"
    # 기본값이 문자면 레코드의 값을 그대로 반환합니다. 커널의 문자 코드도 `str(값)` 의 코드입니다.
    assert type(policy_value(row, "AG8", "")) is np.int8
    assert policy_value(row, "MISSING", 0) == 0 and type(policy_value(row, "MISSING", 0)) is int
    assert policy_value(row, "MISSING", None) is None


def test_the_python_path_matches_the_kernel_arithmetic() -> None:
    model = _model()
    assert model.both == 2.0  # numpy 의 bool 이면 논리합이라 1 입니다
    assert model.age3 == 135.0


def test_an_int_property_still_returns_int64() -> None:
    model = _model()
    assert type(model.polno) is np.int64
    # 2^53 을 넘는 값은 float64 를 거쳐 커널과 같은 값이 됩니다(`[warning]` 로 알립니다).
    assert model.polno == np.int64(np.float64(BIG))
    assert _model(1).polno == 7 and type(_model(1).polno) is np.int64


def _write(path, *, statistics: bool = True) -> None:
    table = pa.table(
        {
            "F": pa.array([True, False]),
            "AG8": pa.array([45, 10], pa.int8()),
            "POLNO": pa.array([BIG, 7], pa.int64()),
            "SMALL": pa.array([1, 2], pa.int64()),
            "U32": pa.array([1, 2], pa.uint32()),
            "F32": pa.array([0.5, 1.5], pa.float32()),
            "X(1)": pa.array([1, 2], pa.int16()),
            "X(2)": pa.array([1, 2], pa.int16()),
            "UNREAD": pa.array([True, True]),
            "CODE": pa.array(["a", "b"]),
        }
    )
    parquet.write_table(table, path, write_statistics=statistics)


def _notes(path) -> list[NumericNote]:
    fields = PolicyFields({"": dict.fromkeys(("F", "AG8", "POLNO", "SMALL", "U32", "F32", "X(1)", "CODE"), ())})
    return list(numeric_notes(path, parquet.read_schema(path), fields))


def test_preflight_flags_wide_integers_and_notes_narrow_dtypes(tmp_path) -> None:
    path = tmp_path / "P.parquet"
    _write(path)
    warning, info = _notes(path)
    assert warning.fields == {"POLNO": "int64"} and warning.max_abs == BIG
    assert "2^53" in warning.message and "store it as a string field" in warning.message
    assert info.max_abs is None
    assert info.fields == {"AG8": "int8", "F": "bool", "F32": "float", "U32": "uint32", "X": "int16"}
    assert "as float64 (True + True = 2" in info.message
    assert "UNREAD" not in info.message


def test_preflight_reads_the_column_when_statistics_are_missing(tmp_path) -> None:
    path = tmp_path / "P.parquet"
    _write(path, statistics=False)
    assert [note.fields for note in _notes(path) if note.max_abs is not None] == [{"POLNO": "int64"}]


def test_check_and_preflight_print_the_notes(tmp_path, capsys) -> None:
    path = tmp_path / "P.parquet"
    _write(path)
    fields = PolicyFields({"": {"POLNO": ("polno",), "F": ("both",), "CODE": ("C",)}})
    assert fields.readers_of("polno") == ("polno",)
    gate.report_policy_fields([path], fields)
    captured = capsys.readouterr()
    err = captured.out + captured.err
    assert "[warning] Field POLNO (int64) of policy file P.parquet" in err
    assert "[info] 1 numeric fields of policy file P.parquet are not float64 or int64: F(bool)" in err
