"""배열의 함수와 연산을 커널이 numpy 와 같게 계산하는지 확인합니다."""

from __future__ import annotations

import random
import re
import textwrap
from pathlib import Path

import pytest
from irmodels import load_source
from kernelvalues import Compiled, assert_same_values, scenarios

from uju.compiler.failures import CompileError
from uju.ir.model import build_model_ir
from uju.ir.vocabulary import ARRAY_METHODS, FUNCTIONS

#: numpy 의 벡터 명령과 BLAS 는 마지막 자리가 다를 수 있습니다.
ARRAY_RTOL = 1e-13

#: 반환 타입마다의 식입니다. 실수 배열 `x`·`y`, 정수 배열 `k`, 2차원 배열 `m`, 시나리오마다 다른 정수 `s` 를 씁니다.
EXPRESSIONS: dict[str, list[str]] = {
    "float": [
        # 축 줄이기
        *("np.sum(x)", "np.sum(x * y + 1.0)", "x.sum()", "np.sum(m)", "np.prod(x)", "np.mean(x)", "np.mean(m)"),
        *("np.var(x)", "np.std(x, ddof=1)", "np.min(x) + np.max(x)", "np.max([s * 1.0, 2.0, 3.5])"),
        *("np.sum((1.0, 2.0, 3.0))", "np.sum(np.linspace(0.0, s, 300) ** 2)"),
        # 자르기
        *("np.sum(x[1:4])", "m[1].sum() + m[:, 2].sum()", "np.sum(m[1:, 1:] ** 2)", "np.sum(m[:, ::-1] * m)"),
        *("m[s % 3].sum()", "np.sum(x[: 2 + t])", "np.sum(x[2 + t :] * y[: 4 - t])", "np.prod(1.0 - x[t:] * 0.1)"),
        *("np.max(x[: t + 1])", "np.mean(x[t:])", "np.std(x[t:])", "np.sum(np.cumprod(x[t:]))"),
        *("np.sum(np.diff(x[t:]))", "np.sum(np.concatenate((x[t:], y[: t + 1])))"),
        # 곱, 보간, 스칼라
        *("x @ y", "np.dot(x, y)", "np.dot(x[t:], y[t:])", "np.dot(x, 2.0).sum()", "np.polyval(x, 0.5)"),
        *("np.interp(1.7, y, x)", "np.interp(1.7, y[: 3 + t], x[: 3 + t])", "np.interp(s, (1.0, 2.0), (1.0, 3.0))"),
        *("np.sqrt(s * 1.0) + np.exp(0.5) + np.floor(2.5)", "np.minimum(s, 3.5)", "min(np.sum(x), 3.0)"),
        *("np.sum(np.where(k > 0, x, 0.0)) / np.sum(k > 0)", "3.0 if np.any(k > 2) else 4.0"),
        "np.sum(x) if s > 2 else 0.0",
    ],
    "int": [
        *("np.argmin(x)", "np.argmax(x) + np.argmax(-x)", "np.argmax(x[t:])", "np.count_nonzero(x > 0.8)"),
        *("np.sum(x > 0.8)", "np.sum(k)", "np.prod(k + 3)", "int(np.sum(x)) + int(np.argmax(x))"),
        *("np.searchsorted(y, 1.5)", "np.searchsorted(y, 1.5, side='right')"),
        *("len(x) + x.size + m.shape[1] + m.ndim + len(m)", "len(x[t:])", "(s | 4) & 6 ^ 1"),
    ],
    "bool": ["np.any(x > 1.0)", "np.all(x > 0.0) or np.any(np.isnan(x))", "np.all(b)", "(s > 1) & (t > 0)"],
    "float, 6": [
        # 원소마다의 함수
        *("np.sqrt(x)", "np.exp(-x)", "np.log(x) + np.log1p(x) + np.log2(x) + np.log10(x) + np.expm1(x)"),
        *("np.sin(x) + np.cos(x) + np.tan(x)", "np.sinh(x) + np.cosh(x) + np.tanh(x)"),
        *("np.arcsin(x * 0.1) + np.arccos(x * 0.1) + np.arctan(x) + np.arctan2(x, y)",),
        *("np.floor(x * 3) + np.ceil(x * 3) + np.trunc(x * -3) + np.rint(x * 3)", "np.round(x, 1)"),
        *("np.round(x * 1234.5, -2)", "x.round(2)", "np.abs(x - 1.0) + abs(x - 1.5)", "np.sign(x - 0.5)"),
        *("np.square(x) + np.power(x, 3) + np.power(x, 2) + x**0.5 + x**-1", "2**x", "x**x"),
        *("np.minimum(x, y) + np.maximum(x, 1.0)", "np.clip(x, 0.2, 1.0)", "np.clip(x, None, 1.0)", "x.clip(0.5, y)"),
        *("np.where(b, x, 0.0)", "np.where(b, x, y)", "np.where(x > s * 0.3, 1.0, -1.0)", "np.where(k > 0, k, x)"),
        # 연산과 자르기
        *("x // 0.3 + x % 0.3", "x / y", "1.0 / x", "-x", "k / 2", "x[::-1]", "x[::-1] * x"),
        *("x if s > 2 else y", "x * 2 if 3 > 2 else y"),
        # 만들기, 누적, 보간
        *("np.cumsum(x)", "x.cumsum()", "np.cumprod(1.0 - x * 0.1)", "x.copy()", "np.copy(x)"),
        *("np.arange(6)", "np.arange(0.0, 3.0, 0.5)", "np.arange(6) * s * 0.5", "np.full(6, 2.5) + np.full(6, s)"),
        *("np.ones(6) * x + np.zeros_like(x) + np.ones_like(x) + np.full_like(x, 2.5)", "np.array(k, dtype=float)"),
        *("np.array(x * 3, dtype=np.int64) * 1.0", "np.concatenate((x[:4], (1.0, s)))"),
        *("np.interp(x, y, y * 2.0)", "np.interp(x * 3 - 0.5, POINTS, x[:3], left=0.0, right=-1.0)"),
        "np.polyval((1.0, -2.0, 0.5), x)",
    ],
    "int, 6": [
        *("np.cumsum(k)", "np.cumsum(b)", "np.sign(k)", "k**2", "k // 2 + k % 3", "k // 0 + k % 0"),
        *("np.minimum(k, 1)", "np.maximum(k, 0)", "np.clip(k, -1, 1)", "2 ** np.abs(k)", "np.full(6, s)"),
        "np.searchsorted((0.0, 0.5, 1.0), x)",
    ],
    "bool, 6": [
        *("np.isnan(x) | np.isfinite(x) & ~np.isinf(x)", "np.logical_and(b, k > 0)", "np.logical_not(b)", "~b"),
        *("np.logical_or(b, k) ^ np.logical_xor(b, k > 0)", "(x > 0.5) & (x < 1.5)"),
    ],
    "float, 3": ["np.sum(m, axis=1)", "m.mean(axis=1)", "m @ np.ones(4)", "m[:, 1]", "m[:, 1] * m[:, -1]"],
    "int, 3": ["np.argmin(m, axis=-1)"],
    "float, 4": [
        *("np.sum(m, axis=0)", "m.sum(axis=0)", "np.max(m, axis=0)", "np.std(m, axis=0)", "m[s % 3]"),
        *("np.array([1.0, 2.0, s]) @ m", "m[0] * WEIGHTS[0] - WEIGHTS[1]"),
    ],
    "int, 4": ["np.argmax(m, axis=0)"],
    "float, 3, 4": ["np.cumsum(m, axis=0)", "np.cumsum(m, axis=1)", "m * np.array(WEIGHTS[0])", "m - m.mean(axis=0)"],
    "float, 12": ["np.cumsum(m)"],
    "float, 5": ["np.diff(x)"],
    "float, 2, 4": ["np.diff(m, axis=0)", "np.array(WEIGHTS)", "np.array([m[0], m[1] * s])"],
    "float, 4, 3": ["m.T", "np.transpose(m)"],
    "float, 3, 3": ["np.diff(m)", "m @ m.T", "np.matmul(m, m.T)"],
    "float, 6, 3": ["np.outer(x, np.array((1.0, 2.0, 3.0)))"],
    "float, 6, 4": ["np.concatenate((m, m * 2.0), axis=0)"],
    "float, 2, 3": ["np.reshape(x, (2, 3))"],
    "float, 3, 2": ["np.reshape(x, (3, -1))"],
    "float, 2, 2": ["m[1:, ::2]"],
}

_HEAD = """
import numpy as np
from typing import Annotated
from uju import *

POINTS = (0.0, 1.0, 2.0)
WEIGHTS = ((0.5, 1.5, 2.5, 4.0), (1.0, 0.0, -1.0, 2.0))


class Pair(Record):
    totals: Annotated[Array[np.float64], Shape(4)]
    grid: Annotated[Array[np.float64], Shape(3, 4)]
    count: int


class Model(Uju):
"""

#: 식이 읽는 지역 배열입니다. `{s}` 는 시나리오마다 다른 값이거나 상수입니다.
_LOCALS = """
s = {s}
x = np.zeros(6)
y = np.zeros(6)
k = np.zeros(6, dtype=np.int64)
m = np.zeros((3, 4))
for i in range(6):
    x[i] = (i * 7 % 5) * 0.37 + s * 0.11 + 0.05 + t * 0.03
    y[i] = 1.0 + i * 0.5
    k[i] = i * 3 % 5 - 2
for i in range(3):
    for j in range(4):
        m[i, j] = i * 1.3 - j * 0.7 + s * 0.013
b = x > 0.8
"""


def _model(tmp_path: Path, definitions: list[str]) -> type:
    path = tmp_path / "arraymodel.py"
    path.write_text(_HEAD + textwrap.indent("\n".join(definitions), "    "), encoding="utf-8")
    return load_source(path).Model


def _definition(name: str, returns: str, body: str) -> str:
    return f"def {name}(self, t: int) -> {returns}:\n{textwrap.indent(body.strip(), '    ')}\n"


def _annotation(shape: str) -> str:
    """`float, 3, 4` 를 반환 주석으로 바꿉니다."""
    item, _, axes = shape.partition(", ")
    dtype = {"float": "np.float64", "int": "np.int64", "bool": "np.bool_"}[item]
    return f"Annotated[Array[{dtype}], Shape({axes})]" if axes else item


def _expression_definitions() -> list[str]:
    cases = [(returns, expression) for returns, group in EXPRESSIONS.items() for expression in group]
    return [
        _definition(f"{kind}_{number}", _annotation(returns), f"{_LOCALS.format(s=s)}\nreturn {expression}")
        for kind, s in (("lane", "self.scenario_id"), ("same", "2"))
        for number, (returns, expression) in enumerate(cases)
    ]


def test_every_numpy_function_has_an_expression() -> None:
    written = " ".join(expression for group in EXPRESSIONS.values() for expression in group)
    functions = {name.removeprefix("numpy.") for name in FUNCTIONS if name.startswith("numpy.")}
    assert functions - {"zeros"} <= set(re.findall(r"\bnp\.(\w+)", written))
    assert functions >= ARRAY_METHODS


@pytest.mark.parametrize("lanes", [1, 4])
@pytest.mark.parametrize("check", [True, False], ids=["check", "run"])
@pytest.mark.filterwarnings("ignore:divide by zero")
def test_every_expression_matches_numpy(lanes: int, check: bool, tmp_path: Path, build_dir) -> None:
    model_cls = _model(tmp_path, _expression_definitions())
    compiled = Compiled(model_cls, build_dir, lanes=lanes, check=check)
    assert not compiled.excluded
    assert_same_values(compiled, [scenarios(model_cls, 5)], rtol=ARRAY_RTOL)


# =============================================================================
# 배열을 담는 이름과 배열에 쓰기
# =============================================================================

#: 실수 하나를 돌려주는 본문입니다. `s` 는 시나리오마다 다른 정수입니다.
PROGRAMS = {
    "assigned_again": """
        x = np.arange(5) * 1.0
        for i in range(4):
            x = x * 1.1 + s
            x[i] = x[i + 1] - x[i]
        return x.sum()
    """,
    "overlapping_slices": """
        x = np.arange(5) * 1.5 + s
        x[1:] = x[:-1]
        x[:4] = x[1:] * 2.0
        x[:] = x[::-1]
        x[1:] = x[1] * 2.0
        x[...] = x[::-1] - x
        x = x[::-1]
        x += x[::-1] * 0.5
        return x @ np.arange(5)
    """,
    "different_array_per_scenario": """
        x = np.arange(5) * 1.5
        if s > 2:
            x = np.zeros(5)
            x[1] = 100.0
        else:
            x = x[::-1] + s
        return x @ np.arange(5)
    """,
    "loops_until_each_scenario_is_done": """
        x = np.ones(5)
        n = 0
        while np.sum(x) < s * 20.0:
            x = x * 1.5
            n = n + 1
        for i in range(10):
            if i >= s:
                break
            x = x + np.arange(5)
        return x.sum() + n
    """,
    "keeps_the_previous_row": """
        prev = np.ones(5)
        for k in range(4):
            cur = np.zeros(5)
            cur[1:] = prev[:-1] + prev[1:] * s
            prev = cur
        return prev @ np.arange(5)
    """,
    "swaps_two_names": """
        a = np.arange(3) * 1.0
        b = np.ones(3) * s
        for i in range(3):
            c = a
            a = b
            b = c
        return a @ np.array([1.0, 10.0, 100.0]) + b.sum()
    """,
    "reads_parts": """
        m = np.zeros((3, 4))
        m[1] = np.arange(4) + s
        m[2] += m[1] * 2.0
        m[:, 2] = np.array([1.0, 2.0, 3.0])
        row = m[1]
        turned = m.T
        return np.sum(row * row) + turned[2, 1] + turned.shape[0] + m[2, 3]
    """,
    "shape_from_a_name": """
        x = np.arange(4) * 1.0 + s
        size = len(x)
        table = np.zeros((size, 2 * size))
        for i in range(size):
            table[i, i + 1] = x[i]
        return np.sum(table) + table.shape[1] + table[2, 3]
    """,
    "length_known_at_run_time": """
        x = np.arange(6) * 1.0 + s
        y = x[t:]
        z = y * 2.0
        y = y + 1.0
        total = 0.0
        for i in range(len(z)):
            total += z[i] * y[-1 - i]
        for k in range(1, 6):
            part = x[:k] * x[k - 1]
            part = part[::-1]
            total += np.max(part) - np.mean(part) + len(part)
        return total + z.shape[0] + z.size
    """,
    "empty_array": """
        y = (np.arange(4) * 1.0 + s)[4 + t :]
        return y.sum() + np.prod(y) + len(y) + (1.0 if np.any(y > 0) else 2.0) + (1.0 if np.all(y > 0) else 2.0)
    """,
    "whole_numbers": """
        k = np.arange(5)
        k[0] = s
        k += 2
        k = k * k
        k[1:] -= t
        k[2] //= 3
        k %= 7
        return (k.sum() + k[-1]) * 1.0
    """,
    "whole_numbers_over_zero": """
        k = np.arange(5) + s
        k[1:3] //= t - 1
        k[3:] %= t - 1
        x = k * 1.0
        x[1:3] /= 4
        return k.sum() + np.sum(x // 2)
    """,
    "step_after_every_scenario_left": """
        x = np.zeros(4)
        for i in range(5):
            if s < 10:
                break
            x[:: (t + 4) // 2] = 1.0
        return x[0]
    """,
    "conditions": """
        x = np.arange(5) + s
        b = (x > 2) & (x < 6) | (x == t)
        c = ~b
        b[0] = True
        return np.sum(b) * 10.0 + np.sum(c) + (3 if b[1] else 0)
    """,
    "index_per_scenario": """
        x = np.linspace(0.0, 1.0, 11)
        y = x**2
        z = y * s
        i = np.searchsorted(x, s * 0.13)
        return y[i] + z[i - 1] + at(y, s) + np.interp(s * 0.13, x, z)
    """,
    "record_fields": """
        pair = self.pair(t)
        return np.sum(pair.grid, axis=1)[2] + pair.totals.max() + pair.count + np.sum(pair.grid[1:, 1])
    """,
    "other_definitions": """
        weights = self.weights / self.weights.sum()
        prev = self.rows(t - 1) if t > 0 else np.zeros(4)
        return np.sum(self.rows(t)[1:] * prev[:-1]) + weights @ self.rows(t)
    """,
    "text_constants": """
        names = np.array(["A", "B", "LONG TEXT"])
        grid = np.array([["A", "B"], ["C", "D"]])
        first = 1.5 if text_at(names, t) == "B" else 2.5
        return first + (3.0 if grid[1, 0] == "C" else 0.0) + (0.25 if names[2] == "LONG TEXT" else 0.0)
    """,
    "longer_text_written_later": """
        names = np.array(["A", "B"])
        names[0] = "LONGER"
        repeated = np.array(["A" for i in range(3)])
        repeated[t % 3] = "LONGER"
        return (1.5 if names[0] == "LONGER" else 2.5) + (3.0 if text_at(repeated, 1) == "LONGER" else 0.0)
    """,
    "longer_text_into_chosen_texts": """
        flags = np.array([1.0, 0.0])
        chosen = np.where(flags > 0.5, "A", "BB")
        chosen[0] = "LONGER"
        return 1.5 if chosen[0] == "LONGER" else 2.5
    """,
    "longer_text_into_copied_elements": """
        base = np.array(["A", "BB"])
        copied = np.array([base[0], at(base, 1)])
        copied[1] = "LONGER"
        repeated = np.array([at(base, i) for i in range(2)])
        repeated[t % 2] = "LONGER"
        return (1.5 if copied[1] == "LONGER" else 2.5) + (3.0 if text_at(repeated, t % 2) == "LONGER" else 0.0)
    """,
}

#: 본문들이 읽는 정의입니다.
_SHARED = """
@property
def weights(self) -> Annotated[Array[np.float64], Shape(4)]:
    return np.exp(-np.linspace(0.01, 0.05, 4) * np.arange(4))

def rows(self, t: int) -> Annotated[Array[np.float64], Shape(4)]:
    out = return_value()
    out[1:] = np.arange(3) * 1.0 + t + self.scenario_id
    return out[::-1] * 2.0 - out

def pair(self, t: int) -> Pair:
    out = return_value(Pair)
    x = np.arange(4) * 1.0 + self.scenario_id
    out.totals = x * 2.0
    out.totals[1:3] += out.totals[2:4]
    out.grid[0] = x + 1.0
    out.grid[1, 1:] = x[1:] * t
    out.grid[2] = x.sum()
    out.count = np.sum(x > 2.0)
    return out
"""


def _program(name: str, body: str) -> str:
    return _definition(name, "float", "s = self.scenario_id\n" + textwrap.dedent(body).strip())


@pytest.mark.parametrize("lanes", [1, 4])
@pytest.mark.parametrize("check", [True, False], ids=["check", "run"])
def test_names_and_writes_match_python(lanes: int, check: bool, tmp_path: Path, build_dir) -> None:
    model_cls = _model(tmp_path, [_SHARED, *(_program(name, body) for name, body in PROGRAMS.items())])
    compiled = Compiled(model_cls, build_dir, lanes=lanes, check=check)
    assert not compiled.excluded
    assert_same_values(compiled, [scenarios(model_cls, 5, months=4)], rtol=ARRAY_RTOL)


class _RandomBody:
    """길이가 4 인 배열 `a`, `b`, `c` 를 대입하고 고치는 무작위 본문입니다."""

    def __init__(self, seed: int) -> None:
        self.random = random.Random(seed)

    def source(self) -> str:
        lines = ["i = 0", "a = np.arange(4) * 1.0 + s", "b = np.ones(4)", "c = np.zeros(4)"]
        for _ in range(3):
            lines += self._block(0, in_loop=False)
        return "\n".join([*lines, self._result()])

    def _name(self) -> str:
        return self.random.choice("abc")

    def _result(self) -> str:
        return "return np.sum(a) + np.sum(b * np.arange(4)) * 3.0 + c[1] * 7.0 + c[3]"

    def _test(self) -> str:
        return self.random.choice(["s > 2", "t > 1", "i > 1", "s > i", f"{self._name()}[1] > 2.0", "s == 3"])

    def _number(self) -> str:
        name = self._name()
        return self.random.choice(["1.5", "s * 0.5", "t * 1.0", f"{name}[2]", f"{name}[i]", f"np.sum({name}[1:])"])

    def _array(self, depth: int = 0) -> str:
        chosen, name = self.random.randrange(11 if depth < 2 else 4), self._name()
        if chosen < 3:
            return name if chosen else f"{name}[::-1]"
        if chosen == 3:
            return f"(np.arange(4) * {self._number()})"
        left, right = self._array(depth + 1), self._array(depth + 1)
        if chosen < 7:
            return f"({left} {self.random.choice('+-*')} {right if chosen > 4 else self._number()})"
        return [
            f"np.where({left} > {self._number()}, {right}, {name})",
            f"(np.cumsum({left}) * 0.1)",
            f"np.minimum({left}, {self._number()})",
            f"({left} if {self._test()} else {right})",
        ][chosen - 7]

    def _block(self, depth: int, *, in_loop: bool) -> list[str]:
        return [line for _ in range(self.random.randint(1, 4)) for line in self._statement(depth, in_loop)]

    def _statement(self, depth: int, in_loop: bool) -> list[str]:
        chosen, name, op = self.random.randrange(12), self._name(), self.random.choice(["", "+", "*"])
        if chosen == 0 and depth < 2:
            return [f"if {self._test()}:", *self._indented(depth, in_loop), "else:", *self._indented(depth, in_loop)]
        if chosen == 1 and depth < 2 and not in_loop:
            return [f"for i in range({self.random.randint(1, 3)}):", *self._indented(depth, True)]
        if chosen == 2 and (in_loop or depth):
            return [f"if {self._test()}:", "    " + ("break" if in_loop else self._result())]
        if chosen < 5:
            return [f"{name} = {self._array()}"]
        line = [
            f"{name} = np.zeros(4)",
            f"{name} = {self._name()}",
            f"{name}[{self.random.randrange(4)}] = {self._number()}",
            f"{name}[i] {op}= {self._number()}",
            f"{name}[1:] {op}= {self._name()}[:-1]",
            f"{name}[...] = {self._array()}",
            f"{name} {op or '-'}= {self._array()}",
        ][chosen - 5]
        return [line]

    def _indented(self, depth: int, in_loop: bool) -> list[str]:
        return ["    " + line for line in self._block(depth + 1, in_loop=in_loop)]


@pytest.mark.parametrize("first", range(0, 60, 15))
def test_random_programs_match_python(first: int, tmp_path: Path, build_dir) -> None:
    """옮길 수 없는 본문은 거절하고, 옮긴 본문은 값이 같아야 합니다."""
    accepted = 0
    for seed in range(first, first + 15):
        folder = tmp_path / str(seed)
        folder.mkdir()
        model_cls = _model(folder, [_program("value", _RandomBody(seed).source())])
        try:
            compiled = Compiled(model_cls, build_dir, lanes=4)
        except CompileError as error:
            assert "np.copy" in str(error)
            continue
        accepted += 1
        assert_same_values(compiled, [scenarios(model_cls, 5)], rtol=ARRAY_RTOL)
    assert accepted >= 4


# =============================================================================
# 받지 않는 코드
# =============================================================================


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("x = np.arange(5) * 1.0\ny = x[1:]\nx[2] = 7.0\nreturn y.sum()", "copy it first with np.copy"),
        ("x = np.arange(5)\nif s > 2:\n    x = x[1 + t :]\nreturn x.sum() * 1.0", "would differ per scenario"),
        ("return np.arange(5)[s:].sum() * 1.0", "a slice bound that differs per scenario"),
        ("x = 0.0\nfor i in range(3):\n    x = x + np.arange(5)\nreturn x.sum()", "start from np.zeros"),
        ("return np.sum(np.ones(3) * np.ones(4))", "arrays of lengths 3 and 4 cannot be combined"),
        ("return 1.0 if np.ones(3) > 0 else 0.0", "np.any"),
        ("k = np.arange(5)\nk[1:] = 0.5 * np.arange(4)\nreturn k.sum() * 1.0", "do not fit the type of the array"),
        ("return np.ones(3).sum(axis=1)", "axis 1 is not an axis"),
        (
            "n = 3\nn = n + 1\nx = np.zeros((n, n))\nreturn x.sum()",
            "the shape of numpy.zeros must be integer constants",
        ),
        ("return np.reshape(np.ones(6)[t:], (2, 3)).sum()", "an array of a fixed length"),
        ("return max(np.ones(3), 2.0)", "use the numpy function for arrays"),
        ("return np.sum(np.array([[1.0, 2.0], [3.0]]))", "must have the same fixed length"),
        (
            "x = np.ones(4)\nfor i in range(3):\n    n = len(x)\n    x = np.ones(n)[:i]\nreturn np.sum(x)",
            "must be integer constants",
        ),
        ("return np.sum(np.ones(3) if t > 1 else np.arange(3))", "must have the same type"),
        ("x = np.ones(3) > 0\nx[1:] //= True\nreturn np.sum(x) * 1.0", "do not fit the type of the array"),
        ("x = self.weights\ny = x\ny *= 1.05\nreturn np.sum(y)", "while another name or definition still reads it (y)"),
        (
            "x = self.weights\ny = x\ny[0] = 1.05\nreturn np.sum(y)",
            "while another name or definition still reads it (y)",
        ),
        ("x = self.rows(t)[1:]\nx *= 1.05\nreturn np.sum(x)", "while another name or definition still reads it (x)"),
    ],
)
def test_code_that_cannot_be_compiled_is_refused_with_a_hint(
    body: str, message: str, tmp_path: Path, build_dir
) -> None:
    model_cls = _model(tmp_path, [_SHARED, _program("value", body)])
    with pytest.raises(CompileError, match=re.escape(message)):
        Compiled(model_cls, build_dir, lanes=4)


@pytest.mark.parametrize(
    ("expression", "form"),
    [
        ("np.ones(3).tolist()", "method tolist"),
        ("np.ones(3).sum(keepdims=True)", "keyword keepdims of numpy.sum"),
        ("np.linalg.norm(np.ones(3))", "function that is not allowed np.linalg.norm"),
        ("POINTS.sum()", "call form Attribute"),
    ],
)
def test_calls_outside_the_grammar_are_rejected(expression: str, form: str, tmp_path: Path) -> None:
    model_cls = _model(tmp_path, [_program("value", f"return {expression}")])
    (rejection,) = build_model_ir(model_cls).view().definitions["value"].rejections
    assert form in rejection.form


@pytest.mark.parametrize(
    "body",
    ["x = np.arange(6) * 1.0\nreturn np.sum(x[t:] * x[1:])", "return np.max((np.arange(2) * 1.0)[t:])"],
    ids=["lengths", "empty"],
)
def test_a_length_that_is_wrong_at_run_time_fails_like_numpy(body: str, tmp_path: Path, build_dir) -> None:
    model_cls = _model(tmp_path, [_program("value", body)])
    assert_same_values(Compiled(model_cls, build_dir, lanes=4), [scenarios(model_cls, 5)])
