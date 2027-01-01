"""Record 의 필드에 넣은 값은 어느 계산 경로에서나 같은 값으로 담깁니다.

커널은 `rec.field = value` 를 필드의 자리에 값을 복사해 넣는 것으로 컴파일합니다(`field[...] = value`). Python 경로와
모델 객체의 `Record` 도 그렇게 담습니다.

- 배열 필드에 넣은 값 하나는 필드 전체를 채웁니다. numpy 의 `np.where(a, b, c)` 가 돌려주는 0차원 배열도 값 하나입니다.
- 2차원 필드에 넣은 한 줄은 줄마다 들어갑니다.
- 다른 Record 의 배열 필드를 넣으면 값이 복사됩니다. 넣은 뒤에 고쳐도 원본은 그대로입니다.
- bool 필드는 Python bool 입니다. 모델 객체를 바로 읽어도 둘의 합이 2 입니다.

같은 식을 커널이 계산하는 정의(`engine_…`)와 계약 필드를 바로 읽어 호스트가 계산하는 정의(`host_…`)에 둡니다.
"""

from __future__ import annotations

import functools
import textwrap
from pathlib import Path
from typing import Annotated

import numpy as np
import pytest
from kernelvalues import Compiled, assert_same_values
from modelfolder import write_work_folder

from uju import Array, Record, Shape
from uju.ir.interpret import Evaluator
from uju.ir.model import build_model_ir

RTOL = 1e-12

_RECORDS = """
from typing import Annotated

from uju import Array, Record, Shape


class Held(Record):
    VALUES: Annotated[Array[float], Shape(2)]
    GRID: Annotated[Array[float], Shape(2, 3)]
    COUNTS: Annotated[Array[int], Shape(2)]
    FLAG: bool
"""
_HEAD = """
from typing import Annotated

import numpy as np

from uju import *

from . import records


class Model(Uju):
    x = policy_field(float, default=0.0)
    n = policy_field(int, default=0)

    def read_flag(self, t: int) -> float:
        return (self.engine_first.FLAG + self.engine_first.FLAG) * 1.5
"""
#: 계약 필드를 읽는 식입니다. 커널이 계산하는 정의는 선언한 필드를, 호스트가 계산하는 정의는 계약을 바로 읽습니다.
FIELDS = {
    "engine": {"GIVEN_X": "self.x", "GIVEN_N": "self.n"},
    "host": {"GIVEN_X": 'self.policy_field("x", default=0.0)', "GIVEN_N": 'self.policy_field("n", default=0)'},
}
#: 두 자리에 함께 두는 정의입니다. `PLACE` 는 자리 이름이고 `GIVEN_X`, `GIVEN_N` 은 계약 필드를 읽는 식입니다.
_BOTH = """
@property
def PLACE_first(self) -> records.Held:
    out = return_value(records.Held)
    out.VALUES = GIVEN_X
    out.GRID = np.array([GIVEN_X, 0.5, 4.0])
    out.COUNTS = np.where(GIVEN_X > 0.7, GIVEN_N, 2)
    out.FLAG = GIVEN_X > 0.7
    return out

@property
def PLACE_second(self) -> records.Held:
    out = return_value(records.Held)
    out.VALUES = self.PLACE_first.VALUES
    out.VALUES[1] = 9.0
    return out

def read_PLACE(self, t: int) -> Annotated[Array[float], Shape(6)]:
    return np.array([
        np.sum(self.PLACE_first.VALUES),
        np.sum(self.PLACE_first.GRID),
        self.PLACE_first.GRID[1, 0],
        np.sum(self.PLACE_first.COUNTS) / 4,
        np.sum(self.PLACE_second.VALUES),
        self.PLACE_second.VALUES[1] - self.PLACE_first.VALUES[1],
    ]) + 0.0

"""
POLICIES = {"x": [1.5, 0.5, 0.0, 3.0], "n": [3, 0, 3, 1]}
TIMES = [0, 1]
#: `read_…` 이 읽은 값입니다. 계약마다 한 줄이고 시점마다 같습니다.
EXPECTED = [
    [3.0, 12.0, 1.5, 1.5, 10.5, 7.5],
    [1.0, 10.0, 0.5, 1.0, 9.5, 8.5],
    [0.0, 9.0, 0.0, 1.0, 9.0, 9.0],
    [6.0, 15.0, 3.0, 0.5, 12.0, 6.0],
]
#: `read_flag` 가 읽은 값입니다. bool 필드 둘의 합에 1.5 를 곱합니다.
EXPECTED_FLAG = [3.0, 0.0, 0.0, 3.0]


def _model(root: Path) -> tuple[type, list[dict]]:
    text = ""
    for place, fields in FIELDS.items():
        placed = _BOTH.replace("PLACE", place)
        for letter, field in fields.items():
            placed = placed.replace(letter, field)
        text += placed
    source = {"__init__.py": _HEAD + textwrap.indent(text, "    "), "records.py": _RECORDS}
    names = dict.fromkeys(["read_engine", "read_host", "read_flag"], TIMES)
    folder = write_work_folder(root, source, vars=names, policies={"P": POLICIES}, projection_months=2)
    rows = range(len(POLICIES["x"]))
    return folder.model_class, [{0: functools.partial(folder.model, policy_id=row)} for row in rows]


@pytest.mark.parametrize("lanes", [1, 4])
@pytest.mark.parametrize("prepared", [False, True], ids=["host", "prepared"])
def test_the_kernel_and_the_interpreter_agree(lanes: int, prepared: bool, tmp_path: Path, build_dir) -> None:
    model_cls, contracts = _model(tmp_path / "writes")
    compiled = Compiled(model_cls, build_dir, lanes=lanes)
    assert not compiled.excluded
    assert_same_values(compiled, contracts, rtol=RTOL, prepared=prepared)


def test_a_field_holds_the_written_value_wherever_it_is_computed(tmp_path: Path) -> None:
    """해석기와 모델 객체가 읽은 값이 같고, 커널이 계산하는 정의와 호스트가 계산하는 정의의 값이 같습니다."""
    model_cls, contracts = _model(tmp_path / "writes")
    model_ir = build_model_ir(model_cls)
    for row, contract in enumerate(contracts):
        evaluator, model = Evaluator(model_ir, contract[0]()), contract[0]()
        for t in TIMES:
            for name in ("read_engine", "read_host"):
                assert evaluator.read_at(name, t).tolist() == pytest.approx(EXPECTED[row], rel=RTOL), (row, t, name)
                assert getattr(model, name)(t).tolist() == pytest.approx(EXPECTED[row], rel=RTOL), (row, t, name)
            assert evaluator.read_at("read_flag", t) == model.read_flag(t) == EXPECTED_FLAG[row], (row, t)


class Held(Record):
    VALUES: Annotated[Array[float], Shape(2)]
    GRID: Annotated[Array[float], Shape(2, 3)]
    FLAGS: Annotated[Array[bool], Shape(2)]
    FLAG: bool
    AMOUNT: float
    NAME: str


def test_one_value_fills_an_array_field() -> None:
    held = Held()
    held.VALUES = 1.5
    held.GRID = np.where(True, 2.5, 0.5)
    held.FLAGS = 3
    assert held.VALUES.tolist() == [1.5, 1.5]
    assert held.GRID.tolist() == [[2.5] * 3] * 2
    assert held.FLAGS.tolist() == [True, True]


def test_a_row_fills_every_row_of_a_field() -> None:
    held = Held()
    held.GRID = [1.0, 2.0, 3.0]
    assert held.GRID.tolist() == [[1.0, 2.0, 3.0]] * 2
    held.GRID = np.arange(6.0)
    assert held.GRID.tolist() == [[0.0, 1.0, 2.0], [3.0, 4.0, 5.0]]
    with pytest.raises(ValueError, match=r"Held\.VALUES: an array of shape \(3,\) does not fit"):
        held.VALUES = [1.0, 2.0, 3.0]


def test_an_array_field_copies_the_written_array() -> None:
    first, second = Held(), Held()
    first.VALUES = [1.0, 2.0]
    second.VALUES = first.VALUES
    second.VALUES[1] = 9.0
    source = np.zeros((2, 3))
    second.GRID = source
    second.GRID[0, 0] = 9.0
    assert first.VALUES.tolist() == [1.0, 2.0]
    assert not source.any()


def test_a_bool_field_is_a_python_bool() -> None:
    held = Held()
    assert held.FLAG is False
    held.FLAG = np.float64(0.5) > 0.2
    assert held.FLAG is True
    assert held.FLAG + held.FLAG == 2


def test_a_field_of_one_value_takes_the_element_of_a_one_element_array() -> None:
    held = Held()
    held.AMOUNT = np.array([1.5])
    held.NAME = np.where(True, "A", "B")
    held.FLAG = np.array([[True]])
    assert isinstance(held.AMOUNT, float) and held.AMOUNT == 1.5
    assert held.NAME == "A"
    assert held.FLAG is True
    with pytest.raises(ValueError, match=r"Held\.AMOUNT: an array of shape \(2,\) does not fit a field of one value"):
        held.AMOUNT = np.array([1.5, 2.5])
