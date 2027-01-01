"""`Record` 필드의 문자열 주석을 그 클래스를 정의한 모듈의 이름으로 읽습니다.

모듈에 `from __future__ import annotations` 가 있으면 주석이 문자열로 남습니다. `Record` 는 클래스를 만들 때 그 문자열을
읽습니다. `Shape(N)`, `Shape(sizes.N)` 의 이름은 모델의 모듈에 있으므로 그 모듈에서 찾습니다. 찾지 못하면 클래스를
만들지 않고 중단합니다. 모델의 import 와 같은 경로를 확인하려고 모델 패키지를 디스크에 씁니다.
"""

from __future__ import annotations

import importlib

import numpy as np
import pytest
from modelfolder import write_package

SIZES_SOURCE = "N = 3\n"

RECORDS_SOURCE = """from __future__ import annotations

from typing import Annotated

from uju import Array, Record, Shape

from . import sizes
from .sizes import N


class GRID(Record):
    VAL: Annotated[Array[float], Shape(N)]
    QUAL: Annotated[Array[int], Shape(sizes.N, 2)]
    NAME: str
    X: float
"""

CHILD_SOURCE = """from __future__ import annotations

from typing import Annotated

from uju import Array, Shape

from .records import GRID

M = 4


class WIDE(GRID):
    EXTRA: Annotated[Array[float], Shape(M)]
"""

BROKEN_SOURCE = """from __future__ import annotations

from typing import Annotated

from uju import Array, Record, Shape


class BROKEN(Record):
    OK: float
    BAD: Annotated[Array[float], Shape(MISSING)]
"""


@pytest.fixture()
def load(tmp_path, monkeypatch):
    """모델 패키지를 쓰고, 그 안의 모듈을 import 하는 함수를 반환합니다."""
    sources = {
        "sizes.py": SIZES_SOURCE,
        "records.py": RECORDS_SOURCE,
        "child.py": CHILD_SOURCE,
        "broken.py": BROKEN_SOURCE,
    }
    write_package(tmp_path, "mymodel", sources)
    monkeypatch.syspath_prepend(str(tmp_path))
    return lambda module: importlib.import_module(f"mymodel.{module}")


def test_string_annotations_resolve_in_the_defining_module(load) -> None:
    """`Shape(N)` 과 `Shape(sizes.N, 2)` 의 이름을 모델의 모듈에서 찾습니다."""
    grid = load("records").GRID

    assert grid._field_names == ("VAL", "QUAL", "NAME", "X")
    assert grid._dtype == np.dtype(
        [("VAL", np.float64, (3,)), ("QUAL", np.int64, (3, 2)), ("NAME", "U64"), ("X", float)]
    )
    record = grid()
    assert record.VAL.shape == (3,)
    assert record.QUAL.shape == (3, 2)


def test_each_class_in_the_mro_resolves_in_its_own_module(load) -> None:
    """상속한 필드의 이름은 부모의 모듈에서, 새 필드의 이름은 자식의 모듈에서 찾습니다."""
    wide = load("child").WIDE

    assert wide._field_names == ("VAL", "QUAL", "NAME", "X", "EXTRA")
    assert wide._field_info["QUAL"][1] == (3, 2)
    assert wide._field_info["EXTRA"][1] == (4,)


def test_an_unresolvable_annotation_stops_class_creation(load) -> None:
    """찾지 못한 이름이 있으면 필드를 빼지 않고 중단합니다. 오류에 모듈과 클래스를 적습니다."""
    with pytest.raises(TypeError, match=r"mymodel\.broken\.BROKEN: .*MISSING"):
        load("broken")
