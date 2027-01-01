"""계약의 배열 필드를 `self.policy_field(f"X({i})", default=…)` 로 읽습니다.

계약 파일의 컬럼 `X(1)`, `X(2)` 는 배열 필드 `X` 하나로 묶입니다. `uju.policyfields.policy_value` 가 이름의 첨자로 그
원소를 찾습니다.
"""

import numpy as np
import pytest

from uju.policyfields import policy_value

N_SLOT = 4


def _policy_row():
    """묶인 배열 필드(`V`)와 이음 컬럼(`W_1`·`W_2`)을 가진 계약 레코드."""
    dtype = np.dtype(
        [
            ("V", "f8", (3,)),
            ("W_1", "f8"),
            ("W_2", "f8"),
            ("T", "U4", (3,)),
        ]
    )
    row = np.zeros((), dtype=dtype)[()]
    row["V"][:] = (0.0, 10.0, 20.0)  # 컬럼의 번호가 첨자이고, 첨자 0 의 원소는 비어 있습니다.
    row["W_1"] = 1.5
    row["W_2"] = 2.5
    row["T"][:] = ("", "AA", "BB")
    return row


def test_an_indexed_name_reads_the_grouped_array_field() -> None:
    row = _policy_row()
    assert policy_value(row, "V(2)") == 20.0
    assert policy_value(row, "W_1") == 1.5


def test_policy_field_python_path_resolves_assembled_names() -> None:
    row = _policy_row()
    assert policy_value(row, "V(1)", float("nan")) == 10.0
    assert policy_value(row, "W_2", float("nan")) == 2.5
    with pytest.raises(KeyError, match=r"V\(9\)"):  # NaN 은 기본값이 없다는 뜻이므로, 없는 필드에서 중단합니다.
        policy_value(row, "V(9)", float("nan"))
