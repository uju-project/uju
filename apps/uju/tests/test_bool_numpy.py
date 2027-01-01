"""numpy 함수와 배열 메서드에 bool 과 조건 배열을 넣은 값이 커널과 해석기에서 같은지 확인합니다.

문서가 받는다고 적은 numpy 함수(:data:`uju.ir.vocabulary.FUNCTIONS` 의 `numpy.*`)와 배열 메서드 전체를 다룹니다. 함수마다
조건 배열이나 bool 을 넣은 식을 만들고, 그 값을 다시 수로 쓰는 여러 꼴을 두 경로에서 계산해 견줍니다. 다음이 기준입니다.

- 값 하나의 bool 은 수의 자리에서 정수 0, 1 입니다. numpy 함수를 거친 것(`np.where(a, b, c)`, `np.abs(a)`)도, 조건 배열에서
  꺼낸 원소도 같습니다.
- 조건 배열은 수와 더하고 빼면 0, 1 의 배열입니다. 조건 배열끼리, 그리고 조건 배열과 bool 의 `+` 는 빌드가 거절합니다.
  numpy 는 「또는」으로 계산하는데, 값 하나의 bool 끼리는 더하면 수라서 어느 뜻인지 적게 합니다. 커널이 정수로 정한
  값이 해석기에서는 bool 일 수 있어서, 해석기는 더하는 자리에서 언제나 셉니다. `*` 는 「그리고」라서 값이 같습니다.
- numpy 가 조건 배열을 작은 자료형으로 계산하는 함수(`np.sqrt` 는 `float16`, `np.square` 는 `int8`)는 두 경로 모두
  실수와 정수로 계산합니다.
- 커널이 numpy 와 같은 값을 낼 수 없는 꼴은 빌드가 거절합니다(:data:`REFUSED`).
"""

from __future__ import annotations

import re
import textwrap
from pathlib import Path

import numpy as np
import pytest
from irmodels import load_source
from kernelvalues import Compiled, assert_same_values, scenarios

from uju.compiler.failures import CompileError
from uju.compiler.kernel.program import Program
from uju.compiler.plan import build_plan
from uju.ir.interpret import Evaluator
from uju.ir.model import build_model_ir
from uju.ir.vocabulary import ARRAY_METHODS, FUNCTIONS
from uju.spec import model_spec

RTOL = 1e-13

_HEAD = """
import math
from typing import Annotated

import numpy as np

from uju import *

FLAG = True

def picked(held, k):
    return held[k]

def added(held):
    return held + held

def kept(n, flag):
    if flag:
        n = flag
    return n

def either_of(k, first, flag):
    if first:
        return k[1]
    return flag
"""

_DEFINITIONS = """
@property
def weight(self) -> Annotated[Array[np.float64], Shape(4)]:
    return np.array([0.5 * i for i in range(4)])

@property
def held(self) -> Annotated[Array[bool], Shape(4)]:
    return self.weight > 0.3

@property
def either(self) -> Annotated[Array[int], Shape(4)]:
    return self.held | (self.weight > 0.7)

@property
def either_real(self) -> Annotated[Array[float], Shape(4)]:
    return self.held | (self.weight > 0.7)

def both_at(self, t: int) -> Annotated[Array[int], Shape(4)]:
    return self.held * (self.weight > 0.7 + t)

@property
def one(self) -> int:
    return (self.held | (self.weight > 0.7))[2]

def one_at(self, t: int) -> float:
    m = self.weight > 0.3
    return np.max(np.array([m, m]), axis=0)[1]

@property
def chosen(self) -> int:
    return np.where(self.weight[1] > 0.2, self.weight[2] > 0.2, self.weight[3] > 9.0)

@property
def chosen_real(self) -> float:
    return np.where(self.weight[1] > 0.2, self.weight[2] > 0.2, self.weight[3] > 9.0)

def v_declared_numbers(self, t: int) -> float:
    counted = self.either[2] + self.either[3] + np.sum(self.either + self.either)
    return counted + np.sum(self.either_real + self.either_real) + np.sum(self.both_at(t) + self.both_at(t))

def v_declared_number(self, t: int) -> float:
    return self.one + self.one - self.one_at(t) * 0.5 + self.chosen + self.chosen + self.chosen_real

def v_through_a_function(self, t: int) -> float:
    m = self.weight > 0.3
    p = self.weight[1] > 0.2
    counted = np.sum(added(np.where(m, 1, 0))) + added(p)
    return picked(m | m, 1) + picked(m, 2) + picked(np.abs(m), 3) + counted + 0.0

def v_through_a_name(self, t: int) -> float:
    m = self.weight > 0.3
    x = (m | m)[1]
    y = np.where(x, m[1], m[2])
    n = 0
    n += (m * m)[2]
    n += y
    return x + y + n + 0.0
"""

#: `m`, `h` 는 조건 배열(`[F,T,T,T]`, `[F,F,T,T]`), `g` 는 2차원 조건 배열, `p`·`q`·`f` 는 값 하나의 `np.bool_` 입니다.
#: `q` 는 시나리오마다 다릅니다.
_NAMES = (
    "s = self.scenario_id\nw = self.weight\nm = w > 0.3\nh = w > 0.7\ng = np.array([m, h])\n"
    "p = w[1] > 0.2\nq = w[2] > s * 0.4\nf = w[3] > 9.0\n"
)

#: 길이가 4 인 조건 배열을 내는 식입니다. 커널이 원소를 bool 로 정하는 것들입니다.
CONDITIONS = {
    "zeros_like": "np.zeros_like(m)",
    "ones_like": "np.ones_like(m)",
    "full_like": "np.full_like(m, q)",
    "full": "np.full(4, q)",
    "full_as_bool": "np.full(4, q, dtype=bool)",
    "zeros_as_bool": "np.zeros(4, dtype=bool)",
    "ones_as_bool": "np.ones(4, dtype=bool)",
    "array_of_bools": "np.array([p, q, f, p])",
    "array_of_arrays": "np.array([m, h])[1]",
    "array_by_range": "np.array([w[i] > 0.3 for i in range(4)])",
    "copy": "np.copy(m)",
    "copy_method": "m.copy()",
    "transpose": "np.transpose(g)[:, 1]",
    "reshape": "np.reshape(g, (4, 2))[:, 0]",
    "concatenate": "np.concatenate([m, h])[2:6]",
    "whole": "m[...]",
    "part": "m[0:4]",
    "row": "g[1]",
    "floor": "np.floor(m)",
    "ceil": "np.ceil(m)",
    "trunc": "np.trunc(m)",
    "abs": "np.abs(m)",
    "isnan": "np.isnan(w)",
    "isinf": "np.isinf(w)",
    "isfinite": "np.isfinite(w)",
    "logical_and": "np.logical_and(m, h)",
    "logical_or": "np.logical_or(m, q)",
    "logical_xor": "np.logical_xor(m, h)",
    "logical_not": "np.logical_not(m)",
    "where_of_bools": "np.where(m, q, f)",
    "where_of_arrays": "np.where(m, h, m)",
    "min_along": "np.min(g, axis=0)",
    "max_along": "np.max(g, axis=0)",
    "max_method_along": "g.max(axis=0)",
    "any_along": "np.any(g, axis=0)",
    "all_along": "np.all(g, axis=0)",
    "all_method_along": "g.all(axis=0)",
    "times": "m * h",
    "and": "m & h",
    "or": "m | h",
    "xor": "m ^ h",
    "not": "~m",
    "times_a_bool": "m * q",
    "greater": "m > h",
    "equal": "m == h",
}
#: 조건 배열 `R` 을 수 하나로 쓰는 꼴입니다. 조건 배열끼리의 `+` 는 빌드가 거절해서 여기에 없습니다.
CONDITION_USES = (
    "np.sum(R) + 0.0",
    "np.sum(R * R) + np.sum(R * m) + np.sum(R & h) + 0.0",
    "np.sum(~R) + 0.0",
    "np.sum(R + 1) + np.sum(1 - R) + 0.0",
    "np.sum(np.where(R, 1, 0) + np.where(m, 1, 0)) + 0.0",
    "R[1] + R[2] + R[3] + 0.0",
    "R[2] - R[1] + 0.0",
    "np.sum(R * 100 * 3) + 0.0",
    "np.sum(R * 0.1) + 0.0",
)

#: 길이가 4 인 수의 배열을 내는 식입니다.
NUMBERS = {
    "linspace": "np.linspace(f, p, 4)",
    "arange": "np.arange(4) * q",
    "sqrt": "np.sqrt(m)",
    "exp": "np.exp(m)",
    "expm1": "np.expm1(m)",
    "log1p": "np.log1p(m)",
    "log": "np.log(m | p)",
    "log2": "np.log2(m | p)",
    "log10": "np.log10(m | p)",
    "sin": "np.sin(m)",
    "cos": "np.cos(m)",
    "tan": "np.tan(m)",
    "arcsin": "np.arcsin(m)",
    "arccos": "np.arccos(m)",
    "arctan": "np.arctan(m)",
    "arctan2": "np.arctan2(m, h)",
    "sinh": "np.sinh(m)",
    "cosh": "np.cosh(m)",
    "tanh": "np.tanh(m)",
    "rint": "np.rint(m)",
    "square": "np.square(m)",
    "power": "np.power(m, h)",
    "power_of_a_number": "np.power(m, 2)",
    "maximum_with_a_number": "np.maximum(m, 0)",
    "minimum_with_a_number": "np.minimum(m, 0.5)",
    "clip_by_numbers": "np.clip(m, 0, 1)",
    "clip_method_by_numbers": "m.clip(0, 1)",
    "sign_of_numbers": "np.sign(np.where(m, 1, 0) - h)",
    "round_of_numbers": "np.round(np.where(m, 1.0, 0.0) * 0.25, 1)",
    "round_method_of_numbers": "(m * 0.25).round(1)",
    "outer_of_numbers": "np.outer(np.where(m, 1, 0), np.where(h, 1, 0))[2]",
    "where_of_numbers": "np.where(m, 1, 0)",
    "sum_along": "np.sum(g, axis=0)",
    "prod_along": "np.prod(g, axis=0)",
    "mean_along": "np.mean(g, axis=0)",
    "var_along": "np.var(g, axis=0)",
    "std_along": "np.std(g, axis=0)",
    "argmax_along": "np.argmax(g, axis=0)",
    "argmin_along": "np.argmin(g, axis=0)",
    "count_nonzero_along": "np.count_nonzero(g, axis=0)",
    "cumsum": "np.cumsum(m)",
    "cumsum_method": "m.cumsum()",
    "cumprod": "np.cumprod(m | q)",
    "cumprod_method": "m.cumprod()",
    "diff_of_numbers": "np.diff(np.where(g, 1, 0), axis=0)[0]",
    "dot_with_numbers": "np.dot(g, w)[1] * np.ones(4)",
    "matmul_with_numbers": "np.matmul(g, w)[0] * np.ones(4)",
    "interp": "np.interp(m, w, w)",
    "searchsorted": "np.searchsorted(w, m)",
    "polyval": "np.polyval(w, m)",
    "plus_a_number": "m + 1",
    "minus_a_number": "m - 1",
    "times_a_real": "m * 1.5",
    "power_operator": "m ** h",
    "power_operator_of_a_number": "m ** 2",
    "floor_divide": "m // np.ones_like(m)",
    "modulo": "(m + 1) % np.ones_like(m)",
    "divide": "m / np.ones_like(m)",
}
#: 수의 배열 `R` 을 수 하나로 쓰는 꼴입니다. 뒤의 둘은 numpy 가 `int8` 이나 `float16` 으로 계산하면 달라집니다.
NUMBER_USES = (
    "np.sum(R) + 0.0",
    "np.sum(R + R) + 0.0",
    "np.sum(R + m) + np.sum(h + R) + np.sum(R - m) + 0.0",
    "np.sum(R * R) + np.sum(R * m) + 0.0",
    "R[1] + R[2] + R[3] + 0.0",
    "R[2] - R[1] + 0.0",
    "np.sum(R * 100 * 3) + 0.0",
    "np.sum(R * 0.1) + 0.0",
)

#: bool 하나를 내는 식입니다. 커널이 bool 로 정하는 것들입니다.
BOOLS = {
    "min": "np.min(m | q)",
    "min_method": "m.min()",
    "max": "np.max(m)",
    "max_method": "(m & q).max()",
    "max_of_either": "np.max(m | h)",
    "any": "np.any(m)",
    "any_method": "(m & q).any()",
    "all": "np.all(m | q)",
    "all_method": "m.all()",
    "where": "np.where(p, q, f)",
    "floor": "np.floor(q)",
    "ceil": "np.ceil(q)",
    "trunc": "np.trunc(q)",
    "abs": "np.abs(q)",
    "round": "np.round(q)",
    "isnan": "np.isnan(w[1])",
    "logical_and": "np.logical_and(p, q)",
    "logical_or": "np.logical_or(f, q)",
    "logical_not": "np.logical_not(q)",
    "item": "m[1]",
    "item_of_a_table": "g[1, 2]",
    "item_of_either": "(m | h)[1]",
    "item_of_whole": "m[...][1]",
    "at": "at(m, 1)",
    "largest_by_range": "max((m * h)[k] for k in range(4))",
    "smallest_by_range": "min((m | q)[k] for k in range(1, 4))",
    "any_by_range": "any(m[k] for k in range(4))",
    "largest_with_a_default": "max((m[k] for k in range(0)), default=p)",
    # Python 의 bool 입니다. numpy 의 첨자 자리에서는 마스크입니다.
    "all_by_range": "all((m | q)[k] for k in range(1, 4))",
    "compared_time": "t >= 0",
    "negated": "not f",
    "both": "t >= 0 and not f",
}
#: bool `R` 을 수로 쓰는 꼴입니다. 넷째는 배열의 자리로 씁니다. 조건 배열과의 `+` 는 빌드가 거절해서 여기에 없습니다.
BOOL_USES = (
    "R + R + 0.0",
    "R - f + 0.0",
    "-R + 0.0",
    "w[R]",
    "np.sum(m * R) + np.sum(m & R) + np.sum(np.array([R, R, R, R]) * m) + 0.0",
    "np.sum(~np.array([R, R, R, R])) + np.sum(~np.full(4, R)) + 0.0",
)

#: 정수 하나를 내는 식입니다.
WHOLES = {
    "sum": "np.sum(m)",
    "sum_method": "m.sum()",
    "prod": "np.prod(m | q)",
    "prod_method": "m.prod()",
    "argmin": "np.argmin(m)",
    "argmin_method": "m.argmin()",
    "argmax": "np.argmax(m)",
    "argmax_method": "m.argmax()",
    "count_nonzero": "np.count_nonzero(m & q)",
    "searchsorted": "np.searchsorted(w, q)",
    "where_of_numbers": "np.where(q, 1, 0)",
    "sign": "np.sign(q)",
    "square": "np.square(q)",
    "power": "np.power(p, q)",
    "minimum": "np.minimum(p, q)",
    "maximum": "np.maximum(f, q)",
    "maximum_with_a_number": "np.maximum(q, 0)",
    "clip": "np.clip(p, f, q)",
}
#: 정수 `R` 을 수로 쓰는 꼴입니다. 넷째는 배열의 자리로 씁니다. 조건 배열과 더하면 셉니다.
WHOLE_USES = ("R + R + 0.0", "R - f + 0.0", "-R + 0.0", "w[R]", "np.sum(m + R) + np.sum(R - h) + 0.0")

#: 실수 하나를 내는 식입니다.
REALS = {
    "mean": "np.mean(m)",
    "mean_method": "(m & q).mean()",
    "var": "np.var(m)",
    "var_method": "m.var()",
    "std": "np.std(m)",
    "std_method": "m.std()",
    "polyval": "np.polyval(m, 2.0)",
    "interp": "np.interp(q, w, w)",
    "sqrt": "np.sqrt(q)",
    "exp": "np.exp(q)",
    "arctan2": "np.arctan2(p, q)",
    "rint": "np.rint(q)",
    "dot_with_numbers": "np.dot(m, w)",
    "dot_method_with_numbers": "m.dot(w)",
    "matmul_operator_with_numbers": "m @ w",
}
REAL_USES = ("R + R", "R - f", "-R", "R * 0.1")

#: 값을 이름에 담아 조건 배열과 쓰는 본문입니다. 커널은 수를 한 번이라도 대입한 이름을 정수로, bool 만 대입한 이름을
#: bool 로 정합니다. 해석기에서는 어느 쪽이든 더하는 자리에서 수입니다.
NAMED = {
    "item_with_an_array": "x = (m | h)[1]\nreturn np.sum(m * x) + x + x + 0.0",
    "item_inline": "return np.sum(m * (m | h)[1]) + (m | h)[1] + (m | h)[2] + 0.0",
    "item_of_abs": "x = np.abs(m)[1]\nreturn np.sum(m * x) + x + x + 0.0",
    "largest_with_an_array": "x = np.max(m)\nreturn np.sum(m * x) + np.sum(m * np.max(m)) + x + x + 0.0",
    "where_with_an_array": "x = np.where(p, q, f)\nreturn np.sum(m * x) + x + x + 0.0",
    "abs_of_a_bool": "x = np.abs(q)\nreturn np.sum(m * x) + x + x + 0.0",
    "choice_of_items": "x = (m | h)[1] if s < 9 else (m | h)[2]\nreturn np.sum(m * x) + x + x + 0.0",
    "choice_with_a_number": "x = (m | h)[1] if s < 2 else 0\nreturn np.sum(m + x) + x + x + 0.0",
    "choice_by_a_constant": "x = (m * h)[2] if FLAG else 0\nreturn np.sum(m * x) + x + x + 0.0",
    "either_item": "x = (m | h)[0] or (m | h)[1]\nreturn np.sum(m * x) + x + x + 0.0",
    "largest_item": "x = max((m * h)[k] for k in range(4))\nreturn np.sum(m * x) + x + x + 0.0",
    "number_and_then_item": "x = 0\nx = (m | h)[1]\nreturn np.sum(m + x) + x + x + 0.0",
    "real_and_then_item": "x = 0.5\nx = (m | h)[1]\nreturn np.sum(m + x) + x + x + 0.0",
    "bool_and_then_item": "x = p\nif s < 9:\n    x = (m | h)[1]\nreturn np.sum(m * x) + x + x + 0.0",
    "false_and_then_item": "x = False\nx = (m * h)[2]\nreturn np.sum(m * x) + x + x + 0.0",
    "integer_and_then_a_bool": "n = self.either[1]\nif s < 9:\n    n = p\nreturn np.sum(m + n) + n + n + 0.0",
    "sum_and_then_a_bool": "n = np.sum(m)\nn = p\nreturn np.sum(np.array([n, n]) + np.array([n, n])) + 0.0",
    "bool_kept_by_a_function": "return np.sum(m + kept(self.either[1], p)) + 0.0",
    "array_of_a_number_name": "n = 0\nn = p\na = np.array([n, n, n, n])\nreturn np.sum(a + m) + np.sum(a + a) + 0.0",
    "items_combined_by_bits": "x = (m | h)[1] & (m | h)[2]\nreturn x + x + np.sum(m * x) + 0.0",
    "items_and_true": "return ((m * h)[2] & True) + ((m * h)[3] & True) + 0.0",
    "item_combined_in_place": "x = (m * h)[2]\nx |= q\nreturn np.sum(m * x) + x + x + 0.0",
    "copied_name": "x = (m | h)[1]\ny = x\nz = y + 0\nreturn np.sum(m * y) + np.sum(m + z) + y + y + 0.0",
    "item_added_in_place": "x = (m | h)[1]\nx += q\nreturn np.sum(m + x) + x + 0.0",
    "items_added_in_a_loop": "n = 0\nfor i in range(4):\n    n += (m | h)[i]\nreturn n + 0.0",
    "arrays_added_in_place": "c = np.zeros(4)\nc += m\nc += h\nk = np.arange(4)\nk += m\nreturn np.sum(c) + np.sum(k)",
    "item_as_a_step": "n = (m * h)[2]\nk = 0\nwhile k < 2:\n    k += n\nreturn k + n + 0.0",
    "item_as_an_index": "x = (m | h)[1]\nreturn w[x] + w[x + x] + np.sum(w[x:]) + 0.0",
    "item_through_functions": "return np.sum(m * picked(m | h, 1)) + picked(m, 2) + picked(np.abs(m), 3) + 0.0",
    "largest_of_bools": "x = np.maximum(f, q)\nreturn np.sum(m + x) + np.sum(m + np.minimum(p, q)) + 0.0",
    "clipped_bool": "return np.sum(m + np.clip(p, f, q)) + 0.0",
    # 커널이 정한 종류(bool, 정수)와 해석기의 값이 달라도 값이 같아야 하는 꼴입니다.
    "array_of_a_constant_choice": "x = (m | h)[2] if FLAG else 0\ny = np.array([x, x])\nreturn np.sum(~y) + 0.0",
    "array_of_a_mixed_choice": (
        "x = self.either[0] if s > 8 else (s < 9)\ny = np.full(3, x)\ny[0] = 5\nreturn np.sum(y) * 2 + np.sum(-y) + 0.0"
    ),
    "array_of_the_largest_bool": (
        "x = np.maximum(f, q)\ny = np.full(4, x)\ny[1] = 3\nz = np.full_like(y, 5)\nreturn np.sum(y) + np.sum(z) + 0.0"
    ),
    "array_times_the_largest_bool": "y = m * max(p, q)\ny[0] = 7\nput(y, 2, 6)\ny += 2\nreturn np.sum(y) + 0.0",
    "negative_array_of_bools": (
        "return np.sum(-np.array([max(p, q), min(p, q)])) * 3 + np.sum(+np.full(2, abs(q))) + 0.0"
    ),
    "items_changed_in_place": (
        "c = np.zeros(4, dtype=bool)\nc[1] += q\nc[1] += p\nc[2] -= q\nc[3] += q\nc[3] -= f\nc[0:2] += q\n"
        "return np.sum(c) + 0.0"
    ),
    # 수를 담는 배열에는 수를, 조건 배열에는 참인지를 써 넣습니다. 두 경로가 배열의 종류를 같게 정해야 값이 같습니다.
    "item_of_numbers_and_then_a_bool": (
        "k = np.arange(4)\nx = k[1]\nif s < 9:\n    x = p\ny = np.array([x, x])\ny[0] += x\nreturn np.sum(y) + 0.0"
    ),
    "item_of_numbers_or_a_bool": (
        "k = np.arange(4)\ny = np.array([k[1] if s > 8 else p, either_of(k, s > 8, p)])\ny[0] += p\ny[1] = 5\n"
        "return np.sum(y) + 0.0"
    ),
    "array_times_a_mixed_name": "x = np.max(np.arange(4))\nif s < 9:\n    x = p\ny = m * x\ny += h\nreturn np.sum(y) + 0.0",
    "number_into_conditions": (
        "x = (m | h)[2] if FLAG else 0\nz = FLAG and np.abs(q)\ny = np.array([x, z, m[...][1], np.max(m)])\ny[0] = 5\n"
        "return np.sum(y) + np.sum(~y) + 0.0"
    ),
    "polyval_of_bools": "return np.sum(np.polyval(m, h)) + np.polyval(m, q) + np.polyval(m, q) + 0.0",
    # 수를 받은 함수 인자에 bool 을 다시 대입해도 수입니다.
    "number_argument_given_a_bool": (
        "n = self.either[1]\nx = kept(n, p)\nreturn kept(n, p) + kept(n, p) + (x + x) + kept(p, q) + 0.0"
    ),
    # 조건 배열을 그 자리에서 더하면 numpy 처럼 「또는」으로 합칩니다. 원소, 구간, 배열 전체가 같습니다.
    "conditions_added_in_place": (
        "c = w > 1.2\nc += h\nc += f\nd = w > 1.2\nd[0:2] += m[0:2]\nd[2] += q\ne = w > 9.0\ne += q\n"
        "return np.sum(c) + 10.0 * np.sum(d) + 100.0 * np.sum(e) + 1000.0 * np.sum(~c)"
    ),
    # 컴파일할 때 정해지는 조건이어도 값의 종류는 고르지 않은 쪽까지 보고 정합니다.
    "choice_by_a_folded_condition": "x = 0 if not FLAG else m[2]\ny = np.array([x, x])\ny[0] = 5\nreturn np.sum(y) + 0.0",
    "choice_in_place_by_a_folded_condition": (
        "y = np.array([0 if not FLAG else m[2], p])\ny[0] = 5\nreturn np.sum(y) + 0.0"
    ),
    "logic_by_a_folded_condition": (
        "x = (not FLAG and 3) or m[2]\ny = np.array([x, x])\ny[0] = 5\nreturn np.sum(y) + 0.0"
    ),
    "branch_never_taken": ("x = m[2]\nif not FLAG:\n    x = 0\ny = np.array([x, x])\ny[0] = 5\nreturn np.sum(y) + 0.0"),
    "function_with_a_constant_argument": (
        "k = np.arange(4)\ny = np.array([either_of(k, False, p), p])\ny[0] = 5\nreturn np.sum(y) + 0.0"
    ),
    "conditions_changed_in_place": (
        "c = w > 0.2\nc *= h\ne = w > 0.2\ne[1:3] *= p\ne[3] -= q\nreturn np.sum(c) + 100.0 * np.sum(e) + 0.0"
    ),
}

_PLUS = "; combine them with |, or turn one into numbers with np.where(…, 1, 0)"
_ARRAY_PLUS_ARRAY = f"a bool array plus a bool array{_PLUS}"
_ARRAY_PLUS_BOOL = f"a bool array plus a bool{_PLUS}"

#: 빌드가 거절하는 꼴과 그 안내입니다. numpy 는 조건 배열을 돌려주거나, `float16` 을 돌려주거나, 실패합니다.
REFUSED = {
    "plus": ("np.sum(m + h)", _ARRAY_PLUS_ARRAY),
    "plus_a_bool": ("np.sum(m + q)", _ARRAY_PLUS_BOOL),
    "bool_plus": ("np.sum(q + m)", f"a bool plus a bool array{_PLUS}"),
    "maximum": ("np.sum(np.maximum(m, h))", "np.maximum of bool arrays; combine them with |"),
    "maximum_with_a_bool": ("np.sum(np.maximum(m, q))", "np.maximum of bool arrays; combine them with |"),
    "minimum": ("np.sum(np.minimum(m, h))", "np.minimum of bool arrays; combine them with &"),
    "clip": ("np.sum(np.clip(m, h, m))", "np.clip of bool arrays; combine them with | and &"),
    "clip_method": ("np.sum(m.clip(h, m))", "np.clip of bool arrays; combine them with | and &"),
    "clip_with_one_limit": ("np.sum(np.clip(m, None, h))", "np.clip of bool arrays; combine them with | and &"),
    "outer": ("np.sum(np.outer(m, h))", "np.outer of bool arrays; turn them into numbers with np.where(…, 1, 0)"),
    "round": ("np.sum(np.round(m))", "np.round of a bool array; turn it into numbers with np.where(…, 1, 0)"),
    "round_method": ("np.sum(m.round())", "np.round of a bool array; turn it into numbers with np.where(…, 1, 0)"),
    "sign": ("np.sum(np.sign(m))", "np.sign of a bool array; turn it into numbers with np.where(…, 1, 0)"),
    "diff": ("np.sum(np.diff(m))", "np.diff of a bool array"),
    "dot": ("np.dot(m, h)", "np.dot of bool arrays; turn them into numbers with np.where(…, 1, 0)"),
    "dot_method": ("m.dot(h)", "np.dot of bool arrays; turn them into numbers with np.where(…, 1, 0)"),
    "dot_with_a_bool": ("np.sum(np.dot(m, p))", "np.dot of bool arrays; turn them into numbers with np.where(…, 1, 0)"),
    "matmul": ("np.matmul(g, h)[0]", "a matrix product of bool arrays"),
    "matmul_operator": ("m @ h", "a matrix product of bool arrays"),
    "minus": ("np.sum(m - h)", "a bool array minus a bool array; compare them with !="),
    "minus_a_bool": ("np.sum(m - q)", "a bool array minus a bool; compare them with !="),
    "negative": ("np.sum(-m)", "unary - on a bool array; negate it with ~"),
    "index_by_rint": ("w[np.rint(q)]", "an index is not an integer"),
    # 커널이 조건 배열이나 bool 로 정한 값은 모두 조건 배열과 더할 수 없습니다.
    **{f"plus_{name}": (f"np.sum(({body}) + m)", _ARRAY_PLUS_ARRAY) for name, body in CONDITIONS.items()},
    **{f"plus_a_bool_by_{name}": (f"np.sum(m + ({body}))", _ARRAY_PLUS_BOOL) for name, body in BOOLS.items()},
}

#: 몇몇 값입니다. 시나리오 0 의 시점 0 입니다. 두 경로가 함께 달라지는 것을 막습니다.
EXPECTED = {
    "c_times": [2.0, 6.0, 2.0, 8.0, 5.0, 2.0, 1.0, 600.0, 0.2],
    "c_abs": [3.0, 8.0, 1.0, 8.0, 6.0, 3.0, 0.0, 900.0, 0.3],
    "c_max_along": [3.0, 8.0, 1.0, 8.0, 6.0, 3.0, 0.0, 900.0, 0.3],
    "c_whole": [3.0, 8.0, 1.0, 8.0, 6.0, 3.0, 0.0, 900.0, 0.3],
    "c_full": [4.0, 9.0, 0.0, 8.0, 7.0, 3.0, 0.0, 1200.0, 0.4],
    "c_array_of_bools": [3.0, 6.0, 1.0, 8.0, 6.0, 2.0, -1.0, 900.0, 0.3],
    "a_sqrt": [3.0, 6.0, 11.0, 6.0, 3.0, 0.0, 900.0, 0.3],
    "a_rint": [3.0, 6.0, 11.0, 6.0, 3.0, 0.0, 900.0, 0.3],
    "a_square": [3.0, 6.0, 11.0, 6.0, 3.0, 0.0, 900.0, 0.3],
    "a_power_operator": [4.0, 8.0, 14.0, 7.0, 3.0, 0.0, 1200.0, 0.4],
    "a_floor_divide": [3.0, 6.0, 11.0, 6.0, 3.0, 0.0, 900.0, 0.3],
    "a_where_of_numbers": [3.0, 6.0, 11.0, 6.0, 3.0, 0.0, 900.0, 0.3],
    "b_where": [2.0, 1.0, -1.0, 0.5, 9.0, 0.0],
    "b_max_of_either": [2.0, 1.0, -1.0, 0.5, 9.0, 0.0],
    "b_item_of_either": [2.0, 1.0, -1.0, 0.5, 9.0, 0.0],
    "b_item_of_whole": [2.0, 1.0, -1.0, 0.5, 9.0, 0.0],
    "b_abs": [2.0, 1.0, -1.0, 0.5, 9.0, 0.0],
    "n_sign": [2.0, 1.0, -1.0, 0.5, 9.0],
    "n_maximum": [2.0, 1.0, -1.0, 0.5, 9.0],
    "n_clip": [2.0, 1.0, -1.0, 0.5, 9.0],
    "x_sqrt": [2.0, 1.0, -1.0, 0.1],
    "v_declared_numbers": [18.0],
    "v_declared_number": [4.5],
    "v_through_a_function": [11.0],
    "v_through_a_name": [4.0],
    "v_item_with_an_array": [5.0],
    "v_item_inline": [5.0],
    "v_item_of_abs": [5.0],
    "v_largest_with_an_array": [8.0],
    "v_where_with_an_array": [5.0],
    "v_abs_of_a_bool": [5.0],
    "v_choice_of_items": [5.0],
    "v_choice_with_a_number": [9.0],
    "v_choice_by_a_constant": [5.0],
    "v_either_item": [5.0],
    "v_largest_item": [5.0],
    "v_number_and_then_item": [9.0],
    "v_real_and_then_item": [9.0],
    "v_bool_and_then_item": [5.0],
    "v_false_and_then_item": [5.0],
    "v_integer_and_then_a_bool": [9.0],
    "v_sum_and_then_a_bool": [4.0],
    "v_bool_kept_by_a_function": [7.0],
    "v_array_of_a_number_name": [15.0],
    "v_items_combined_by_bits": [5.0],
    "v_items_and_true": [2.0],
    "v_item_combined_in_place": [5.0],
    "v_copied_name": [12.0],
    "v_item_added_in_place": [13.0],
    "v_items_added_in_a_loop": [3.0],
    "v_arrays_added_in_place": [14.0],
    "v_item_as_a_step": [3.0],
    "v_item_as_an_index": [4.5],
    "v_item_through_functions": [5.0],
    "v_largest_of_bools": [14.0],
    "v_clipped_bool": [7.0],
    "v_polyval_of_bools": [14.0],
    "v_array_of_a_constant_choice": [0.0],
    "v_array_of_a_mixed_choice": [7.0],
    "v_array_of_the_largest_bool": [26.0],
    "v_array_times_the_largest_bool": [23.0],
    "v_negative_array_of_bools": [-4.0],
    "v_items_changed_in_place": [4.0],
    "v_item_of_numbers_and_then_a_bool": [3.0],
    "v_item_of_numbers_or_a_bool": [7.0],
    "v_array_times_a_mixed_name": [5.0],
    "v_number_into_conditions": [4.0],
    "v_number_argument_given_a_bool": [5.0],
    "v_conditions_added_in_place": [2432.0],
    "v_conditions_changed_in_place": [202.0],
    "v_choice_by_a_folded_condition": [6.0],
    "v_choice_in_place_by_a_folded_condition": [6.0],
    "v_logic_by_a_folded_condition": [6.0],
    "v_branch_never_taken": [6.0],
    "v_function_with_a_constant_argument": [6.0],
}


def _program(name: str, expression: str, uses: tuple[str, ...]) -> str:
    """`R` 에 식을 두고 쓰는 꼴마다의 값을 배열로 돌려주는 시간 메서드입니다."""
    body = f"{_NAMES}R = {expression}\nreturn np.array([{', '.join(uses)}])\n"
    head = f"def {name}(self, t: int) -> Annotated[Array[np.float64], Shape({len(uses)})]:\n"
    return head + textwrap.indent(body, "    ")


def _named(name: str, body: str) -> str:
    return f"def v_{name}(self, t: int) -> float:\n" + textwrap.indent(f"{_NAMES}{body}\n", "    ")


def _programs() -> list[str]:
    return [
        *(_named(name, body) for name, body in NAMED.items()),
        *(_program(f"c_{name}", expression, CONDITION_USES) for name, expression in CONDITIONS.items()),
        *(_program(f"a_{name}", expression, NUMBER_USES) for name, expression in NUMBERS.items()),
        *(_program(f"b_{name}", expression, BOOL_USES) for name, expression in BOOLS.items()),
        *(_program(f"n_{name}", expression, WHOLE_USES) for name, expression in WHOLES.items()),
        *(_program(f"x_{name}", expression, REAL_USES) for name, expression in REALS.items()),
    ]


def _model(folder: Path, definitions: list[str]) -> type:
    path = folder / "model.py"
    path.write_text(f"{_HEAD}\nclass Model(Uju):\n{textwrap.indent(''.join(definitions), '    ')}\n", encoding="utf-8")
    return load_source(path).Model


def test_the_cases_cover_every_numpy_function_and_array_method() -> None:
    """어휘에 함수를 더하면 여기에도 bool 을 넣은 식을 더해야 합니다."""
    groups = (CONDITIONS, NUMBERS, BOOLS, WHOLES, REALS, {name: body for name, (body, _) in REFUSED.items()})
    text = " ".join(expression for group in groups for expression in group.values())
    functions = {name.removeprefix("numpy.") for name in FUNCTIONS if name.startswith("numpy.")}
    assert functions - set(re.findall(r"np\.(\w+)\(", text)) == set()
    assert ARRAY_METHODS - set(re.findall(r"[\w)\]]\.(\w+)\(", text)) == set()


@pytest.mark.parametrize("lanes", [1, 4])
@pytest.mark.parametrize("check", [True, False], ids=["check", "run"])
def test_the_kernel_and_the_interpreter_agree(lanes: int, check: bool, tmp_path: Path, build_dir) -> None:
    model_cls = _model(tmp_path, [_DEFINITIONS, *_programs()])
    compiled = Compiled(model_cls, build_dir, lanes=lanes, check=check)
    assert not compiled.excluded
    for prepared in (False, True):
        assert_same_values(compiled, [scenarios(model_cls, 5, months=2)], rtol=RTOL, prepared=prepared)


def test_type_inference_and_the_kernel_decide_the_same_kind(tmp_path: Path) -> None:
    """추론이 bool 로 정한 값은 커널도 bool 로, 수로 정한 값은 수로 정합니다. 해석기는 추론을 따릅니다.

    커널이 bool 로 정하는지는 조건 배열과의 `+` 를 거절하는지로 확인합니다(:data:`REFUSED` 의 `plus_…`).
    """
    model_cls = _model(tmp_path, [_DEFINITIONS, *_programs()])
    view = build_model_ir(model_cls).view(None)
    plan = build_plan(
        view, model_spec(model_cls), [name for name in view.definitions if name[1] == "_"], full_arrays=True
    )

    def kinds(prefix: str, group: dict[str, str]) -> set[str | None]:
        found = (plan.inferences[f"{prefix}_{name}"].locals["R"] for name in group)
        return {own.item if own.kind == "array" else own.kind for own in found}

    assert kinds("c", CONDITIONS) == {"bool"}
    assert kinds("b", BOOLS) == {"bool"}
    assert kinds("a", NUMBERS) <= {"int", "float"}
    assert kinds("n", WHOLES) <= {"int", "float"}


def test_a_bool_through_numpy_counts_as_zero_or_one(tmp_path: Path) -> None:
    model_cls = _model(tmp_path, [_DEFINITIONS, *_programs()])
    evaluator = Evaluator(build_model_ir(model_cls), scenarios(model_cls, 1)[0]())
    found = {name: np.asarray(evaluator.read_at(name, 0)).ravel().tolist() for name in EXPECTED}
    assert found == {name: pytest.approx(values, rel=RTOL) for name, values in EXPECTED.items()}


@pytest.mark.parametrize("name", REFUSED)
def test_a_condition_array_where_numpy_differs_is_refused(name: str, tmp_path: Path) -> None:
    body, message = REFUSED[name]
    program = "def value(self, t: int) -> float:\n" + textwrap.indent(f"{_NAMES}return {body} + 0.0\n", "    ")
    model_cls = _model(tmp_path, [_DEFINITIONS, program])
    plan = build_plan(build_model_ir(model_cls).view(None), model_spec(model_cls), ["value"], full_arrays=True)
    with pytest.raises(CompileError, match=re.escape(message)):
        Program(plan, lanes=1, check=True).source()
