"""정의가 돌려주는 값은 선언한 모양과 폭입니다. 두 계산 경로와 모델 객체에서 같습니다.

커널은 선언한 모양의 자리에 float64, int64 로 담습니다. Python 경로와 모델 객체는 정의가 값을 돌려줄 때 같은 모양과
폭으로 바꿉니다(`uju.definitions.shape_value`, `uju.schema`). 종류(bool, 정수, 실수)는 `test_declared_kinds.py` 가 봅니다.

- 0차원 배열은 값 하나입니다. numpy 의 `np.where(a, b, c)` 는 셋이 모두 값 하나여도 0차원 배열을 돌려줍니다. 배열로
  선언한 정의가 그것을 돌려주면 배열 전체를 그 값으로 채웁니다.
- `np.float32`, `np.int16` 처럼 좁게 선언한 원소도 float64, int64 로 계산합니다. `np.str_` 는 `str` 과 같습니다.
- 호스트가 계산하는 정의가 원소의 수는 같고 모양이 다른 배열을 돌려주면 선언한 모양으로 읽습니다. 커널이 계산하는
  정의에서는 빌드가 거절합니다. 값 하나로 선언한 정의가 돌려준 원소 하나인 배열은 그 원소입니다.

같은 식을 커널이 계산하는 정의(`engine_…`)와 계약 필드를 바로 읽어 호스트가 계산하는 정의(`host_…`)에 둡니다.
"""

from __future__ import annotations

import functools
import textwrap
from pathlib import Path

import numpy as np
import pytest
from kernelvalues import Compiled, assert_same_values
from modelfolder import write_work_folder

from uju import Array
from uju.compiler.failures import CompileError
from uju.definitions import parse_return_type, shape_value
from uju.ir.interpret import Evaluator
from uju.ir.model import build_model_ir

RTOL = 1e-12

_HEAD = """
from typing import Annotated

import numpy as np

from uju import *


class Model(Uju):
    x = policy_field(float, default=0.0)
    n = policy_field(int, default=0)
"""
#: 계약 필드를 읽는 식입니다. 커널이 계산하는 정의는 선언한 필드를, 호스트가 계산하는 정의는 계약을 바로 읽습니다.
FIELDS = {
    "engine": {"X": "self.x", "N": "self.n"},
    "host": {"X": 'self.policy_field("x", default=0.0)', "N": 'self.policy_field("n", default=0)'},
}
#: 두 자리에 함께 두는 정의입니다. `PLACE` 는 자리 이름이고 `X`, `N` 은 계약 필드를 읽는 식입니다.
_BOTH = """
@property
def PLACE_filled(self) -> Annotated[Array[float], Shape(3)]:
    return np.where(X > 0.7, 1.5, 2.5)

@property
def PLACE_filled_counts(self) -> Annotated[Array[int], Shape(3)]:
    return np.where(X > 0.7, N, 2)

@property
def PLACE_filled_flags(self) -> Annotated[Array[bool], Shape(3)]:
    return np.where(X > 0.7, N > 1, N > 5)

@property
def PLACE_filled_grid(self) -> Annotated[Array[float], Shape(2, 3)]:
    return np.where(X > 0.7, 1.5, 2.5)

@property
def PLACE_filled_texts(self) -> Annotated[Array[str], Shape(2)]:
    return np.where(X > 0.7, "A", "B")

def PLACE_filled_at(self, t: int) -> Annotated[Array[float], Shape(3)]:
    return np.where(X > 0.7, 1.5 + t, 2.5)

@property
def PLACE_narrow(self) -> Annotated[Array[np.float32], Shape(3)]:
    out = return_value()
    out[0] = 0.1
    out[1] = X / 3
    return out

@property
def PLACE_narrow_counts(self) -> Annotated[Array[np.int16], Shape(2)]:
    out = return_value()
    out[0] = N * 20000
    return out

def PLACE_narrow_at(self, t: int) -> Annotated[Array[np.float32], Shape(2)]:
    out = return_value()
    out[0] = 0.1 if t == 0 else self.PLACE_narrow_at(t - 1)[0] * 1.1 + X / 3
    return out

@property
def PLACE_named(self) -> Annotated[Array[np.str_], Shape(2)]:
    out = return_value()
    out[0] = "longer" if X > 0.7 else "B"
    return out

def read_PLACE(self, t: int) -> Annotated[Array[float], Shape(15)]:
    return np.array([
        np.sum(self.PLACE_filled),
        self.PLACE_filled[1],
        np.sum(np.zeros_like(self.PLACE_filled) + 0.5),
        np.sum(self.PLACE_filled_counts),
        self.PLACE_filled_counts[2] // 2,
        np.sum(self.PLACE_filled_flags),
        np.sum(np.where(self.PLACE_filled_flags, 2.5, 0.5)),
        self.PLACE_filled_grid[1, 2],
        1.5 if self.PLACE_filled_texts[1] == "A" else 2.5,
        np.sum(self.PLACE_filled_at(t)),
        np.sum(self.PLACE_narrow),
        self.PLACE_narrow[0] * 10,
        np.sum(self.PLACE_narrow_counts),
        self.PLACE_narrow_at(t)[0],
        1.5 if self.PLACE_named[0] == "longer" else 2.5,
    ]) + 0.0

"""
#: 원소의 수는 같고 모양이 다른 배열을 돌려주는 정의입니다. 값 하나로 선언한 `…_one` 은 원소 하나인 배열을 돌려주고,
#: 그 값을 읽는 `…_filled_by_one` 의 `np.where` 는 값 하나를 받아야 선언한 모양을 채웁니다. `PLACE`, `X` 는
#: :data:`_BOTH` 와 같습니다.
_RESHAPED = """
@property
def PLACE_flat(self) -> Annotated[Array[float], Shape(2, 3)]:
    return np.array([X, 0.5, 4.0, 1.0, 2.0, 3.0])

@property
def PLACE_turned(self) -> Annotated[Array[float], Shape(2, 3)]:
    return np.array([[X, 0.5], [4.0, 1.0], [2.0, 3.0]])

@property
def PLACE_wrapped(self) -> Annotated[Array[float], Shape(3)]:
    return np.array([[X, 0.5, 4.0]])

@property
def PLACE_one(self) -> float:
    return np.array([X])

@property
def PLACE_filled_by_one(self) -> Annotated[Array[float], Shape(3)]:
    return np.where(self.PLACE_one > 1.0, 1.5, 2.5)

def read_PLACE_reshaped(self, t: int) -> Annotated[Array[float], Shape(6)]:
    return np.array([
        self.PLACE_flat[1, 2],
        self.PLACE_turned[1, 0],
        np.sum(self.PLACE_turned[0]),
        self.PLACE_wrapped[1],
        self.PLACE_one * 2,
        np.sum(self.PLACE_filled_by_one),
    ]) + 0.0

"""
POLICIES = {"x": [1.5, 0.5, 0.0, 3.0], "n": [2, 0, 3, 1]}
TIMES = [0, 1]
#: `read_…` 이 시점 0 에서 읽은 값입니다. 계약마다 한 줄입니다.
EXPECTED = [
    [4.5, 1.5, 1.5, 6.0, 1.0, 3.0, 7.5, 1.5, 1.5, 4.5, 0.6, 1.0, 40000.0, 0.1, 1.5],
    [7.5, 2.5, 1.5, 6.0, 1.0, 0.0, 1.5, 2.5, 2.5, 7.5, 0.1 + 0.5 / 3, 1.0, 0.0, 0.1, 2.5],
    [7.5, 2.5, 1.5, 6.0, 1.0, 0.0, 1.5, 2.5, 2.5, 7.5, 0.1, 1.0, 60000.0, 0.1, 2.5],
    [4.5, 1.5, 1.5, 3.0, 0.0, 0.0, 1.5, 1.5, 1.5, 4.5, 1.1, 1.0, 20000.0, 0.1, 1.5],
]
#: 시점 1 에서 달라지는 두 값입니다: `np.sum(self.…_filled_at(t))`(10번째)와 `self.…_narrow_at(t)[0]`(14번째).
EXPECTED_LATER = [(7.5, 0.61), (7.5, 0.11 + 0.5 / 3), (7.5, 0.11), (7.5, 1.11)]
#: `read_host_reshaped` 가 읽은 값입니다. 시점마다 같습니다.
EXPECTED_RESHAPED = [
    [3.0, 1.0, 6.0, 0.5, 3.0, 4.5],
    [3.0, 1.0, 5.0, 0.5, 1.0, 7.5],
    [3.0, 1.0, 4.5, 0.5, 0.0, 7.5],
    [3.0, 1.0, 7.5, 0.5, 6.0, 4.5],
]


def _placed(text: str, place: str) -> str:
    for letter, field in FIELDS[place].items():
        text = text.replace(letter, field)
    return text.replace("PLACE", place)


def _contracts(root: Path, text: str, names: list[str]) -> tuple[type, list[dict]]:
    source = _HEAD + textwrap.indent(text, "    ")
    folder = write_work_folder(
        root, source, vars=dict.fromkeys(names, TIMES), policies={"P": POLICIES}, projection_months=2
    )
    rows = range(len(POLICIES["x"]))
    return folder.model_class, [{0: functools.partial(folder.model, policy_id=row)} for row in rows]


def _model(root: Path) -> tuple[type, list[dict]]:
    """두 자리의 정의와, 호스트가 계산하는 모양이 다른 배열입니다."""
    text = _placed(_BOTH, "engine") + _placed(_BOTH, "host") + _placed(_RESHAPED, "host")
    return _contracts(root, text, ["read_engine", "read_host", "read_host_reshaped"])


def _expected(row: int, t: int) -> list[float]:
    values = list(EXPECTED[row])
    if t:
        values[9], values[13] = EXPECTED_LATER[row]
    return values


@pytest.mark.parametrize("lanes", [1, 4])
@pytest.mark.parametrize("prepared", [False, True], ids=["host", "prepared"])
def test_the_kernel_and_the_interpreter_agree(lanes: int, prepared: bool, tmp_path: Path, build_dir) -> None:
    model_cls, contracts = _model(tmp_path / "shapes")
    compiled = Compiled(model_cls, build_dir, lanes=lanes)
    assert not compiled.excluded
    assert_same_values(compiled, contracts, rtol=RTOL, prepared=prepared)


def test_a_definition_holds_the_declared_shape_and_width_wherever_it_is_computed(tmp_path: Path) -> None:
    """해석기와 모델 객체가 읽은 값이 같고, 커널이 계산하는 정의와 호스트가 계산하는 정의의 값이 같습니다."""
    model_cls, contracts = _model(tmp_path / "shapes")
    model_ir = build_model_ir(model_cls)
    for row, contract in enumerate(contracts):
        evaluator, model = Evaluator(model_ir, contract[0]()), contract[0]()
        for t in TIMES:
            for name in ("read_engine", "read_host"):
                assert evaluator.read_at(name, t).tolist() == pytest.approx(_expected(row, t), rel=RTOL), (row, t, name)
                assert getattr(model, name)(t).tolist() == pytest.approx(_expected(row, t), rel=RTOL), (row, t, name)
            for read in (evaluator.read_at("read_host_reshaped", t), model.read_host_reshaped(t)):
                assert read.tolist() == pytest.approx(EXPECTED_RESHAPED[row], rel=RTOL), (row, t)
        for place in FIELDS:
            assert getattr(model, f"{place}_filled").shape == (3,)
            assert getattr(model, f"{place}_filled_texts").tolist() == ["A" if POLICIES["x"][row] > 0.7 else "B"] * 2
            assert getattr(model, f"{place}_narrow").dtype == np.float64
            assert getattr(model, f"{place}_narrow_counts").dtype == np.int64
        assert model.host_flat.shape == model.host_turned.shape == (2, 3) and model.host_wrapped.shape == (3,)
        assert isinstance(model.host_one, float) and model.host_filled_by_one.shape == (3,)


def test_an_array_stays_as_it_is_without_a_declared_shape() -> None:
    """모양을 적지 않은 선언에서는 원소가 하나인 배열도 배열입니다."""
    one = shape_value(np.array([5.0]), parse_return_type(Array[float]))
    assert isinstance(one, np.ndarray) and one.shape == (1,)
    assert shape_value(np.array([5.0]), parse_return_type(float)) == 5.0


def test_the_kernel_refuses_another_shape(tmp_path: Path, build_dir) -> None:
    model_cls = _contracts(tmp_path / "shapes", _placed(_RESHAPED, "engine"), ["read_engine_reshaped"])[0]
    with pytest.raises(CompileError, match="shape"):
        Compiled(model_cls, build_dir, lanes=1)
