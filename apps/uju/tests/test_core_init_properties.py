from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from uju.core import Uju


class MiniModel(Uju):
    @property
    def p(self) -> int:
        return int(self.policy["X"])

    @property
    def use_val_year(self) -> int:
        return int(self.valuation_year)

    @property
    def use_table(self) -> int:
        return int(self.table_lookup("tbl", 2, "VAL"))


def _write_parquet(tmp_path: Path, name: str, df: pd.DataFrame) -> str:
    path = tmp_path / f"{name}.parquet"
    df.to_parquet(path)
    return str(path)


def test_valuation_month_validation() -> None:
    m = MiniModel(valuation_year=2025)

    with pytest.raises(ValueError):
        m.valuation_month = 0

    with pytest.raises(ValueError):
        m.valuation_month = 13

    with pytest.raises(ValueError):
        m.valuation_month = True  # type: ignore[assignment]

    m.valuation_month = 12
    assert m.valuation_month == 12


def test_valuation_year_validation_and_cache_invalidation() -> None:
    m = MiniModel(valuation_year=2024, valuation_month=2)

    assert m.use_val_year == 2024
    assert "use_val_year" in m.__dict__

    with pytest.raises(ValueError):
        m.valuation_year = 0

    with pytest.raises(ValueError):
        m.valuation_year = True  # type: ignore[assignment]

    m.valuation_year = 2023
    assert "use_val_year" not in m.__dict__
    assert m.use_val_year == 2023


def test_projection_months_setter_validation() -> None:
    m = MiniModel()

    with pytest.raises(ValueError):
        m.projection_months = 0

    with pytest.raises(ValueError):
        m.projection_months = -1

    with pytest.raises(ValueError):
        m.projection_months = False  # type: ignore[assignment]

    m.projection_months = 1
    assert m.projection_months == 1


def test_policy_filepath_loads_policies(tmp_path) -> None:
    fp = _write_parquet(tmp_path, "policies", pd.DataFrame({"X": [10, 20]}))

    m = MiniModel(policy_filepath=fp)

    assert m._get_policies() is not None
    assert len(m._get_policies()) == 2


def test_policy_filepath_change_reloads_and_clears_policy_dependent_caches(tmp_path) -> None:
    fp1 = _write_parquet(tmp_path, "pol1", pd.DataFrame({"X": [10, 20]}))
    fp2 = _write_parquet(tmp_path, "pol2", pd.DataFrame({"X": [30, 40]}))

    m = MiniModel(policy_filepath=fp1)

    assert m.p == 10
    assert "p" in m.__dict__

    m._set_policy_filepath(fp2)

    assert "p" not in m.__dict__
    assert m.p == 30


def test_set_policies_clears_policy_dependent_caches() -> None:
    m = MiniModel()

    m._set_policies(np.array([(10,), (20,)], dtype=[("X", "i4")]))
    assert m.p == 10
    assert "p" in m.__dict__

    m._set_policies(np.array([(30,), (40,)], dtype=[("X", "i4")]))
    assert "p" not in m.__dict__
    assert m.p == 30


def test_table_dirs_change_clears_attributes_that_read_tables(tmp_path) -> None:
    """표 폴더를 바꾸면 표를 읽은 속성의 캐시를 지웁니다. 다음에는 새 폴더의 표를 읽습니다."""
    first = tmp_path / "first"
    second = tmp_path / "second"
    first.mkdir()
    second.mkdir()
    pd.DataFrame({"KEY": [1, 2], "VAL": [100, 200]}).set_index("KEY").to_parquet(first / "tbl.parquet")
    pd.DataFrame({"KEY": [1, 2], "VAL": [300, 400]}).set_index("KEY").to_parquet(second / "tbl.parquet")

    m = MiniModel(table_dirs=[first])

    assert m.use_table == 200
    assert "use_table" in m.__dict__

    m.table_dirs = [second]

    assert "use_table" not in m.__dict__
    assert m.use_table == 400
