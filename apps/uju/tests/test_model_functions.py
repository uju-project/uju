"""모델이 `def` 로 쓴 함수를 정의에서 부르는 코드를 확인합니다."""

from __future__ import annotations

import sys
import textwrap
from pathlib import Path

import pytest
from irmodels import load_source
from kernelvalues import Compiled, assert_same_values, scenarios

from uju.compiler.failures import CompileError
from uju.compiler.kernel.artifact import KernelError
from uju.compiler.kernel.host import Host
from uju.compiler.kernel.program import Program
from uju.ir.interpret import Evaluator
from uju.ir.model import build_model_ir

RTOL = 1e-13

_HEAD = """
import functools
import math
from typing import Annotated

import numpy as np

from uju import *
from uju import finance
"""

FUNCTIONS = '''
SCALE = 1.25

def scaled(x, by=2.0):
    """매개변수의 기본값과 이름으로 넘기는 인자를 씁니다."""
    return x * by

def survival(q: float, months: int) -> float:
    total = 1.0
    for _ in range(months):
        total *= 1.0 - q
    return total

def between(x, low, high):
    if x < low:
        return low
    if x > high:
        return high
    return x

def positive(x):
    x = max(x, 0)
    x = x * SCALE
    return x

def both(x):
    return survival(positive(x) * 0.01, 3) + scaled(x)

def cube_root(target, guess=0.1):
    x = guess
    for _ in range(200):
        error = x * x * x - target
        if abs(error) < 1e-12:
            break
        x -= error / (3.0 * x * x)
    return x

def factor_of(kind):
    if kind == "A":
        return 1.0
    return 2.0

def whole_or_half(n):
    if n > 3:
        return n
    return 0.5

def weights(n):
    w = np.arange(n) + 1.0
    return w / w.sum()

def tail(x, start):
    return x[start:]

def smooth(x):
    y = np.copy(x)
    for i in range(1, len(x)):
        y[i] = 0.5 * y[i - 1] + 0.5 * x[i]
    return y

def shares(x):
    x = x / np.sum(x)
    x[0] += 1.0
    return x

def filled(x, n):
    out = np.zeros(n)
    out[:] = x
    return out

def same(x):
    return x

def moved(x, by):
    if by == 0:
        return x
    return x + by

def halved_until(x, low):
    n = 0
    while x > low:
        x = x // 2
        n = n + 1
    return n

def discount_factor(rate, periods, due=True):
    return finance.discount_factor(rate, periods * 0.5) * (2.0 if due else 1.0)

def annuity_value(rate, periods, due=True):
    return rate * periods + (1.0 if due else 0.0)

def label(n):
    return "T" + num_to_text(n)

def limited(x):
    if x > 3:
        raise RuntimeError("the value is too large")
    return x * 2.0
'''

#: 실수 하나를 돌려주는 본문입니다. `s` 는 시나리오마다 다른 정수입니다.
PROGRAMS = {
    "numbers": "return scaled(s + t * 0.5) + scaled(by=s, x=t) + scaled(t)",
    "loop": "return survival(0.01 * s, t) + survival(0.01, s) + survival(0.01 * t, 12)",
    "early_return": "return between(s, 2, 4) / between(t * 1.0, 1.5, 3.0)",
    "parameter_assigned": "return positive(s - 3) + positive(t - 2)",
    "function_in_function": "return both(s) + both(t)",
    "iteration": "return cube_root(s * 1.0) + cube_root(t + 1.0, 0.5)",
    "text": 'return factor_of("A" if t > 1 else "B") + factor_of("A")',
    "int_or_float": "return whole_or_half(s) + whole_or_half(t)",
    "array": "x = np.arange(5) * 1.5 + s\nreturn np.sum(scaled(x[::-1]) * weights(5)) + scaled(x[1])",
    "length_at_run_time": "x = np.arange(9) * 1.5 + s\ny = tail(x, t)\nreturn y.sum() + tail(y * 2.0, 3).max() + len(y)",
    "copied_array": "x = np.arange(5) * 1.5 + s\ny = smooth(x)\ny[1] += t\nreturn y @ x + smooth(smooth(x) + 1.0)[4]",
    "array_parameter_assigned": "x = np.arange(5) * 1.5 + s\nreturn shares(x) @ np.arange(5) + x.sum()",
    "constant_length": "return filled(s, 5).sum() + filled(t, 3) @ weights(3)",
    "argument_returned": "x = np.arange(5) * 1.5 + s\ny = same(x)\nreturn y @ x",
    "returned_argument_changed": "x = np.arange(5) * 1.5 + s\nx = moved(x, t // 2)\nx[0] = 5.0\nreturn x @ np.arange(5) + x[0]",
    "same_name_as_a_library_function": "return discount_factor(0.05, t + 1.0) + annuity_value(0.03, 10) + finance.annuity_value(0.03, 10) * s",
    "called_after_every_scenario_left": """
        x = 0.0
        for i in range(5):
            if s < 10:
                break
            x += halved_until(t * 100, 3) + sum(moved(np.arange(3), i))
        return x
    """,
    "different_scenarios": """
        x = 0.0
        if s > 2:
            x = cube_root(s * 1.0)
        elif s == 1:
            x = limited(t)
        else:
            x = limited(s)
        return x
    """,
    "condition_and_index": "x = np.arange(9) * 1.5\nreturn x[between(s, 2, 4)] if scaled(s) > 5 else x[between(t, 1, 2)]",
    "earlier_time": "return 1.0 if t == 0 else scaled(self.earlier_time(t - 1), 0.99) + s",
    "text_from_the_host": """
        total = 0.0
        for i in range(3):
            if label(i) == "T1":
                total += s
        return total
    """,
    "property": "return self.start * s",
}

_PROPERTY = """
@property
def start(self) -> float:
    return survival(0.02, 5) + limited(1.5) + (1.0 if label(3) == "T3" else 0.0)
"""


def _definition(name: str, body: str) -> str:
    return f"def {name}(self, t: int) -> float:\n" + textwrap.indent(textwrap.dedent(body).strip(), "    ") + "\n"


def _model(folder: Path, functions: str, *definitions: str) -> type:
    body = textwrap.indent("\n".join(definitions), "    ")
    path = folder / "model.py"
    path.write_text(f"{_HEAD}\n{functions}\n\nclass Model(Uju):\n{body}\n", encoding="utf-8")
    return load_source(path).Model


@pytest.mark.parametrize("lanes", [1, 4])
@pytest.mark.parametrize("check", [True, False], ids=["check", "run"])
def test_calls_match_python(lanes: int, check: bool, tmp_path: Path, build_dir) -> None:
    programs = [_definition(name, f"s = self.scenario_id\n{textwrap.dedent(body)}") for name, body in PROGRAMS.items()]
    model_cls = _model(tmp_path, FUNCTIONS, _PROPERTY, *programs)
    compiled = Compiled(model_cls, build_dir, lanes=lanes, check=check)
    assert not compiled.excluded
    for prepared in (False, True):
        assert_same_values(compiled, [scenarios(model_cls, 5, months=4)], rtol=RTOL, prepared=prepared)


def test_functions_of_another_module_are_called(tmp_path: Path, build_dir, monkeypatch) -> None:
    package = tmp_path / "farmmodel"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "tools.py").write_text("RATE = 0.5\n\ndef half(x):\n    return x * RATE\n", encoding="utf-8")
    source = f"{_HEAD}\nfrom . import tools\nfrom .tools import half as halved\n\nclass Model(Uju):\n"
    body = _definition("v", "return tools.half(self.scenario_id) + halved(t)")
    (package / "model.py").write_text(source + textwrap.indent(body, "    "), encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    try:
        from farmmodel.model import Model

        assert not build_model_ir(Model).rejections()
        assert_same_values(Compiled(Model, build_dir, lanes=1), [scenarios(Model, 3, months=4)], rtol=RTOL)
    finally:
        for name in [name for name in sys.modules if name.startswith("farmmodel")]:
            del sys.modules[name]


def test_one_c_function_serves_calls_with_the_same_types(tmp_path: Path, build_dir) -> None:
    calls = "return scaled(t * 1.0) + scaled(t * 2.0) + scaled(t * 3.0, 5.0) + scaled(t)"
    compiled = Compiled(_model(tmp_path, FUNCTIONS, _definition("v", calls)), build_dir, lanes=1)
    assert Program(compiled.plan).source().count("static double f_scaled_") == 2


def test_a_failure_names_the_function(tmp_path: Path, build_dir) -> None:
    model_cls = _model(tmp_path, FUNCTIONS, _definition("v", "return limited(self.scenario_id)"))
    compiled = Compiled(model_cls, build_dir, lanes=4)
    frame = Host(compiled.model_ir, compiled.layout).frame(scenarios(model_cls, 1)[0]())
    with pytest.raises(KernelError, match=r"the value is too large at limited \(line \d+, t=0, scenario 4\)"):
        list(compiled.artifact.run(frame, range(5)))


# =============================================================================
# 받지 않는 함수
# =============================================================================


@pytest.mark.parametrize(
    ("function", "message"),
    [
        ("def f(x):\n    return f(x - 1) if x > 0 else 0.0", "a function cannot call itself"),
        ("def g(x):\n    return f(x)\ndef f(x):\n    return g(x)", "a function cannot call itself"),
        ("def f(x):\n    if x > 0:\n        return 1.0", "must return a value on every path"),
        ("def f(x):\n    raise RuntimeError('no')", "must return a value on every path"),
        ("def f(x):\n    return", "return without a value in a function"),
        ("def f(*x):\n    return 1.0", "write the parameter x without *"),
        ("def f(x, y=[1]):\n    return x", "the default of y must be a number or string constant"),
        ("def f(x, y):\n    return x", "missing a required argument: 'y'"),
        ("f = lambda x: x + 1", "write it with def"),
        ("@functools.cache\ndef f(x):\n    return x", "function that is not allowed f"),
        ("def twice(g):\n    return lambda x: g(g(x))\n\nf = twice(abs)", "write it with def"),
        (
            "def half(x):\n    return x * 0.5\n\nf = functools.wraps(half)(lambda x: 2 * half(x))",
            "has no decorator",
        ),
        ("def f(x):\n    return self.v(0)", "a function reads its arguments only"),
        ("def f(x):\n    return return_value()", "a function reads its arguments only"),
        ("def f(x):\n    try:\n        return 1 / x\n    except ValueError:\n        return 0", "try in a function"),
        ("def f(x):\n    y = np.ones(3)\n    x[0] = 1.0\n    return y[0]", "write to the argument x of a function"),
        ("def f(x):\n    return x.nothing[{}]", "dict expression"),
    ],
)
def test_functions_outside_the_grammar_are_rejected(function: str, message: str, tmp_path: Path) -> None:
    model_cls = _model(tmp_path, function, _definition("v", "return f(t)"))
    assert any(message in rejection.describe() for rejection in build_model_ir(model_cls).rejections())


def test_a_rejection_points_into_the_function_once(tmp_path: Path) -> None:
    function = "def g(x):\n    return [x]\n\ndef f(x):\n    return g(x) + g(x)"
    model_cls = _model(tmp_path, function, _definition("v", "return f(t) + g(t)"))
    (rejection,) = build_model_ir(model_cls).rejections()
    assert (rejection.name, rejection.form) == ("g", "list expression")


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("x = np.ones(3)\nreturn added(x)[0]", "copy it first with np.copy"),
        ("x = np.ones(3)\ny = same(x)\ny[0] = 2.0\nreturn x[0]", "copy it first with np.copy"),
        ("return number_or_array(t)", "a number in one place and an array in another"),
    ],
)
def test_calls_that_cannot_be_compiled_are_refused(body: str, message: str, tmp_path: Path, build_dir) -> None:
    functions = """
def added(x):
    x += 1.0
    return x

def same(x):
    return x

def number_or_array(x):
    if x > 1:
        return np.zeros(3)
    return 1.0
"""
    with pytest.raises(CompileError, match=message):
        Compiled(_model(tmp_path, functions, _definition("v", body)), build_dir, lanes=1)


def test_python_refuses_a_change_to_an_argument(tmp_path: Path) -> None:
    """함수가 다른 정의의 값을 바꾸지 못하게, 해석기도 배열을 읽을 수만 있게 넘깁니다."""
    function = "def added(x):\n    x += 1.0\n    return x"
    model_cls = _model(tmp_path, function, _definition("v", "return added(np.ones(3))[0]"))
    evaluator = Evaluator(build_model_ir(model_cls), model_cls(projection_months=2))
    with pytest.raises(ValueError, match="read-only"):
        evaluator.read_at("v", 0)
