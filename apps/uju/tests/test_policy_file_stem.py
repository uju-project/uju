"""계약 파일의 이름 `self.policy_file_stem` 이 파이썬 경로와 C 엔진에서 같고, 읽는 정의가 계약에 의존하는지 확인합니다.

계약 파일의 이름으로 표를 고르는 모델이 씁니다.

- 값은 확장자를 뺀 이름을 대문자로 바꾼 문자입니다. 계약 파일이 없으면 `ValueError` 입니다.
- 커널은 문자 필드 `_RUN_POLICY_FILE_STEM` 으로 받습니다. 생성한 실행기가 계약마다 채웁니다.
- 파일이 바뀌면 다시 계산합니다. 계약 사이에 이어 쓰는 값도 파일이 바뀌면 다시 계산합니다.
- 커널 안에서 문자로 비교하고 이을 수 있습니다.

실행의 결과는 `test_run_policy_files.py` 가 확인합니다.
"""

from __future__ import annotations

import pandas as pd
import pytest

from uju import return_value
from uju.analysis.analyzer import ModelAnalyzer
from uju.core import Uju
from uju.schema import Record
from uju.spec import ModelSpec


class Model(Uju):
    @property
    def file_name(self) -> str:
        return self.policy_file_stem

    @property
    def is_second(self) -> float:
        if self.file_name == "SECOND":
            return 1.0
        return 0.0

    @property
    def premium(self) -> float:
        return self.policy_field("PREMIUM", default=100.0)

    def out(self, t: int) -> float:
        return self.premium + 1000.0 * self.is_second + t


class CarryRecord(Record):
    FLAG: float


class _Carried(Uju):
    """`KEY` 가 같으면 계약 사이에 이어 쓰는 Record 입니다. 값이 파일의 이름에 따라 다릅니다."""

    uju_spec = ModelSpec(carry_across_policies=("carried",))

    @property
    def key(self) -> float:
        return self.policy_field("KEY", default=0.0)

    @property
    def carried(self) -> CarryRecord:
        rec = return_value(CarryRecord)
        rec.FLAG = self.key + (1.0 if self.policy_file_stem == "SECOND" else 0.0)
        return rec


def _policies(folder, stem: str, column: str = "PREMIUM", values=(1.0, 2.0)):
    path = folder / f"{stem}.parquet"
    pd.DataFrame({column: list(values)}).to_parquet(path, index=False)
    return path


def test_the_value_is_the_upper_cased_stem(tmp_path) -> None:
    model = Model(policy_filepath=_policies(tmp_path, "first.Part"))
    assert model.policy_file_stem == "FIRST.PART"
    assert model.file_name == "FIRST.PART"


def test_without_a_policy_file_it_stops() -> None:
    with pytest.raises(ValueError, match="policy_file_stem"):
        Model().policy_file_stem


def test_changing_the_file_recomputes_the_readers(tmp_path) -> None:
    model = Model(projection_months=2, policy_filepath=_policies(tmp_path, "FIRST"))
    assert (model.file_name, model.is_second, model.out(0)) == ("FIRST", 0.0, 1.0)
    model._set_policy_filepath(_policies(tmp_path, "Second"))
    assert (model.file_name, model.is_second, model.out(0)) == ("SECOND", 1.0, 1001.0)


def test_carrying_across_policies_stops_at_a_file_boundary(tmp_path) -> None:
    """`KEY` 가 같아도 파일이 바뀌면 이어 쓰지 않습니다."""
    model = _Carried(policy_filepath=_policies(tmp_path, "FIRST", "KEY", (5.0, 5.0, 5.0)))
    # 키는 계약을 바꿀 때 적으므로 셋째 계약부터 나릅니다.
    for policy_id in (0, 1):
        model.policy_id = policy_id
        assert model.carried.FLAG == 5.0
    model.policy_id = 2
    assert "carried" in model.__dict__  # 같은 파일 안에서는 나릅니다
    model._set_policy_filepath(_policies(tmp_path, "SECOND", "KEY", (5.0,)))
    assert "carried" not in model.__dict__
    assert model.carried.FLAG == 6.0


def test_readers_are_policy_dependent() -> None:
    analyzer = ModelAnalyzer(Model)
    for name in ("file_name", "is_second", "out"):
        assert analyzer.attributes[name].is_policy_dependent is True, name
    assert "policy_file_stem" in analyzer.attributes["file_name"].state_reads
    # `file_name` 을 거쳐 읽습니다.
    assert "policy_file_stem" not in analyzer.attributes["is_second"].state_reads
