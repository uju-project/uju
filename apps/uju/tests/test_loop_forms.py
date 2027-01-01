"""범위를 돌며 모으는 식(`sum(… for i in range(…))`)과 `continue`, 연쇄 비교를 파이썬과 같은 값으로 계산하는지 확인합니다."""

from __future__ import annotations

import textwrap
from pathlib import Path

import numpy as np
import pytest
from irmodels import load_source
from kernelvalues import Compiled, assert_same_values, scenarios

from uju.compiler.failures import CompileError
from uju.ir.interpret import Evaluator
from uju.ir.model import build_model_ir

RTOL = 1e-13

_HEAD = """
from typing import Annotated

import numpy as np

from uju import *

def grown(x, k):
    x = x * k
    y = x + 1
    y[0] = 5 * k
    return y

def discounted(flows, rate):
    return sum(flows[k] / (1.0 + rate) ** k for k in range(len(flows)))
"""

_DEFINITIONS = """
def flow(self, t: int) -> float:
    return 1.5 * t + self.scenario_id

@property
def weight(self) -> Annotated[Array[np.float64], Shape(4)]:
    return np.array([0.5 * i for i in range(4)])

@property
def counts(self) -> Annotated[Array[np.int64], Shape(4)]:
    return np.arange(4) * 3 - 2

@property
def fixed(self) -> float:
    total = sum(0.5 * i for i in range(5)) + min(self.weight[i] for i in range(1, 4))
    return total + max((1.0 for i in range(3) if num_to_text(i) == "2"), default=-1.0)
"""

#: 실수 하나를 돌려주는 본문입니다. `s` 는 시나리오마다 다른 정수이고 `w` 는 배열입니다.
PROGRAMS = {
    "sum": "return sum(self.flow(k) for k in range(t + 1)) + sum(k for k in range(t)) / 2 + self.fixed",
    "sum_with_condition": "return sum(w[k] * s for k in range(4) if k != 1 if w[k] < s) + sum(1 for k in range(9) if k < s)",
    "sum_of_conditions": "return sum(self.flow(k) > 3.0 for k in range(t + 1)) * 0.5",
    "range_per_scenario": "return sum(w[k] + s for k in range(s - 1)) + sum(k * 1.5 for k in range(s, 0, -2))",
    "nested": "return sum(sum(w[j] * i for j in range(i)) for i in range(4)) + sum(sum(w[j] for j in range(s)) for i in range(t) if i < s - 2)",
    "smallest": "return min(abs(k - s * 1.5) for k in range(5)) + max(w[k] - k * k for k in range(t + 1) if k < 4)",
    "default": "return max((w[k] for k in range(4) if w[k] > s * 0.4), default=-1.0) + min((k for k in range(t)), default=7)",
    "any": "return (1.0 if any(self.flow(k) > 8.0 for k in range(t + 1)) else 2.0) + (1.0 if any(k == t for k in range(3)) else 2.0)",
    "all": "return (1.0 if all(w[k] > 0.3 * s for k in range(1, 4)) else 2.0) + (1.0 if all(k < t for k in range(s)) else 2.0)",
    "stops_at_the_first": "return 1.0 if any(k >= 3 or w[k] > 0.4 * s for k in range(9)) else 0.0",
    "only_where_needed": "return 1.0 if s > 2 and t > 0 and min(w[k] for k in range(min(t, s - 2))) >= 0 else 0.0",
    "array": "x = np.array([w[k] * s + t for k in range(4)])\nx[0] += 0.25\nreturn x @ w + np.max([k - s for k in range(3)])",
    "rows": "x = np.array([w * k + s for k in range(3)])\nreturn np.sum(x, axis=0) @ w + x[2, 1]",
    "function": "return discounted(w + s, 0.03) + discounted(w, 0.01 * t)",
    "text": 'return sum(s * (1.0 if num_to_text(k) == "2" else 0.5) for k in range(t + 1) if k != 1)',
    "text_in_any": 'found = any(num_to_text(k) == "2" for k in range(t))\nreturn s * 2.0 if found else s * 1.0',
    "text_in_a_returned_any": 'return any(num_to_text(k) == "2" for k in range(t + 1)) + s * 1.0',
    "text_in_default": "return min((text_length(num_to_text(k)) for k in range(t - 1)), default=text_to_num(num_to_text(t + 7))) + s",
    "text_in_a_loop": """
        total = 0
        for i in range(3):
            total += max(s * text_length(num_to_text(k * 9)) for k in range(t % 4, 5)) * i
        return total * 1.0
    """,
    "loop_condition": """
        n = 0
        while sum(w[k] for k in range(4)) * n < s * 3 + t:
            n += 1
        return n * 1.0
    """,
    "chained": "return 1.0 if 0 < t < 3 else (2.0 if 1 <= s <= 3 < 4 else 3.0)",
    "annotated": "x: float = 0.0\nn: int = t\nx += n * s\nreturn x",
    "continue_in_for": """
        x = 0.0
        for i in range(8):
            if i % 2 == 0:
                continue
            if i == s:
                x += 100.0
                continue
            x += i
        return x
    """,
    "continue_in_while": """
        x = 0.0
        i = 0
        while i < 10:
            i += 1
            if i > t + 2:
                if i > 6 + s:
                    break
                x += 0.5
                continue
            elif i == 2:
                x += 7.0
                if s > 2:
                    x -= 1.0
                else:
                    continue
                continue
            x = x * 1.5 + i
        return x
    """,
    "continue_in_every_branch": """
        x = 0.0
        for i in range(5):
            if i < s:
                x += i
                continue
            else:
                x -= 1.0
                continue
        return x
    """,
}


def _definition(name: str, body: str) -> str:
    return f"def {name}(self, t: int) -> float:\n" + textwrap.indent(textwrap.dedent(body).strip(), "    ") + "\n"


def _model(folder: Path, *definitions: str) -> type:
    body = textwrap.indent("\n".join([_DEFINITIONS, *definitions]), "    ")
    path = folder / "model.py"
    path.write_text(f"{_HEAD}\nclass Model(Uju):\n{body}\n", encoding="utf-8")
    return load_source(path).Model


def _with_names(body: str) -> str:
    return f"s = self.scenario_id\nw = self.weight\n{textwrap.dedent(body)}"


@pytest.mark.parametrize("lanes", [1, 4])
@pytest.mark.parametrize("check", [True, False], ids=["check", "run"])
def test_forms_match_python(lanes: int, check: bool, tmp_path: Path, build_dir) -> None:
    model_cls = _model(tmp_path, *(_definition(name, _with_names(body)) for name, body in PROGRAMS.items()))
    compiled = Compiled(model_cls, build_dir, lanes=lanes, check=check)
    assert not compiled.excluded
    for prepared in (False, True):
        assert_same_values(compiled, [scenarios(model_cls, 5, months=5)], rtol=RTOL, prepared=prepared)


@pytest.mark.parametrize("name", ["min", "max"])
def test_nothing_to_choose_from_fails_like_python(name: str, tmp_path: Path, build_dir) -> None:
    body = f"return {name}(k * 1.0 for k in range(3) if k > self.scenario_id)"
    model_cls = _model(tmp_path, _definition("v", body))
    compiled = Compiled(model_cls, build_dir, lanes=4)
    assert_same_values(compiled, [scenarios(model_cls, 4, months=2)], rtol=RTOL)
    with pytest.raises(ValueError, match="iterable argument is empty"):
        Evaluator(compiled.model_ir, scenarios(model_cls, 4)[2]()).read_at("v", 0)


def test_a_plain_sum_adds_from_left_to_right(tmp_path: Path) -> None:
    """파이썬의 `sum` 은 실수의 반올림 오차를 고칩니다. C 커널과 값을 맞추려고 해석기도 고치지 않고 더합니다."""
    model_cls = _model(tmp_path, _definition("v", "return sum(0.1 for k in range(10))"))
    value = Evaluator(build_model_ir(model_cls), model_cls(projection_months=2)).read_at("v", 0)
    assert value == np.cumsum(np.full(10, 0.1))[-1] != sum([0.1] * 10)


# =============================================================================
# 정수와 실수를 섞은 배열
# =============================================================================


@pytest.mark.parametrize(
    "body",
    [
        "x = np.arange(4) * (1.5 if s > 2 else 0)\nx[0] += 0.75\nreturn np.sum(x)",
        "x = np.arange(4) * sum(1.5 for k in range(4) if s > 2)\nx[1:] = w[1:]\nreturn np.sum(x)",
        "x = self.counts * (1.5 if s > 2 else 0)\nx[0] = 0.75\nx /= 2\nreturn np.sum(x)",
        "x = np.full(4, 1.5 if s > 2 else 3)\nx /= 2\nreturn np.sum(x)",
        "x = np.array([1.5 if s > 2 else k for k in range(4)])\nx[1] = 0.5\nreturn np.sum(x)",
        "x = np.where(w > s, self.counts, 1.5 if s > 2 else 1)\nx[1] = 0.5\nreturn np.sum(x)",
        "x = np.arange(4) + 1\nif s > 2:\n    x = x * 0.5\nreturn np.sum(x // (t * 0.5)) if t > 0 else np.sum(x)",
        "x = self.counts\nfor k in range(3):\n    x = x * 0.5 if k < 2 else x + s\nreturn np.sum(x)",
        "return np.sum(np.minimum(self.counts // (0.5 if s > 9 else 0), 5.0))",
        "return np.sum(grown(self.counts, 1.5 if s > 2 else 0)) + np.sum(grown(self.counts, s))",
    ],
)
def test_an_array_that_may_hold_integers_is_a_float_array(body: str, tmp_path: Path, build_dir) -> None:
    """어떤 시나리오에서만 정수인 배열도 실수 배열로 계산합니다. 쓰는 실수의 소수점 아래를 버리지 않고, 0 으로 나누면
    무한이나 NaN 입니다.
    """
    model_cls = _model(tmp_path, _definition("v", _with_names(body)))
    compiled = Compiled(model_cls, build_dir, lanes=4)
    assert_same_values(compiled, [scenarios(model_cls, 4, months=2)], rtol=RTOL)


def test_python_keeps_integer_arrays(tmp_path: Path) -> None:
    """정수 배열만 담는 이름은 numpy 그대로입니다. 엔진은 정수 배열에 실수를 쓰는 정의를 옮기지 않지만, 문자를 계산하는
    정의는 `uju run` 도 파이썬으로 계산합니다.
    """
    body = 'x = np.zeros(2, dtype="int64")\ny = x\ny[0] = 2.7\nx[1] = x[0] * 1.5\nreturn y[0] * 10.0 + y[1]'
    model_cls = _model(tmp_path, _definition("v", body))
    assert Evaluator(build_model_ir(model_cls), model_cls(projection_months=2)).read_at("v", 0) == 23.0


# =============================================================================
# 받지 않는 코드
# =============================================================================


@pytest.mark.parametrize(
    ("body", "form"),
    [
        ("return sum([1.0, 2.0])", "form of sum"),
        ("return any(self.weight)", "form of any"),
        ("return sum((k for k in range(3)), 1.0)", "arguments of sum"),
        ("return max((k for k in range(3)), key=abs)", "arguments of max"),
        ("return sum(i * j for i in range(3) for j in range(3))", "several for clauses"),
        ("return sum(x for x in self.weight)", "iteration over something other than range"),
        ("return sum(i + j for i, j in range(3))", "several variables in for"),
        ("k = 1\nreturn sum(k for k in range(3)) + k", "variable k that is also a local name"),
        ("return np.sum([k for k in range(3) if k > 1])", "if in a list"),
        ("x = [k for k in range(3)]\nreturn x[0]", "list comprehension"),
        ("return 1.0 if 0 < t is None else 2.0", "comparison Is"),
        ("x: float\nreturn 1.0", "annotation without a value"),
        ("for i in range(3):\n    if i > 1:\n        if t > 1:\n            continue\n        t2 = 1\n    t2 = 2\nreturn 1.0", "continue inside a nested if"),
        ("for i in range(3):\n    with np.errstate(all='ignore'):\n        continue\nreturn 1.0", "continue inside with or try"),
    ],
)  # fmt: skip
def test_forms_outside_the_grammar_are_rejected(body: str, form: str, tmp_path: Path) -> None:
    rejections = build_model_ir(_model(tmp_path, _definition("v", body))).rejections()
    assert [form in rejection.form for rejection in rejections] == [True], rejections


@pytest.mark.parametrize(
    ("body", "message"),
    [
        ("return np.array([k * 1.0 for k in range(t)]).sum()", "the range of a list must be constant"),
        ("return sum(self.weight for k in range(3))[0]", "gathers numbers"),
        ("x = np.arange(4)\nif t > 2:\n    x = x * 0.5\nx += 0.75\nreturn np.sum(x)", "holds an integer array here"),
        ("x = self.counts\ny = x\nx = x + 1\nif t > 2:\n    y = y * 0.5\nx[0] = 5\ny = x\nreturn np.sum(y)", "holds an integer array here"),
    ],
)  # fmt: skip
def test_forms_that_cannot_be_compiled_are_refused(body: str, message: str, tmp_path: Path, build_dir) -> None:
    with pytest.raises(CompileError, match=message):
        Compiled(_model(tmp_path, _definition("v", body)), build_dir, lanes=4)
