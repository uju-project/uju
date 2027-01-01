"""정의가 선언한 종류와 돌려주는 값의 종류가 달라도 두 계산 경로의 값이 같습니다.

커널은 선언한 종류의 자리에 값을 담습니다. 조건 배열로 선언한 정의가 수의 배열을 돌려주면 0 이 아닌 수가 참이고, 수로
선언한 정의가 bool 을 돌려주면 0, 1 입니다. Python 경로와 모델 객체도 정의가 값을 돌려줄 때 선언한 종류로 바꿉니다
(`uju.definitions.shape_value`).

값이 같아도 종류가 다르면 뒤의 계산이 달라집니다. 실수 배열로 선언한 정의가 정수 배열을 돌려주면, 그 배열의 사본에 쓴
0.5 가 정수 배열에서는 0 입니다. 그래서 읽는 쪽은 사본에 수를 써 넣는 꼴과 종류에 따라 값이 달라지는 꼴로 읽습니다.

정의마다 선언(bool, 정수, 실수)과 돌려주는 값(bool, 정수, 실수)을 값 하나와 배열로 짝짓고, 같은 식을 커널이 계산하는
정의(`engine_…`)와 계약 필드를 바로 읽어 호스트가 계산하는 정의(`host_…`)에 둡니다.
"""

from __future__ import annotations

import functools
import itertools
import textwrap
from pathlib import Path

import numpy as np
import pytest
from kernelvalues import Compiled, assert_same_values
from modelfolder import write_work_folder

from uju.compiler.failures import CompileError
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

KINDS = ("bool", "int", "float")
#: 계약 필드를 읽는 식입니다. 커널이 계산하는 정의는 선언한 필드를, 호스트가 계산하는 정의는 계약을 바로 읽습니다.
FIELDS = {
    "engine": {"X": "self.x", "N": "self.n"},
    "host": {"X": 'self.policy_field("x", default=0.0)', "N": 'self.policy_field("n", default=0)'},
}
#: 돌려주는 값의 종류마다, 값 하나와 원소 셋인 배열의 식입니다.
RETURNED = {
    "one": {"bool": "X > 0.7", "int": "N", "float": "X"},
    "array": {
        "bool": "np.array([X, 0.0, 2.0]) > 0.7",
        "int": "np.array([N, 0, 4])",
        "float": "np.array([X, 0.0, 2.5])",
    },
}
DECLARED = {
    "one": {"bool": "bool", "int": "int", "float": "float"},
    "array": {kind: f"Annotated[Array[{kind}], Shape(3)]" for kind in KINDS},
}
#: 정의 `D` 의 값을 쓰는 꼴입니다. `C` 는 `D` 로 만든 배열의 사본에 선언한 종류의 수(:data:`WRITTEN`)를 써 넣은 것입니다.
USES = {
    "one": ("D + D", "D * 1.5", "np.sum(np.array([D, D]) * 3)", "np.sum(C)"),
    "array": ("np.sum(D)", "np.sum(D * 1.5)", "D[0] + D[2]", "np.sum(D // 2)", "np.sum(C)", "np.sum(C[0:2])"),
}
#: 선언한 종류에서만 쓰는 꼴입니다. 정수에는 음수 거듭제곱이 없고, 본뜬 배열에 실수를 채우면 정수 배열에서는 소수부가 없습니다.
USES_OF = {
    ("one", "float"): ("(D + 1) ** -1",),
    ("array", "float"): ("np.sum((D + 1) ** -1)", "np.sum(np.full_like(D, 2.5))", "np.sum(np.zeros_like(D) + 0.5)"),
}
#: 사본에 써 넣는 수입니다. 선언한 종류의 배열이 받는 수입니다.
WRITTEN = {"bool": "5", "int": "5", "float": "0.5"}
#: 커널이 빌드에서 거절하는 짝입니다. 실수를 정수 배열에 담지 않습니다.
REFUSED = {("array", "int", "float"): "a float is put in an integer cell"}
POLICIES = {"x": [1.5, 0.5, 0.0, 3.0], "n": [2, 0, 3, 1]}
#: 계약에 따라 조건 배열이나 정수 배열을 돌려주는 호스트 정의입니다. 타입 추론은 정수 배열로 정하고, 실행할 때는 조건 배열일
#: 수 있습니다. 읽는 쪽은 그 배열의 사본에 수를 써 넣어, 정수 배열로 받았는지 확인합니다.
_EITHER = """
@property
def host_array_int_either(self) -> Annotated[Array[int], Shape(3)]:
    held = np.array([self.policy_field("x", default=0.0), 0.0, 2.0]) > 0.7
    return held if self.policy_field("n", default=0) < 3 else np.array([5, 0, 4])

def read_host_array_int_either(self, t: int) -> float:
    w = np.copy(self.host_array_int_either)
    w[0] = 5
    return np.sum(w) + 0.0

"""
#: 종류가 어긋난 정의를 읽은 값입니다. 계약마다 :data:`USES` 와 :data:`USES_OF` 의 순서입니다.
EXPECTED = {
    "read_engine_array_bool_int": [
        [2.0, 3.0, 2.0, 0.0, 2.0, 1.0],
        [1.0, 1.5, 1.0, 0.0, 2.0, 1.0],
        [2.0, 3.0, 2.0, 0.0, 2.0, 1.0],
        [2.0, 3.0, 2.0, 0.0, 2.0, 1.0],
    ],
    "read_engine_array_float_int": [
        [6.0, 9.0, 6.0, 3.0, 4.5, 0.5, 23 / 15, 7.5, 1.5],
        [4.0, 6.0, 4.0, 2.0, 4.5, 0.5, 2.2, 7.5, 1.5],
        [7.0, 10.5, 7.0, 3.0, 4.5, 0.5, 1.45, 7.5, 1.5],
        [5.0, 7.5, 5.0, 2.0, 4.5, 0.5, 1.7, 7.5, 1.5],
    ],
    "read_host_array_int_float": [
        [3.0, 4.5, 3.0, 1.0, 7.0, 5.0],
        [2.0, 3.0, 2.0, 1.0, 7.0, 5.0],
        [2.0, 3.0, 2.0, 1.0, 7.0, 5.0],
        [5.0, 7.5, 5.0, 2.0, 7.0, 5.0],
    ],
    "read_host_array_int_either": [6.0, 6.0, 9.0, 6.0],
}


def _cases() -> list[tuple[str, str, str, str]]:
    """자리, 모양, 선언한 종류, 돌려주는 종류의 짝입니다. 호스트가 계산하는 정의는 커널이 거절하지 않습니다."""
    every = itertools.product(FIELDS, RETURNED, KINDS, KINDS)
    return [case for case in every if case[0] == "host" or case[1:] not in REFUSED]


def _use(use: str, name: str) -> str:
    return use.replace("D", f"self.{name}").replace("C", "written")


def _definitions(place: str, shape: str, declared: str, returned: str) -> str:
    """정의 하나와, 그 값을 쓰는 꼴마다의 값을 배열로 돌려주는 시간 메서드입니다."""
    name = f"{place}_{shape}_{declared}_{returned}"
    value = RETURNED[shape][returned]
    for letter, field in FIELDS[place].items():
        value = value.replace(letter, field)
    uses = USES[shape] + USES_OF.get((shape, declared), ())
    copied = f"np.copy(self.{name})" if shape == "array" else f"np.array([self.{name}, self.{name}])"
    return (
        f"@property\ndef {name}(self) -> {DECLARED[shape][declared]}:\n    return {value}\n\n"
        f"def read_{name}(self, t: int) -> Annotated[Array[float], Shape({len(uses)})]:\n"
        f"    written = {copied}\n    written[0] = {WRITTEN[declared]}\n"
        f"    return np.array([{', '.join(_use(use, name) for use in uses)}]) + 0.0\n\n"
    )


def _contracts(root: Path, cases: list[tuple[str, str, str, str]]) -> tuple[type, list[dict]]:
    source = _HEAD + textwrap.indent("".join(_definitions(*case) for case in cases) + _EITHER, "    ")
    names = {f"read_{'_'.join(case)}": [0] for case in cases} | {"read_host_array_int_either": [0]}
    folder = write_work_folder(root, source, vars=names, policies={"P": POLICIES}, projection_months=2)
    rows = range(len(POLICIES["x"]))
    return folder.model_class, [{0: functools.partial(folder.model, policy_id=row)} for row in rows]


@pytest.mark.parametrize("lanes", [1, 4])
@pytest.mark.parametrize("prepared", [False, True], ids=["host", "prepared"])
def test_the_kernel_and_the_interpreter_agree(lanes: int, prepared: bool, tmp_path: Path, build_dir) -> None:
    model_cls, contracts = _contracts(tmp_path / "kinds", _cases())
    compiled = Compiled(model_cls, build_dir, lanes=lanes)
    assert not compiled.excluded
    assert_same_values(compiled, contracts, rtol=RTOL, prepared=prepared)


def test_a_definition_holds_the_declared_kind_wherever_it_is_computed(tmp_path: Path) -> None:
    """같은 식은 커널이 계산하는 정의에 있든 호스트가 계산하는 정의에 있든 값이 같습니다."""
    cases = _cases()
    model_cls, contracts = _contracts(tmp_path / "kinds", cases)
    model_ir = build_model_ir(model_cls)
    for row, contract in enumerate(contracts):
        evaluator = Evaluator(model_ir, contract[0]())
        names = ["_".join(case) for case in cases] + ["host_array_int_either"]
        found = {name: np.asarray(evaluator.read_at(f"read_{name}", 0)).tolist() for name in names}
        for place, *rest in cases:
            if place == "host" and ("engine", *rest) in cases:
                assert found["_".join((place, *rest))] == found["_".join(("engine", *rest))], (row, rest)
        for name, values in EXPECTED.items():
            assert found[name.removeprefix("read_")] == pytest.approx(values[row], rel=RTOL), (row, name)


def test_the_model_object_holds_arrays_in_the_declared_kind(tmp_path: Path) -> None:
    """모델 객체를 바로 읽어도 배열은 선언한 종류입니다. bool 을 세는 방법은 달라, 읽은 값은 수의 배열만 견줍니다."""
    contracts = _contracts(tmp_path / "kinds", _cases())[1]
    for row, contract in enumerate(contracts):
        model = contract[0]()
        assert model.engine_array_bool_int.dtype == np.bool_
        assert model.host_array_int_float.dtype == np.int64
        assert model.engine_array_float_int.dtype == np.float64
        for name in ("read_host_array_int_float", "read_engine_array_float_int"):
            assert getattr(model, name)(0).tolist() == pytest.approx(EXPECTED[name][row], rel=RTOL), (row, name)


@pytest.mark.parametrize("case", REFUSED, ids="_".join)
def test_the_kernel_refuses_a_kind_that_does_not_fit(case: tuple[str, str, str], tmp_path: Path, build_dir) -> None:
    model_cls = _contracts(tmp_path / "kinds", [("engine", *case)])[0]
    with pytest.raises(CompileError, match=REFUSED[case]):
        Compiled(model_cls, build_dir, lanes=1)
