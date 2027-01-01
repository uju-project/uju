"""계약의 키가 이전 계약과 같으면 값을 다시 계산하지 않고 쓰는지 확인합니다.

요율표를 읽는 속성은 계약의 필드 몇 개(상품, 성별, 가입나이)에만 의존합니다. 그 필드가 같으면 값도 같습니다. 바로 앞의
계약과만 비교하므로, 계약이 정렬되어 있지 않으면 다시 계산하는 횟수가 늘 뿐 값은 같습니다.
"""

from __future__ import annotations

import numpy as np
import pytest

from uju import ModelSpec
from uju.core import Uju


class RateModel(Uju):
    """`sex` 와 `age` 에만 의존하는 요율 속성이 있는 모델입니다."""

    uju_spec = ModelSpec(carry_across_policies=("rate",))

    #: `rate` 를 계산한 횟수입니다.
    _calls = 0

    @property
    def sex(self) -> int:
        return int(self.policy["SEX"])

    @property
    def age(self) -> int:
        return int(self.policy["AGE"])

    @property
    def face_amount(self) -> int:
        return int(self.policy["FACE_AMOUNT"])

    @property
    def rate(self) -> float:
        type(self)._calls += 1
        return self.sex * 1000.0 + self.age

    @property
    def premium(self) -> float:
        """`rate` 를 읽는 속성입니다. 계약마다 다시 계산해야 합니다."""
        return self.rate * self.face_amount


class SlotModel(Uju):
    """계약에 의존하지만 계약의 필드는 읽지 않는 속성이 있는 모델입니다.

    다른 모델을 상속하면 정적 분석기가 상위 클래스의 결과를 쓰므로 `Uju` 를 직접 상속합니다.
    """

    uju_spec = ModelSpec(carry_across_policies=("slot",))
    _slot_calls = 0

    @property
    def slot(self) -> float:
        type(self)._slot_calls += 1
        return self.policy_id * 10.0


class PlainModel(Uju):
    """재사용을 선언하지 않은 모델입니다. 계약마다 다시 계산합니다."""

    _plain_calls = 0

    @property
    def rate(self) -> float:
        type(self)._plain_calls += 1
        return int(self.policy["SEX"]) * 1000.0 + int(self.policy["AGE"])


DTYPE = [("SEX", "i4"), ("AGE", "i4"), ("FACE_AMOUNT", "i4")]


def build(rows):
    model = RateModel(valuation_year=2025, valuation_month=12)
    model._set_policies(np.array(rows, dtype=[("SEX", "i4"), ("AGE", "i4"), ("FACE_AMOUNT", "i4")]))
    RateModel._calls = 0
    return model


def test_key_columns_come_from_the_dependency_graph() -> None:
    """모델은 이어 쓸 속성의 이름만 선언합니다. 키가 되는 필드는 의존 그래프로 정합니다."""
    model = build([(1, 30, 100)])
    assert model._carry_columns("rate") == ("AGE", "SEX")
    assert "FACE_AMOUNT" not in model._carry_columns("rate")


def test_same_key_reuses_the_value() -> None:
    """바로 앞의 계약과 키가 같으면 다시 계산하지 않습니다."""
    model = build([(1, 30, 100), (1, 30, 999)])  # FACE_AMOUNT 만 다릅니다

    model.policy_id = 0
    assert model.rate == 1030.0
    model.policy_id = 1
    assert model.rate == 1030.0

    assert RateModel._calls == 1, "키가 같은데 다시 계산했습니다"


def test_only_the_policy_right_before_is_carried() -> None:
    """키가 같으면 값이 캐시에 남고, 다르면 지워집니다."""
    model = build([(1, 30, 100), (1, 30, 999), (2, 30, 100)])

    model.policy_id = 0
    assert model.rate == 1030.0
    model.policy_id = 1  # 키가 같습니다.
    assert "rate" in model.__dict__
    model.policy_id = 2  # 키가 다릅니다.
    assert "rate" not in model.__dict__
    assert model.rate == 2030.0


def test_a_policy_id_out_of_range_clears_the_cache() -> None:
    """표를 벗어난 `policy_id` 에서는 앞 계약의 값이 나오지 않고, 읽을 때 오류가 납니다."""
    model = build([(1, 30, 100)])
    assert model.rate == 1030.0
    model.policy_id = 5
    with pytest.raises(IndexError):
        _ = model.rate


def test_changing_a_run_value_forgets_the_keys() -> None:
    """실행 값이 바뀌면 다음 계약은 이어 쓰지 않습니다."""
    model = build([(1, 30, 100), (1, 30, 999), (1, 30, 5)])
    model.policy_id = 1
    model.run_params = {"anything": 1}
    assert model.rate == 1030.0
    model.policy_id = 2
    assert "rate" not in model.__dict__


def test_downstream_still_follows_the_new_contract() -> None:
    """이어 쓴 값을 읽는 속성은 새 계약으로 다시 계산합니다."""
    model = build([(1, 30, 100), (1, 30, 999)])

    model.policy_id = 0
    assert model.premium == 1030.0 * 100
    model.policy_id = 1
    assert model.premium == 1030.0 * 999
    assert RateModel._calls == 1


def test_key_change_recomputes() -> None:
    """키가 다르면 다시 계산합니다."""
    model = build([(1, 30, 100), (2, 30, 100), (1, 31, 100)])

    values = []
    for pid in (0, 1, 2):
        model.policy_id = pid
        values.append(model.rate)

    assert values == [1030.0, 2030.0, 1031.0]
    assert RateModel._calls == 3


def test_only_the_previous_contract_is_held() -> None:
    """바로 앞의 계약과만 비교합니다. 사이에 다른 키의 계약이 있으면 다시 계산합니다."""
    model = build([(1, 30, 100), (2, 40, 100), (1, 30, 100)])

    for pid in (0, 1, 2):
        model.policy_id = pid
        model.rate

    assert RateModel._calls == 3, "두 계약 전의 값을 다시 썼습니다"


def test_unsorted_input_is_still_correct() -> None:
    """계약이 정렬되어 있지 않아도 값은 같습니다."""
    rows = [(1, 30, 100), (2, 40, 100), (1, 30, 100), (2, 40, 100)]
    model = build(rows)

    unsorted_values = []
    for pid in range(len(rows)):
        model.policy_id = pid
        unsorted_values.append(model.rate)

    model_off = build(rows)
    model_off._carry_across_policies = False
    plain = []
    for pid in range(len(rows)):
        model_off.policy_id = pid
        plain.append(model_off.rate)

    assert unsorted_values == plain


def test_switch_off_disables_reuse() -> None:
    """스위치를 끄면 계약마다 다시 계산합니다."""
    model = build([(1, 30, 100), (1, 30, 999)])
    model._carry_across_policies = False

    model.policy_id = 0
    model.rate
    model.policy_id = 1
    model.rate

    assert RateModel._calls == 2


def test_empty_key_never_carries() -> None:
    """계약에 의존하는데 키가 비어 있으면 재사용하지 않습니다.

    `policy_id` 만 읽는 속성이 그렇습니다. 값은 계약마다 다르지만 읽는 필드가 없어 키가 `()` 이고, 모든 계약에서
    같습니다.
    """

    model = SlotModel(valuation_year=2025, valuation_month=12)
    model._set_policies(np.array([(1, 30, 100), (1, 30, 100)], dtype=DTYPE))
    SlotModel._slot_calls = 0
    assert model._carry_columns("slot") == (), "계약 컬럼에 닿지 않습니다"

    model.policy_id = 0
    assert model.slot == 0.0
    model.policy_id = 1
    assert model.slot == 10.0, "빈 키로 앞 계약 값을 날랐습니다"

    assert SlotModel._slot_calls == 2


class SlotWithColumnModel(Uju):
    """계약의 필드와 `policy_id` 를 함께 읽는 속성입니다. 키가 비어 있지 않습니다."""

    uju_spec = ModelSpec(carry_across_policies=("fund",))

    @property
    def sex(self) -> int:
        return int(self.policy["SEX"])

    @property
    def fund(self) -> float:
        return self.sex * 1000.0 + self.policy_id


def test_policy_id_read_in_the_closure_never_carries() -> None:
    """계산에 `policy_id` 가 쓰이면 키가 같아도 재사용하지 않습니다. 값이 계약 번호에 따라 다릅니다."""
    model = SlotWithColumnModel(valuation_year=2025, valuation_month=12)
    model._set_policies(np.array([(1, 30, 100), (1, 30, 100)], dtype=DTYPE))
    assert model._carry_columns("fund") == ()

    model.policy_id = 0
    assert model.fund == 1000.0
    model.policy_id = 1
    assert model.fund == 1001.0, "칸 키가 같다고 앞 계약 번호의 값을 날랐습니다"


def test_model_without_declaration_is_untouched() -> None:
    """선언하지 않은 모델은 계약마다 다시 계산합니다."""

    model = PlainModel(valuation_year=2025, valuation_month=12)
    model._set_policies(np.array([(1, 30, 100), (1, 30, 999)], dtype=DTYPE))
    PlainModel._plain_calls = 0

    model.policy_id = 0
    model.rate
    model.policy_id = 1
    model.rate

    assert PlainModel._plain_calls == 2


# =============================================================================
# 도우미로 읽는 필드
# =============================================================================
#: 도우미에 필드 이름을 문자열로 넘기면, 프로퍼티의 이름으로는 읽는 필드를 알 수 없습니다.


class Shims:
    """모델이 함께 상속하는 도우미 클래스입니다.

    분석기는 `Uju` 를 상속하지 않은 클래스의 메서드만 도우미로 봅니다. 그래서 `Uju` 를 상속하지 않습니다.
    """

    def read_point(self, name: str):
        """필드 이름을 인자로 받는 읽기 함수입니다.

        모델 코드에 흔한 대로 `self.policy` 를 지역 변수로 받고, `NAME(i)` 의 첨자로 배열 필드의 원소를 읽습니다.
        분석기는 이 변수를 따라가야 합니다.
        """
        record = self.policy
        names = record.dtype.names or ()
        if name in names:
            return record[name]
        head, _, index = name[:-1].partition("(")
        if name.endswith(")") and index.lstrip("-").isdigit() and head in names:
            return record[head][int(index)]
        return record[name]


class ShimModel(Shims, Uju):
    """필드 이름을 인자로 받는 도우미로 계약을 읽는 모델입니다."""

    uju_spec = ModelSpec(carry_across_policies=("loaded", "by_prefix", "opaque"))
    _loaded_calls = 0

    @property
    def loaded(self) -> float:
        """속성의 이름과 다른 필드(`FACE_AMOUNT`)를 읽습니다."""
        type(self)._loaded_calls += 1
        return float(self.read_point("FACE_AMOUNT"))

    @property
    def by_prefix(self) -> float:
        """필드 이름을 실행 중에 만듭니다. 앞부분만 리터럴입니다."""
        return float(self.read_point("FUND" + str(1)))

    @property
    def opaque(self) -> float:
        """필드 이름에 리터럴이 없어 키를 만들 수 없습니다."""
        return float(self.read_point(self.chosen_column))

    @property
    def chosen_column(self) -> str:
        return "AGE"


SHIM_DTYPE = [("AGE", "i4"), ("FACE_AMOUNT", "i4"), ("FUND1", "f8")]


def build_shim(rows):
    model = ShimModel(valuation_year=2025, valuation_month=12)
    model._set_policies(np.array(rows, dtype=SHIM_DTYPE))
    ShimModel._loaded_calls = 0
    return model


def test_key_includes_columns_read_through_a_shim() -> None:
    """도우미에 문자열로 넘긴 필드가 키에 들어갑니다."""
    model = build_shim([(30, 100, 1.0)])
    assert "FACE_AMOUNT" in model._carry_columns("loaded")


def test_shim_read_recomputes_when_that_column_changes() -> None:
    """그 필드만 다른 계약이면 다시 계산합니다."""
    model = build_shim([(30, 100, 1.0), (30, 999, 1.0)])

    model.policy_id = 0
    assert model.loaded == 100.0
    model.policy_id = 1
    assert model.loaded == 999.0, "키가 놓친 칸으로 앞 계약 값을 날랐습니다"
    assert ShimModel._loaded_calls == 2


def test_dynamic_column_name_widens_the_key_by_its_prefix() -> None:
    """이름의 앞부분이 리터럴이면 그 글자로 시작하는 필드를 모두 키에 넣습니다."""
    model = build_shim([(30, 100, 1.0)])
    assert "FUND1" in model._carry_columns("by_prefix")


def test_unclosable_read_yields_no_key() -> None:
    """필드 이름에 리터럴이 없으면 키를 만들 수 없으므로 이어 쓰지 않습니다."""
    model = build_shim([(30, 100, 1.0), (31, 100, 1.0)])
    assert model._carry_columns("opaque") == ()

    model.policy_id = 0
    assert model.opaque == 30.0
    model.policy_id = 1
    assert model.opaque == 31.0, "닫히지 않은 키로 값을 날랐습니다"


class IndexedNameModel(Shims, Uju):
    """첨자를 이름에 붙여 읽는 모델입니다. `ALLOC(1)` 은 필드 `ALLOC` 입니다."""

    uju_spec = ModelSpec(carry_across_policies=("second_alloc",))
    _indexed_calls = 0

    @property
    def second_alloc(self) -> float:
        type(self)._indexed_calls += 1
        return float(self.read_point("ALLOC(1)"))


def test_indexed_literal_maps_to_the_grouped_column() -> None:
    """`ALLOC(1)` 은 배열 필드 `ALLOC` 를 읽는 것입니다.

    계약 표의 `NAME(i)` 컬럼들은 배열 필드 하나로 묶입니다(`uju.policyfields`).
    """
    model = IndexedNameModel(valuation_year=2025, valuation_month=12)
    model._set_policies(np.array([([1.0, 2.0],), ([1.0, 9.0],)], dtype=[("ALLOC", "f8", (2,))]))
    IndexedNameModel._indexed_calls = 0

    assert model._carry_columns("second_alloc") == ("ALLOC",)

    model.policy_id = 0
    assert model.second_alloc == 2.0
    model.policy_id = 1
    assert model.second_alloc == 9.0, "배열 필드의 값이 다른데 앞 계약의 값을 썼습니다"


class ArrayKeyModel(Uju):
    """키에 배열 필드가 들어가는 모델입니다."""

    uju_spec = ModelSpec(carry_across_policies=("alloc_sum",))
    _alloc_calls = 0

    @property
    def alloc_sum(self) -> float:
        type(self)._alloc_calls += 1
        return float(np.sum(self.policy["ALLOC"]))


def test_array_column_in_the_key_still_carries() -> None:
    """키에 배열 필드가 있어도 재사용합니다."""
    model = ArrayKeyModel(valuation_year=2025, valuation_month=12)
    model._set_policies(
        np.array(
            [([1.0, 2.0],), ([1.0, 2.0],), ([3.0, 4.0],)],
            dtype=[("ALLOC", "f8", (2,))],
        )
    )
    ArrayKeyModel._alloc_calls = 0

    assert model._carry_columns("alloc_sum") == ("ALLOC",)

    values = []
    for pid in (0, 1, 2):
        model.policy_id = pid
        values.append(model.alloc_sum)

    assert values == [3.0, 3.0, 7.0]
    assert ArrayKeyModel._alloc_calls == 2, "배열 키에서 적중이 사라졌습니다"
