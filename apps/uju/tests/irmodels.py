"""해석기와 컴파일러의 값을 비교하는 테스트들이 함께 쓰는 모델입니다.

- 정기보험 모델(`termmodel.py`)과 그 계약(:func:`term_contracts`)
- 문법의 모든 코드를 쓰는 :class:`EveryForm`
- 정기보험 모델에 정의를 무작위로 더하는 :class:`RandomModel`
"""

from __future__ import annotations

import calendar
import contextlib
import functools
import importlib.util
import inspect
import math
import random
import re
import sys
from collections.abc import Callable, Iterator, Mapping
from enum import IntEnum
from pathlib import Path
from typing import Annotated

import numpy as np
import pytest
import termmodel

from uju import (
    Array,
    Record,
    Shape,
    Uju,
    at,
    carry_into,
    num_to_text,
    put,
    return_value,
    round_half_away,
    text_array,
    text_at,
    text_left,
    text_length,
    text_mid,
)

#: 시나리오 번호마다 그 시나리오의 인스턴스를 만드는 함수입니다. 계약 하나를 나타냅니다.
Contract = Mapping[int, Callable[[], Uju]]


def load_source(path: Path):
    """파이썬 파일 하나를 import 합니다. 모듈 이름을 경로로 만들므로 이름이 같은 파일이 여럿이어도 됩니다."""
    name = re.sub(r"\W+", "_", str(path))
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# =============================================================================
# 테스트 파일에 있는 모델
# =============================================================================
def model_files() -> list[Path]:
    """모델 클래스가 있을 수 있는 파일입니다. 이 폴더의 테스트 파일과 이 모듈입니다."""
    return [Path(__file__), *sorted(Path(__file__).parent.glob("test_*.py"))]


def models_in(path: Path) -> list[type[Uju]]:
    """파일 ``path`` 가 모듈 최상위에 정의한 모델입니다."""
    module = load_source(path)
    return [
        value
        for value in vars(module).values()
        if inspect.isclass(value) and issubclass(value, Uju) and value.__module__ == module.__name__
    ]


# =============================================================================
# 정기보험 모델
# =============================================================================
def term_contracts(root: Path, source: str = termmodel.SOURCE) -> tuple[type[Uju], list[Contract]]:
    """정기보험 모델의 작업 폴더를 만들고, 모델 클래스와 계약들을 반환합니다. 계약마다 시나리오가 1 과 2 입니다.

    마지막 계약의 상품은 요율표에 없습니다. 비교하는 두 쪽이 같은 예외를 내야 합니다.
    """
    folder = termmodel.term_folder(root, source, num_scenarios=3)
    policies = {name: [*values, values[0]] for name, values in termmodel.POLICIES.items()}
    policies["PROD"][-1] = "UNKNOWN"
    folder.write_policies("P", policies)
    contracts = [
        {scenario: functools.partial(folder.model, policy_id=row, scenario_id=scenario) for scenario in (1, 2)}
        for row in range(len(policies["PROD"]))
    ]
    return folder.model_class, contracts


# =============================================================================
# 문법의 모든 코드를 쓰는 모델
# =============================================================================
class Band(IntEnum):
    LOW = 1
    HIGH = 2


STEPS = 4
LIMITS = (0.5, 2.0)


class Pair(Record):
    A: float
    B: Annotated[Array[float], Shape(3)]


class EveryForm(Uju):
    @property
    def base(self) -> float:
        """docstring 은 건너뜁니다."""
        return 1.25 * Band.HIGH + LIMITS[1]

    @property
    def count(self) -> int:
        total = 0
        for i in range(STEPS):
            total += i
        return total

    @property
    def days(self) -> int:
        return calendar.monthrange(2024, 2)[1]

    @property
    def label(self) -> str:
        return text_left(num_to_text(self.base, 2), 3) + text_mid("ABCDE", 1, 2)

    @property
    def label_len(self) -> int:
        return text_length(self.label)

    @property
    def vec(self) -> Annotated[Array[float], Shape(5)]:
        out = return_value()
        for i in range(0, 5, 2):
            out[i] = i * 0.5
        put(out, 9, 1.0)
        out[1:3] += 0.25
        return out

    @property
    def grid(self) -> Annotated[Array[float], Shape(2, 3)]:
        out = return_value()
        for i in range(2):
            for j in range(3):
                out[i, j] = i + j / 3
        return out

    @property
    def wide(self) -> Annotated[Array[float], Shape(3)]:
        return np.maximum(np.zeros(3), self.grid[1, ...] - 1.0)

    @property
    def pick(self) -> Annotated[Array[float], Shape(3)]:
        return np.where(self.wide > 0.2, self.wide, -1.0)

    @property
    def names(self) -> Annotated[Array[str], Shape(2)]:
        out = text_array(2)
        out[0] = "A"
        return out

    @property
    def first(self) -> str:
        return text_at(self.names, 0) + text_at(self.names, 5)

    @property
    def nothing(self) -> float:
        return

    @property
    def flag(self) -> bool:
        return self.count > 3 and not self.base < 0 or None

    def search(self, t: int) -> int:
        k = 0
        while k < 10:
            if at(self.vec, k) >= 1.0 or k > t:
                break
            k += 1
        return k

    def fallback(self, t: int) -> float:
        try:
            value = self.grid[t, 0]
        except IndexError:
            value = -1.0
        return value

    def guarded(self, t: int) -> float:
        with np.errstate(divide="ignore"):
            ratio = np.maximum(np.zeros(2), 1.0 / (t + 0.5))
        return min(ratio[0], 99.0)

    def check(self, t: int) -> float:
        if t > 20:
            raise RuntimeError(f"t={t:3d} 은 받지 않습니다 ({self.label!r})")
        return -self.base if t % 2 else +self.base

    def acc(self, t: int) -> float:
        if t == 0:
            return 1.0
        return round_half_away(self.acc(t - 1) * 1.01 + math.exp(-t) - math.log(1 + t), 6)

    def back(self, t: int) -> float:
        if t >= self.projection_months - 1:
            return self.acc(t)
        return 0.5 * self.back(t + 1) + self.acc(int(t // 2))

    def state(self, t: int) -> Pair:
        rec = return_value(Pair)
        if t > 0:
            carry_into(rec, self.state(t - 1))
        rec.A += self.check(t)
        rec.B[t % 3] = rec.A
        return rec

    def half(self, t: int) -> bool:
        return 0.5 * t

    def mixed(self, t: int) -> float:
        rate = self.half(t) + self.half(max(t - 1, 0))
        return rate + abs(self.state(t).A) + float(self.search(t)) + self.state(t).B[0] ** 2 - self.days // 7


# =============================================================================
# 무작위 모델
# =============================================================================
#: 정기보험 모델의 정의입니다. 무작위로 만든 정의가 읽습니다.
_TERM_PROPERTIES = ("premium", "qx", "load")
_TERM_METHODS = ("interest_rate", "mortality", "in_force", "disc", "premium_cf", "claim_cf", "pv_premium", "reserve")
_CONSTANTS = ("0.5", "1.25", "2.0", "0.01", "3.0", "-1.5", "7", "0", "1e-3")


class RandomModel:
    """모델에 더할 정의를 무작위로 만듭니다. 앞에 만든 정의와 자기 자신만 읽으므로 서로 읽는 정의는 없습니다."""

    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.properties: list[str] = list(_TERM_PROPERTIES)
        self.methods: list[str] = list(_TERM_METHODS)
        self.flags: list[str] = []
        self.vectors: list[str] = []
        self.lines: list[str] = []

    # ---- 식 --------------------------------------------------------------------------------------
    def leaf(self, locals_: list[str], timed: bool) -> str:
        rng = self.rng
        choices = ["const", "property", "property"]
        if locals_:
            choices += ["local", "local"]
        if timed:
            choices += ["t", "read", "read", "read", "past", "future", "fixed"]
        if self.vectors:
            choices.append("vector")
        if self.flags and timed:
            choices.append("flag")
        kind = rng.choice(choices)
        if kind == "const":
            return rng.choice(_CONSTANTS)
        if kind == "property":
            return f"self.{rng.choice(self.properties)}"
        if kind == "local":
            return rng.choice(locals_)
        if kind == "t":
            return "t"
        name = rng.choice(self.methods)
        if kind == "read":
            return f"self.{name}(t)"
        if kind == "past":
            return f"(self.{name}(t - 1) if t > 0 else {rng.choice(_CONSTANTS)})"
        if kind == "future":
            return f"(self.{name}(t + 1) if t < self.projection_months - 1 else 0.0)"
        if kind == "fixed":
            return f"self.{name}(min(t, {rng.randint(0, 5)}))"
        if kind == "vector":
            return f"at(self.{rng.choice(self.vectors)}, {rng.randint(-1, 5)})"
        return f"self.{rng.choice(self.flags)}(t)"

    def expr(self, depth: int, locals_: list[str], timed: bool) -> str:
        rng = self.rng
        if depth <= 0 or rng.random() < 0.3:
            return self.leaf(locals_, timed)
        a = self.expr(depth - 1, locals_, timed)
        b = self.expr(depth - 1, locals_, timed)
        form = rng.choice(["+", "-", "*", "*", "div", "min", "max", "abs", "exp", "log", "choose", "int", "round"])
        if form in ("+", "-", "*"):
            return f"({a} {form} {b})"
        if form == "div":
            return f"({a} / (1.0 + abs({b})))"
        if form in ("min", "max"):
            return f"{form}({a}, {b})"
        if form == "abs":
            return f"abs({a})"
        if form == "exp":
            return f"math.exp(min({a}, 3.0))"
        if form == "log":
            return f"math.log(1.0 + abs({a}))"
        if form == "choose":
            return f"({a} if {self.condition(depth - 1, locals_, timed)} else {b})"
        if form == "int":
            return f"float(int({a}))"
        return f"round_half_away({a}, {rng.randint(0, 4)})"

    def condition(self, depth: int, locals_: list[str], timed: bool) -> str:
        rng = self.rng
        a, b = self.expr(depth, locals_, timed), self.expr(depth, locals_, timed)
        form = rng.choice(["compare", "compare", "parity", "and", "not"])
        op = rng.choice(["<", "<=", ">", ">=", "==", "!="])
        if form == "parity" and timed:
            return f"t % {rng.randint(2, 4)} == 0"
        if form == "and":
            return f"({a} {op} {b} and {rng.choice(['t > 1', 'True', 'self.qx < 0.5'] if timed else ['True'])})"
        if form == "not":
            return f"not ({a} {op} {b})"
        return f"{a} {op} {b}"

    # ---- 정의 ------------------------------------------------------------------------------------
    def emit(self, *lines: str) -> None:
        self.lines.extend(lines)

    def add_property(self, index: int) -> None:
        name = f"rp{index}"
        self.emit("    @property", f"    def {name}(self) -> float:", f"        return {self.expr(3, [], False)}", "")
        self.properties.append(name)

    def add_vector(self, index: int) -> None:
        name = f"rv{index}"
        self.emit(
            "    @property",
            f"    def {name}(self) -> Annotated[Array[float], Shape(4)]:",
            "        out = return_value()",
            "        for i in range(4):",
            f"            out[i] = i * {self.expr(2, [], False)}",
            "        return out",
            "",
        )
        self.vectors.append(name)

    def add_read(self, index: int) -> None:
        """표를 읽는 프로퍼티를 더합니다. 키를 이어 붙이거나, 실패를 `except` 로 받거나, 반복 안에서 읽습니다."""
        rng = self.rng
        form = rng.choice(["try", "default", "loop", "text", "size"])
        prod = rng.choice(["self.prod", "self.prod + ''", '"A"', '"Z"'])
        sex = rng.choice(["self.sex", '"F"', '"X"'])
        column = rng.choice(['"QX"', '"LOAD"', '"NONE"'])
        if form == "text":
            name = f"rs{index}"
            self.emit(
                "    @property",
                f"    def {name}(self) -> str:",
                f"        if {self.condition(1, [], False)}:",
                f"            return text_left({prod} + {sex}, {rng.randint(0, 3)})",
                f"        return num_to_text({self.expr(2, [], False)}, {rng.randint(0, 3)})",
                "",
            )
            return
        name = f"rr{index}"
        if form == "loop":
            self.emit(
                "    @property",
                f"    def {name}(self) -> Annotated[Array[float], Shape(4)]:",
                "        out = return_value()",
                "        for i in range(4):",
                f"            sex = {sex} if i % 2 else 'M'",
                f"            other = {self.expr(1, [], False)}",
                f"            out[i] = self.table_lookup('rates', {prod}, sex, {column}, default=other)",
                "        return out",
                "",
            )
            self.vectors.append(name)
            return
        self.emit("    @property", f"    def {name}(self) -> float:")
        if form == "try":
            self.emit(
                "        try:",
                f"            value = self.table_lookup('rates', {prod}, {sex}, {column})",
                "        except KeyError:",
                f"            value = {self.expr(1, [], False)}",
                f"        return value * {self.expr(2, ['value'], False)}",
            )
        elif form == "default":
            self.emit(
                f"        return self.table_lookup('rates', {prod}, {sex}, {column}, default={self.expr(1, [], False)})"
            )
        else:
            self.emit(f"        return self.table_row_count('rates') + {self.expr(1, [], False)}")
        self.emit("")
        self.properties.append(name)

    def add_flag(self, index: int) -> None:
        name = f"rb{index}"
        self.emit(f"    def {name}(self, t: int) -> bool:", f"        return {self.condition(1, [], True)}", "")
        self.flags.append(name)

    def add_method(self, index: int) -> None:
        name = f"rt{index}"
        rng = self.rng
        body = rng.choice(["return", "branch", "loop", "forward", "backward", "while", "try"])
        e = self.expr
        self.emit(f"    def {name}(self, t: int) -> float:")
        if body == "return":
            self.emit(f"        return {e(3, [], True)}")
        elif body == "branch":
            self.emit(
                f"        x = {e(2, [], True)}",
                f"        if {self.condition(1, ['x'], True)}:",
                f"            x = {e(2, ['x'], True)}",
                "        else:",
                f"            x += {e(2, ['x'], True)}",
                "        return x",
            )
        elif body == "loop":
            stop = rng.choice([str(rng.randint(1, 4)), "min(t, 3) + 1"])
            self.emit(
                "        acc = 0.0",
                f"        for k in range({stop}):",
                f"            acc += {e(2, ['acc', 'k'], True)}",
                "        return acc",
            )
        elif body == "forward":
            self.emit(
                "        if t == 0:",
                f"            return {e(1, [], True)}",
                f"        return 0.5 * self.{name}(t - 1) + {e(2, [], True)}",
            )
        elif body == "backward":
            self.emit(
                "        if t >= self.projection_months - 1:",
                f"            return {e(1, [], True)}",
                f"        return 0.5 * self.{name}(t + 1) + {e(2, [], True)}",
            )
        elif body == "while":
            self.emit(
                "        k = 0",
                f"        acc = {e(1, [], True)}",
                "        while k < 3:",
                f"            acc += {e(2, ['acc', 'k'], True)}",
                "            k += 1",
                "            if acc > 10.0:",
                "                break",
                "        return acc",
            )
        else:
            sex = rng.choice(["self.sex", '"X"'])
            self.emit(
                "        try:",
                f'            value = self.table_lookup("rates", self.prod, {sex}, "QX")',
                "        except KeyError:",
                f"            value = {e(1, [], True)}",
                f"        return value * {e(2, ['value'], True)}",
            )
        self.emit("")
        self.methods.append(name)

    def source(self) -> str:
        """정기보험 모델의 끝에 정의를 더한 소스입니다."""
        steps = [self.add_property, self.add_vector, self.add_flag, self.add_read] + [self.add_method] * 4
        for index in range(self.rng.randint(6, 14)):
            self.rng.choice(steps)(index)
        head = "import math\n\nfrom uju import at, num_to_text, round_half_away, text_left\n"
        return head + termmodel.SOURCE + "\n" + "\n".join(self.lines)


@contextlib.contextmanager
def source_kept(request: pytest.FixtureRequest, source: str) -> Iterator[None]:
    """블록이 실패하면 모델의 소스를 pytest 캐시(`.pytest_cache/d/random_models/`)에 쓰고 경로를 메시지에 더합니다."""
    try:
        yield
    except AssertionError as error:
        kept = Path(request.config.cache.mkdir("random_models")) / f"{request.node.name}.py"
        kept.write_text(source, encoding="utf-8")
        pytest.fail(f"모델의 소스는 {kept} 입니다.\n{error}")
