"""수로 계산하는 bool 이 커널과 해석기에서 정수 0, 1 인지 확인합니다.

해석기의 수는 numpy 의 수라서 비교 결과가 `np.bool_` 입니다. `np.bool_` 끼리는 `+` 가 「또는」이고 `-` 와 부호는
`TypeError` 입니다. 그래서 식에 Python 의 수(`t`, 상수)가 아니라 배열의 원소를 비교한 값을 씁니다.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest
from irmodels import load_source
from kernelvalues import Compiled, assert_same_values, scenarios

from uju.ir.interpret import Evaluator
from uju.ir.model import build_model_ir

RTOL = 1e-13

_HEAD = """
import math
from typing import Annotated

import numpy as np

from uju import *

def twice(x):
    return x + x

def capped(flag, n):
    if n > 2:
        return 2
    return flag

def bumped(flag, n):
    if n > 2:
        flag = 2
    return flag + flag
"""

_DEFINITIONS = """
@property
def weight(self) -> Annotated[Array[np.float64], Shape(4)]:
    return np.array([0.5 * i for i in range(4)])

@property
def counts(self) -> Annotated[Array[np.int64], Shape(4)]:
    return np.arange(4) * 3 - 2

@property
def flag(self) -> bool:
    return self.weight[1] > 0.2

def seen(self, t: int) -> bool:
    return self.weight[2] > self.scenario_id * 0.4

def count(self, t: int) -> int:
    return self.weight[2] > self.scenario_id * 0.4

def amount(self, t: int) -> float:
    return self.weight[2] > self.scenario_id * 0.4

def doubled(self, t: int) -> float:
    return self.weight[t] + t + t
"""

#: 본문 앞에 두는 이름입니다. `p` 는 언제나 참이고 `f` 는 언제나 거짓인 `np.bool_` 입니다. `q` 는 시나리오 0, 1, 2 에서만
#: 참인 `np.bool_` 이고 `r` 은 Python 의 bool 입니다.
_NAMES = "s = self.scenario_id\nw = self.weight\np = w[1] > 0.2\nq = w[2] > s * 0.4\nr = t > 1\nf = w[3] > 9.0\n"

#: 실수 하나를 돌려주는 본문입니다.
PROGRAMS = {
    # 사칙과 부호
    "add": "return p + q + 0.0",
    "add_to_an_int": "n = p + q\nreturn n * 1.0",
    "add_a_python_bool": "return p + r + 0.0",
    "add_a_constant": "return p + True + 0.0",
    "add_three": "return p + q + p + 0.0",
    "subtract": "return p - q + 0.0",
    "subtract_from_a_python_bool": "return r - p + 0.0",
    "negative": "return -p + 0.0",
    "positive": "return +p + 0.0",
    "multiply": "return p * q * 3.0",
    "multiply_then_add": "return p * q + p * p + 0.0",
    "divide": "return p / p + q / p",
    "floor_divide": "return (q // p) * 200 + 7 // (p + q) + 0.0",
    "modulo": "return (q % p) + 7 % (p + p) + 5.0",
    "power": "return (p ** q) * 200 + 2.0 ** (p + q) + 1.5 ** p + q ** 2 + 2 ** q",
    "divide_by_added": "return 1.0 / (p + q)",
    # 0 으로 나누면 커널처럼 inf 입니다. bool 을 Python 의 정수로 바꾸면 `ZeroDivisionError` 입니다.
    "divide_by_a_false_product": "return 1.0 / (p * f) + w[1] / (p - p)",
    "with_an_int": "return p + self.counts[1] + 0.0",
    # 비교와 논리
    "compare": "return (p > q) + (q >= p) + (0 < p + q < 2) + (p == q) + (p != f) + 0.0",
    "compare_added": "return (1.0 if p + q > 1 else 0.0) + (1.0 if p + q == 2 else 0.0)",
    "logic": "return (p and q) + (p or q) - (p and q) + 0.0",
    "logic_with_numbers": "return (p or 2) + (q or 2) + (q and 3) - (q or 2)",
    "not": "return (not p) + (not f) + 0.0",
    "bits": "return (p & q) + (p | q) + (p ^ q) + (p & 1) + (q | 2) + (p ^ q ^ 1) + 0.0",
    "choose": "return (p if s > 1 else q) + p - (q if s > 1 else p) + 0.0",
    "choose_with_numbers": "return (p if s > 1 else 1) + (q if s > 0 else 1) - (p if s > 1 else 2) + 0.0",
    # 이름에 담기
    "names": "a = p\nb = q\nreturn a + b - a + 0.0",
    "names_that_also_hold_numbers": "n = p\nm = q\nx = q\nif s > 9:\n    n = 5\n    m = 5\n    x = 0.5\nreturn n + m - n - x",
    "augmented_from_a_bool": "n = p\nn += q\nn -= p\nreturn n * 1.0",
    "augmented_to_a_number": "n = 0\nn += p\nn += q\nx = 0.5\nx += p\nx -= q\nx *= p\nreturn x + n",
    "while": "n = f\nwhile n < 3:\n    n += p\nreturn n * 1.0",
    "tuple": "pair = (p, q)\nreturn pair[0] + pair[1] - pair[0] + 0.0",
    # 함수
    "sum": "return sum(w[k] > 0.3 for k in range(4)) + sum((w[k] > 0.3) + (w[k] > 0.7) for k in range(s)) + 0.0",
    "min_max": "return min(p, q) + max(p, q) - max(p, q) + max(p, 0) + max(q, 0) - min(p, 1) + 0.0",
    "min_max_in_a_range": "return max(w[k] > 0.3 for k in range(4)) + max(w[k] > s for k in range(4)) - min(w[k] > s for k in range(4))",
    "default": "return max((w[k] > 0.3 for k in range(s)), default=0) + max((w[k] > 0.1 for k in range(1, s)), default=0) - min((w[k] > 0.3 for k in range(1, s)), default=3)",
    "abs": "return abs(p) + abs(q) - abs(p) + 0.0",
    "round": "return round(p + q + 0.4) + round(p) + round(q) + 0.0",
    "int_and_float": "return int(p) + int(q) + float(p) + float(q)",
    "math": "return math.exp(p) + math.sqrt(q) + math.floor(p + 0.5)",
    "any": "return np.any(w > 0.3) + np.any(w > s) - np.all(w > s) + any(w[k] > 0.3 for k in range(4)) + any(w[k] > s for k in range(4))",
    "model_function": "return twice(p) + twice(q) - twice(p) + 0.0",
    "model_function_that_also_returns_numbers": "return capped(p, s) + capped(q, s) - capped(q, s) + 0.0",
    "model_function_that_also_assigns_a_number": "return bumped(p, s) + bumped(q, s) + 0.0",
    "definitions": "return self.flag + self.flag + self.seen(t) + self.seen(0) + self.flag + p + 0.0",
    "definitions_that_return_numbers": "return self.count(t) + self.count(0) + self.amount(t) + self.amount(0)",
    # 자리
    "index": "x = np.array([w, w * 2.0])\nreturn w[p + q] + w[p] + w[f] + w[q] + x[p, q] + x[f, p]",
    "index_by_python_bools": "x = np.zeros(4)\nput(x, t >= 0, 2.0)\nx[t < 0] = 3.0\nreturn w[t >= 0] + w[not f] + w[any(w[k] > 0.3 for k in range(4))] + w[True] + at(w, t >= 0) + np.sum(x * (w + 1.0))",
    "at": "held = w\nreturn at(held, p + q) + at(held, q)",
    "put": "x = np.zeros(4)\nput(x, p, 1.0)\nput(x, f, 3.0)\nm = w > 0.3\nreturn np.sum(x) + at(x, p) + at(m, p) + at(m, f)",
    "slice": "return np.sum(w[p:]) + np.sum(w[f : p + p]) + np.sum(w[::p])",
    "time": "return self.doubled(p) + self.doubled(q) + self.doubled(f)",
    "range": "return sum(w[k] for k in range(p + q + 1)) + sum(w[k] for k in range(f, p + p + p, p)) + sum(1.0 for k in range(q))",
    "for_range": "x = 0.0\nfor k in range(q):\n    x += 1.5\nfor k in range(f, 4, p):\n    x += w[k]\nreturn x",
    # 배열. 조건 배열끼리, 조건 배열과 bool 의 `+` 는 빌드가 거절합니다(`test_bool_numpy.py`).
    "arrays": "return np.sum((w > 0.3) | (w > 0.7)) + np.sum((w > 0.3) * (w > 0.7)) + 0.0",
    "array_and_bool": "return np.sum((w > 0.3) | p) + np.sum((w > 0.3) * q) + np.sum((w > 0.3) ^ p) + 0.0",
    "array_and_number": "return np.sum((w > 0.3) + 1) + np.sum(2 - (w > 0.3)) + np.sum((w > 0.3) + (p + q)) + 0.0",
    "number_array_and_bool": "return np.sum(w * q) + np.sum(w + p) + np.sum(self.counts + p)",
    "element_of_a_bool_array": "m = w > 0.3\nreturn m[1] + m[2] + m[0] - m[1] + 0.0",
    "largest_of_a_bool_array": "m = w > 0.3\nreturn np.max(m) + np.max(w > 0.1) - np.min(w > s) + m.max() + m.max() - m.min()",
    "where": "return np.sum(np.where(w > 0.3, p + q, 0)) + np.sum(np.where(w > 0.3, p, f)) + 0.0",
    "array_of_bools": "x = np.array([w[k] > 0.3 for k in range(4)])\ny = np.full(4, p)\nreturn np.sum(x) + np.sum(y | x) + np.sum(y * x) + 0.0",
    "stored_in_an_array": "x = np.zeros(4)\nx[0] = p\nx[1] += q\nx[2] -= p\nn = np.arange(4)\nn[0] = p\nn[1] += q\nreturn np.sum(x * w) + x[0] + np.sum(n)",
}

#: 시나리오 0 에서의 값입니다. `p` 와 `q` 가 참입니다.
EXPECTED = {
    "add": 2.0,
    "add_a_constant": 2.0,
    "add_three": 3.0,
    "subtract": 0.0,
    "negative": -1.0,
    "positive": 1.0,
    "multiply_then_add": 2.0,
    "compare_added": 2.0,
    "logic": 1.0,
    "logic_with_numbers": 4.0,
    "choose_with_numbers": 0.0,
    "names": 1.0,
    "augmented_from_a_bool": 1.0,
    "min_max": 2.0,
    "abs": 1.0,
    "model_function": 2.0,
    "model_function_that_also_assigns_a_number": 4.0,
    "index_by_python_bools": 8.5,
    "put": 6.0,
    "slice": 6.5,
    "time": 5.0,
    "largest_of_a_bool_array": 4.0,
    "arrays": 5.0,
    "array_and_bool": 8.0,
    "array_and_number": 23.0,
    "array_of_bools": 10.0,
}


def _definition(name: str, body: str) -> str:
    return f"def v_{name}(self, t: int) -> float:\n" + textwrap.indent(_NAMES + body, "    ") + "\n"


def _model(folder: Path) -> type:
    definitions = [_DEFINITIONS, *(_definition(name, body) for name, body in PROGRAMS.items())]
    path = folder / "model.py"
    path.write_text(f"{_HEAD}\nclass Model(Uju):\n{textwrap.indent(''.join(definitions), '    ')}\n", encoding="utf-8")
    return load_source(path).Model


@pytest.mark.parametrize("lanes", [1, 4])
@pytest.mark.parametrize("check", [True, False], ids=["check", "run"])
def test_the_kernel_and_the_interpreter_agree(lanes: int, check: bool, tmp_path: Path, build_dir) -> None:
    model_cls = _model(tmp_path)
    compiled = Compiled(model_cls, build_dir, lanes=lanes, check=check)
    assert not compiled.excluded
    for prepared in (False, True):
        assert_same_values(compiled, [scenarios(model_cls, 5, months=4)], rtol=RTOL, prepared=prepared)


def test_a_bool_counts_as_zero_or_one(tmp_path: Path) -> None:
    """참 둘을 더하면 2 입니다."""
    model_cls = _model(tmp_path)
    evaluator = Evaluator(build_model_ir(model_cls), scenarios(model_cls, 1)[0]())
    assert {name: evaluator.read_at(f"v_{name}", 0) for name in EXPECTED} == EXPECTED


#: 엔진이 받지 않는 꼴과 그 값입니다. bool 로 정한 값이 실행할 때는 조건 배열입니다. 더하는 자리에서만 0, 1 로 셉니다.
ARRAYS = {
    "compared_with_a_name_of_two_kinds": ("x = 0.0\nx = x + w\nreturn np.sum(x > 0.3) + np.sum(w[x > 0.3])", 6.0),
    "indexed_by_an_array": ("m = w > 0.3\nreturn np.count_nonzero(m[np.arange(4)]) + 0.0", 3.0),
    "a_bool_and_then_an_array": ("x = False\nx = w > 0.3\nreturn np.sum(x | p) + np.sum(w[x | f])", 7.0),
    "a_bool_and_then_an_array_added": ("x = False\nx = w > 0.3\nreturn np.sum(x + p) + np.sum(x + x) + 0.0", 13.0),
    "compared_and_added": ("x = 0.0\nx = x + w\nreturn np.sum((x > 0.3) + (x > 1.2)) + 0.0", 4.0),
    "negated": ("x = 0.0\nx = x + w\nreturn np.sum(~(x > 0.3)) + np.sum((x > 0.3) * (x < 1.2)) + 0.0", 3.0),
    "slice_per_scenario": ("return np.sum(w[f : q + p])", 0.5),
}


def test_a_condition_array_stays_an_array(tmp_path: Path) -> None:
    """타입 추론은 타입을 모르는 값과 비교한 결과도 bool 로 정합니다. 실행할 때 배열이면 배열로 계산합니다."""
    definitions = [_DEFINITIONS, *(_definition(name, body) for name, (body, _) in ARRAYS.items())]
    path = tmp_path / "model.py"
    path.write_text(f"{_HEAD}\nclass Model(Uju):\n{textwrap.indent(''.join(definitions), '    ')}\n", encoding="utf-8")
    model_cls = load_source(path).Model
    evaluator = Evaluator(build_model_ir(model_cls), scenarios(model_cls, 1)[0]())
    assert {name: evaluator.read_at(f"v_{name}", 0) for name in ARRAYS} == {
        name: value for name, (_, value) in ARRAYS.items()
    }
