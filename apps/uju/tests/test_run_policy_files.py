"""계약 파일이 여럿인 실행을 확인합니다. 파일마다 상품, 이름, 컬럼이 다를 수 있습니다.

`uju run` 을 별도 프로세스로 실행합니다(`modelfolder.py`).
"""

from __future__ import annotations

import pandas as pd
import pytest
from modelfolder import write_work_folder

pytestmark = pytest.mark.slow

SEEDS = {"SEED": [0.5, 100.5, 7.25]}


# =============================================================================
# 파일마다 다른 상품
# =============================================================================

PRODUCTS_MODEL = '''"""계약 파일의 이름이 상품을 정하는 모델입니다. 상품 A 의 요율은 1, 상품 B 의 요율은 2 입니다."""
from enum import StrEnum

from uju import ModelSpec, Uju, case


class Product(StrEnum):
    A = "A"
    B = "B"


class Model(Uju):
    uju_spec = ModelSpec(products=Product, product_files={"FILE_A": Product.A, "file_b": Product.B})

    @case(Product.A)
    def rate(self, t: int) -> float:
        return 1.0

    @case(Product.B)
    def rate(self, t: int) -> float:
        return 2.0

    @property
    def seed(self) -> float:
        return self.policy_field("SEED", default=0.0)

    def out(self, t: int) -> float:
        return self.seed + self.rate(t)
'''


def test_each_file_runs_on_the_engine_of_its_product(tmp_path) -> None:
    """파일 이름의 대소문자는 구별하지 않습니다."""
    folder = write_work_folder(
        tmp_path,
        PRODUCTS_MODEL,
        vars={"out": [0]},
        policies={"FILE_A": SEEDS, "File_B": SEEDS},
        products=["a", "b"],
    )
    folder.uju("run")
    assert folder.output("by_policy", "FILE_A")["out"].tolist() == [1.5, 101.5, 8.25]
    assert folder.output("by_policy", "File_B")["out"].tolist() == [2.5, 102.5, 9.25]


def test_a_product_outside_the_build_stops_before_the_run(tmp_path) -> None:
    """빌드하지 않은 상품의 파일이나 상품을 알 수 없는 파일이 있으면 계산하지 않고 중단합니다."""
    folder = write_work_folder(
        tmp_path,
        PRODUCTS_MODEL,
        vars={"out": [0]},
        policies={"FILE_A": SEEDS, "FILE_B": SEEDS, "OTHER": SEEDS},
        products=["a"],
    )
    folder.uju("build")
    err = folder.uju("run", "--build-dir", str(folder.root / "build"), code=1).stderr
    assert "[error] 1 policy files are product B, but the build has only A" in err
    assert "add B to [build] products" in err
    assert "[error] The product of 1 policy files is unknown" in err and "OTHER.parquet" in err
    assert not (folder.root / "out").exists()


# =============================================================================
# 파일의 이름을 읽는 모델
# =============================================================================

STEM_MODEL = '''"""계약 파일의 이름으로 표를 찾고, 이름을 비교하는 모델입니다."""
from enum import StrEnum

from uju import ModelSpec, Uju


class Product(StrEnum):
    A = "A"


class Model(Uju):
    uju_spec = ModelSpec(products=Product, product_files={"FILE_A": Product.A, "FILE_A2": Product.A})

    @property
    def file_name(self) -> str:
        return self.policy_file_stem

    @property
    def file_rate(self) -> float:
        return self.table_lookup("RATES", self.file_name + "_X", "RATE")

    @property
    def is_second(self) -> float:
        if self.file_name == "FILE_A2":
            return 1.0
        return 0.0

    @property
    def seed(self) -> float:
        return self.policy_field("SEED", default=0.0)

    def out(self, t: int) -> float:
        return self.seed + self.file_rate + 1000.0 * self.is_second
'''


def test_files_of_one_product_read_their_own_names(tmp_path) -> None:
    """상품이 같은 두 파일은 엔진이 같지만 `policy_file_stem` 은 다릅니다. 값은 대문자로 바꾼 이름입니다."""
    rates = pd.DataFrame({"KEY": ["FILE_A_X", "FILE_A2_X"], "RATE": [1.0, 2.0]})
    folder = write_work_folder(
        tmp_path,
        STEM_MODEL,
        vars={"out": [0]},
        policies={"File_A": SEEDS, "FILE_A2": SEEDS},
        tables={"RATES": rates.set_index("KEY")},
        products=["a"],
    )
    folder.uju("run")
    assert folder.output("by_policy", "File_A")["out"].tolist() == [1.5, 101.5, 8.25]
    assert folder.output("by_policy", "FILE_A2")["out"].tolist() == [1002.5, 1102.5, 1009.25]


# =============================================================================
# 파일마다 다른 컬럼
# =============================================================================

COLUMNS_MODEL = '''"""재사용을 선언한 배열이, 계약 파일에 따라 없을 수도 있는 컬럼 `X` 를 읽는 모델입니다."""
from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, return_value


class Model(Uju):
    uju_spec = ModelSpec(carry_across_policies=("fund",))

    @property
    def fund(self) -> Annotated[Array[float], Shape(2)]:
        out = return_value()
        out[0] = self.policy_field("SEX") * 1000.0 + self.policy_field("X", default=0.0)
        return out

    def out(self, t: int) -> float:
        return at(self.fund, 0) + t
'''


def test_files_with_different_columns(tmp_path) -> None:
    """앞 파일에 없던 컬럼 `X` 만 다른 계약도 저마다 다시 계산합니다."""
    folder = write_work_folder(
        tmp_path,
        COLUMNS_MODEL,
        vars={"out": [0]},
        policies={
            "A": {"SEX": [2, 1]},
            "B": {"SEX": [1, 1, 1], "X": [5.0, 7.0, 9.0]},
            "C": {"SEX": [1, 1, 1], "X": [5.0, 5.0, 6.0], "AGE": [30, 31, 32]},
        },
    )
    folder.uju("run")
    assert folder.output("by_policy", "A")["out"].tolist() == [2000.0, 1000.0]
    assert folder.output("by_policy", "B")["out"].tolist() == [1005.0, 1007.0, 1009.0]
    assert folder.output("by_policy", "C")["out"].tolist() == [1005.0, 1005.0, 1006.0]
