"""계약 사이의 재사용에 쓰는 컬럼을 계약 파일마다 다시 정하는지 확인합니다.

한 실행이 상품이 다른 계약 파일을 이어서 계산하고, 파일마다 컬럼이 다를 수 있습니다. 재사용할지는 정의가 읽는 컬럼
(`uju.carry.carry_columns`)의 값이 앞 계약과 같은지로 정합니다. 첫 파일의 컬럼을 계속 쓰면, 둘째 파일에만 있는 `X` 가
다른 계약 사이에도 값을 재사용합니다. 읽는 컬럼은 상품마다 다르므로 상품이 바뀌어도 다시 정합니다.
"""

from __future__ import annotations

from enum import StrEnum

import pandas as pd
import pytest

from uju import ModelSpec, case
from uju.core import Uju


class _Carried(Uju):
    """계약 사이에 재사용하는 정의가 `SEX` 와, 있으면 `X` 를 읽는 모델입니다."""

    uju_spec = ModelSpec(carry_across_policies=("rate",))

    @property
    def rate(self) -> float:
        return self.policy_field("SEX") * 1000.0 + self.policy_field("X", default=0.0)


class Product(StrEnum):
    A = "A"
    B = "B"


class _ByProduct(Uju):
    """재사용하는 정의가 상품 A 에서는 `SEX` 를, 상품 B 에서는 `SEX` 와 `X` 를 읽습니다.

    상품은 계약 파일의 이름이 정합니다.
    """

    uju_spec = ModelSpec(
        products=Product,
        product_files={"FILE_A": Product.A, "FILE_B": Product.B},
        carry_across_policies=("rate",),
    )

    @case(Product.A)
    @property
    def rate(self) -> float:
        return self.policy_field("SEX") * 1000.0

    @case(Product.B)
    @property
    def rate(self) -> float:
        return self.policy_field("SEX") * 1000.0 + self.policy_field("X")


@pytest.fixture
def files(tmp_path):
    """`X` 가 없는 파일과, `X` 만 다른 계약이 셋 있는 파일입니다.

    첫 파일에도 계약이 둘이므로 첫 파일을 계산하면서 컬럼을 한 번 정합니다. 첫 파일의 마지막 계약과 둘째 파일의 첫
    계약은 `SEX` 가 같습니다.
    """
    narrow = tmp_path / "narrow.parquet"
    wide = tmp_path / "wide.parquet"
    pd.DataFrame({"SEX": [2, 1]}).to_parquet(narrow, index=False)
    pd.DataFrame({"SEX": [1, 1, 1], "X": [5.0, 7.0, 9.0]}).to_parquet(wide, index=False)
    return narrow, wide


def _rates(model: Uju) -> list[float]:
    values = []
    for policy_id in range(len(model._get_policies())):
        model.policy_id = policy_id
        values.append(model.rate)
    return values


def test_key_follows_the_policy_table_after_a_file_switch(files) -> None:
    """둘째 파일에만 있는 컬럼도 비교합니다."""
    narrow, wide = files
    model = _Carried(valuation_year=2025, valuation_month=12, policy_filepath=str(narrow))
    assert model._carry_columns("rate") == ("SEX",)

    model._set_policy_filepath(str(wide))

    assert model._carry_columns("rate") == ("SEX", "X")


def test_neighbours_differing_only_in_a_new_column_are_not_carried(files) -> None:
    """`X` 만 다른 다음 계약은 앞 계약의 값을 재사용하지 않습니다."""
    narrow, wide = files
    model = _Carried(valuation_year=2025, valuation_month=12, policy_filepath=str(narrow))
    assert _rates(model) == [2000.0, 1000.0]

    model._set_policy_filepath(str(wide))

    assert _rates(model) == [1005.0, 1007.0, 1009.0]


def test_a_new_instance_does_not_inherit_another_tables_key(files) -> None:
    """같은 프로세스의 다른 인스턴스는 자기 계약 파일의 컬럼을 씁니다."""
    narrow, wide = files
    first = _Carried(valuation_year=2025, valuation_month=12, policy_filepath=str(narrow))
    assert _rates(first) == [2000.0, 1000.0]

    second = _Carried(valuation_year=2025, valuation_month=12, policy_filepath=str(wide))

    assert _rates(second) == [1005.0, 1007.0, 1009.0]


def test_key_follows_the_product_of_the_policy_file(tmp_path) -> None:
    """파일의 컬럼이 같아도 상품이 바뀌면 그 상품이 읽는 컬럼으로 다시 정합니다."""
    file_a = tmp_path / "FILE_A.parquet"
    file_b = tmp_path / "FILE_B.parquet"
    pd.DataFrame({"SEX": [2, 1], "X": [0.0, 0.0]}).to_parquet(file_a, index=False)
    pd.DataFrame({"SEX": [1, 1, 1], "X": [5.0, 7.0, 9.0]}).to_parquet(file_b, index=False)
    model = _ByProduct(valuation_year=2025, valuation_month=12, policy_filepath=str(file_a))
    assert _rates(model) == [2000.0, 1000.0]

    model._set_policy_filepath(str(file_b))

    assert model.product == Product.B
    assert _rates(model) == [1005.0, 1007.0, 1009.0]
