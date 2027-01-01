"""계약 파일을 바꾸면 계약에 의존하는 캐시를 모두 지우는지 확인합니다(`Uju._set_policy_filepath`).

`main.py` 는 계약 파일마다 `policy_id` 를 0 부터 다시 정합니다. 앞 파일도 0 에서 끝났으면 `policy_id` 의 값이 같으므로
그 setter 는 캐시를 지우지 않습니다. `policy_id` 를 바꿀 때는 `test_core_clear_dependent_caches.py` 가 확인합니다.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from uju.core import Uju


class FileModel(Uju):
    """계약 파일에서 `X` 를 읽는 모델입니다."""

    @property
    def p(self) -> int:
        return int(self.policy["X"])

    @property
    def q(self) -> int:
        return self.p + 1

    def tm(self, t: int) -> int:
        """경과 월입니다."""
        return self.p + t


@pytest.fixture
def policy_files(tmp_path):
    """계약이 하나씩 있는 파일 둘입니다. `policy_id` 는 둘 다 0 입니다."""
    paths = []
    for value in (10, 20):
        path = tmp_path / f"policy_{value}.parquet"
        pd.DataFrame({"X": [value]}).to_parquet(path, index=False)
        paths.append(path)
    return paths


def test_policy_file_switch_clears_time_method_cache(policy_files) -> None:
    """파일을 바꾸면 시간 메서드가 새 계약의 값을 반환합니다. `policy_id` 는 두 파일에서 모두 0 입니다."""
    first, second = policy_files
    model = FileModel(valuation_year=2025, valuation_month=12, policy_filepath=str(first))

    assert model.tm(0) == 10
    assert model.q == 11
    assert model.policy_id == 0

    model._set_policy_filepath(str(second))

    assert model.policy_id == 0, "파일이 하나씩이라 policy_id 는 그대로여야 합니다"
    assert model.tm(0) == 20, "시간 메서드가 앞 계약의 값을 물고 있습니다"
    assert model.q == 21, "프로퍼티가 앞 계약의 값을 물고 있습니다"


def test_policy_file_switch_empties_cache_in_place(policy_files) -> None:
    """캐시 dict 를 새로 만들지 않고 비웁니다. 이미 꺼낸 바운드 메서드는 처음의 dict 를 계속 읽습니다."""
    first, second = policy_files
    model = FileModel(valuation_year=2025, valuation_month=12, policy_filepath=str(first))

    model.tm(0)
    assert model.__dict__.get("_cache_tm") == {0: 10}

    model._set_policy_filepath(str(second))

    # dict 를 지우지 않고 비웁니다.
    assert model.__dict__.get("_cache_tm") == {}


def test_switching_back_returns_the_first_value(policy_files) -> None:
    """첫 파일로 되돌리면 첫 계약의 값을 다시 반환합니다."""
    first, second = policy_files
    model = FileModel(valuation_year=2025, valuation_month=12, policy_filepath=str(first))

    forward = [model.tm(3)]
    model._set_policy_filepath(str(second))
    forward.append(model.tm(3))
    model._set_policy_filepath(str(first))
    forward.append(model.tm(3))

    assert forward == [13, 23, 13]


def test_same_filepath_keeps_the_cache(policy_files) -> None:
    """같은 파일을 다시 정하면 캐시를 지우지 않습니다."""
    first, _ = policy_files
    model = FileModel(valuation_year=2025, valuation_month=12, policy_filepath=str(first))

    model.tm(0)
    cache = model.__dict__.get("_cache_tm")
    model._set_policy_filepath(str(first))

    assert model.__dict__.get("_cache_tm") is cache
    assert cache == {0: 10}


def test_multi_policy_file_switch_resets_policy_id(policy_files, tmp_path) -> None:
    """앞 파일이 뒤쪽 계약에서 끝나도 새 파일은 0 번 계약부터 읽습니다.

    새 파일에 계약이 더 적으면 앞 파일의 `policy_id` 로 읽을 행이 없습니다.
    """
    pair = tmp_path / "pair.parquet"
    pd.DataFrame({"X": [70, 80]}).to_parquet(pair, index=False)

    model = FileModel(valuation_year=2025, valuation_month=12, policy_filepath=str(pair))
    model.policy_id = 1
    assert model.tm(0) == 80

    model._set_policy_filepath(str(policy_files[0]))  # 계약이 하나인 파일입니다

    assert model.policy_id == 0
    assert model.tm(0) == 10
    assert len(np.asarray(model._get_policies())) == 1
