"""모델이 `sizes.py` 를 어떤 이름으로 가져와도 값이 같습니다."""

from __future__ import annotations

import pytest

BARE_MODEL = """
from uju import Uju

from .sizes import NUM_FUNDS


class Model(Uju):
    @property
    def base(self) -> float:
        total = 0.0
        for i in range(NUM_FUNDS):
            total += float(i)
        return total
"""

QUALIFIED_MODEL = """
from uju import Uju

from . import sizes as zz


class Model(Uju):
    @property
    def base(self) -> float:
        total = 0.0
        for i in range(zz.NUM_FUNDS):
            total += float(i)
        return total
"""


@pytest.mark.parametrize("source", [BARE_MODEL, QUALIFIED_MODEL], ids=["bare", "qualified"])
def test_the_alias_does_not_change_the_value(load_package, source) -> None:
    _module, model_cls = load_package("mymodel", {"__init__.py": source, "sizes.py": "NUM_FUNDS = 8\n"})

    assert float(model_cls(projection_months=1).compute(["base"])["base"]) == 28.0
