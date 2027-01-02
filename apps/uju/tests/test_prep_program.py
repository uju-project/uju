"""준비 프로그램(`uju.compiler.prep`)의 값이 IR 해석기(`uju.ir.interpret`)의 값과 바이트까지 같은지 확인합니다.

모델의 정의를 모든 시점에서 두 해석기로 읽습니다. 하나는 준비 프로그램을 쓰고 하나는 쓰지 않습니다. 예외를 내면 종류가
같아야 합니다. C 로 옮기지 못한 정의는 두 쪽 모두 해석기가 계산해 항상 같으므로, C 가 계산한 읽기의 수도 함께
확인합니다.
"""

from __future__ import annotations

import calendar
import contextlib
import math
import random
import re
from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any

import numpy as np
import pandas as pd
import pytest
import termmodel
from irmodels import EveryForm, RandomModel, source_kept, term_contracts

import uju
from uju import (
    Array,
    Record,
    Shape,
    Uju,
    at,
    exact_int,
    finance,
    lane_at,
    lane_put,
    num_to_text,
    policy_field,
    return_value,
    round_away,
    round_half_away,
    round_toward_zero,
    text_array,
    text_at,
    text_left,
    text_length,
    text_mid,
    text_right,
    text_to_num,
)
from uju.compiler.plan import build_plan
from uju.compiler.prep.literals import caseless_ranges
from uju.compiler.prep.program import PrepProgram, prep_closure
from uju.compiler.prep.runner import PrepRunner
from uju.compiler.prep.tableview import _Tables
from uju.compiler.toolchain import RUNTIME_DIR, build_library
from uju.ir.interpret import UNPREPARED, Evaluator, identical
from uju.ir.model import build_model_ir
from uju.lanes import LaneWidth
from uju.spec import model_spec
from uju.tables import codes

# =============================================================================
# 비교
# =============================================================================


def _read(evaluator: Evaluator, name: str, t: int | None) -> tuple[str, Any]:
    """값의 종류와 값입니다. 예외를 내면 예외의 이름과 메시지입니다."""
    try:
        return "value", evaluator.read(name) if t is None else evaluator.read_at(name, t)
    except Exception as error:
        return type(error).__name__, str(error)


def _same(left: Any, right: Any) -> bool:
    if isinstance(left, np.ndarray) and isinstance(right, np.ndarray) and left.dtype.kind == right.dtype.kind == "O":
        # 해석기가 만드는 문자 배열의 원소는 `str` 이거나 `np.str_` 이고, 준비 프로그램이 만드는 것은 항상 `str` 입니다.
        return left.shape == right.shape and all(
            (isinstance(a, str) and isinstance(b, str) and str(a) == str(b)) or identical(a, b)
            for a, b in zip(left.ravel(), right.ravel(), strict=True)
        )
    return identical(left, right)


class Counted(PrepRunner):
    """C 가 계산한 읽기의 수를 셉니다."""

    hits = 0

    def value(self, name: str) -> Any:
        found = super().value(name)
        self.hits += found is not UNPREPARED
        return found

    def value_at(self, name: str, t: Any) -> Any:
        found = super().value_at(name, t)
        self.hits += found is not UNPREPARED
        return found


def prep_runner(model_cls: type, build_dir: Path) -> Counted:
    """시나리오와 무관한 정의를 모두 계산하는 준비 프로그램입니다.

    작업 메모리를 정해진 값으로 채우는 검사 모드로 만듭니다.
    """
    view = build_model_ir(model_cls).view()
    plan = build_plan(view, model_spec(model_cls), [], full_arrays=True)
    program = PrepProgram(plan, prep_closure(plan, list(view.definitions)), {"": 0}, check=True)
    return Counted(build_library(program.source(), build_dir, name="prep"), program.layout, view)


def prep_differences(
    model_cls: type, makers: list[Callable[[], Any]], times: range, build_dir: Path
) -> tuple[list[str], int]:
    """계약마다 모든 정의를 두 해석기로 읽습니다. 값이 다른 곳과, C 가 계산한 읽기의 수를 반환합니다."""
    model_ir = build_model_ir(model_cls)
    runner = prep_runner(model_cls, build_dir)
    lines: list[str] = []
    for make in makers:
        plain, prepared = Evaluator(model_ir, make()), Evaluator(model_ir, make())
        with runner.policy(prepared):
            # 계산이 끝나는 시점을 구할 수 없으면 시간 메서드는 해석기가 계산합니다.
            with contextlib.suppress(Exception):
                runner.set_end(prepared.loop_stop())
            for name, definition in plain.view.definitions.items():
                for t in times if definition.is_time_method else (None,):
                    kind, value = _read(plain, name, t)
                    prep_kind, prep_value = _read(prepared, name, t)
                    if kind != prep_kind or (kind == "value" and not _same(value, prep_value)):
                        lines.append(
                            f"{name}({t}): 해석기 {kind} {value!r:.60} ({type(value).__name__}), "
                            f"준비 프로그램 {prep_kind} {prep_value!r:.60} ({type(prep_value).__name__})"
                        )
    return lines, runner.hits


# =============================================================================
# 표와 문자
# =============================================================================
TEXTS = [
    "abc",
    "  12 ",
    "1_000",
    "1e5",
    "é",
    "한글",
    "ß",
    "",
    "nan",
    "inf",
    "0x10",
    "1.5e-3",
    "-0",
    "Hello World",
    "3.0",
    " 25",
    "1e400",
    "12345678901234567890",
    "x" * 40,
    "\t7\n",
    "+.5",
    "1e-30",
    "Ab",
    "a",
]
FLOATS = [
    0.1,
    1.5,
    -2.5,
    1e-5,
    123456.789,
    1e20,
    -0.0,
    0.0,
    2.675,
    1e16,
    3.0,
    0.5,
    1.005,
    float("nan"),
    7.25,
    -1e-7,
    99.99,
    1 / 3,
    -7.5,
    25.0,
    1e-300,
    4503599627370497.0,
    0.125,
    -3.0,
]
INTS = [0, 1, -3, 25, 99, 2**40, 7, -1, 3, 2, 25, 1, 0, 5, 12, 2**53 + 1, 4, 6, 8, 10, -25, 3, 2, 1]
KEYS1 = ["A", "ab", "Ab", "C", "ZZ", "a", "한", "c", "AB", "", "é", "A"] * 2
KEYS2 = [1, 2, 3, 25, 99, 1, 2, 3, 25, 0, 2, 3] * 2
COLUMNS = ["X", "x", "Y", "25", "1.5", "Q", "NOPE", "y", "K1", "K2", "TXT", "BL"] * 2
ROWS = len(TEXTS)


def random_values(seed: int, rows: int) -> dict[str, list[Any]]:
    """무작위로 만든 `VALS` 입니다. 수를 적는 여러 방법, 대소문자, 비 ASCII, 반올림의 경계 값이 섞여 있습니다."""
    rng = random.Random(seed)

    def number() -> float:
        pick = rng.random()
        if pick < 0.2:
            return float(rng.randint(-100, 100)) / rng.choice([1, 2, 4, 8, 10, 100, 1000])
        if pick < 0.3:
            return rng.choice([0.0, -0.0, 0.5, -0.5, 2.5, 1.005, 2.675, 1e16, 2.0**53, 1e-300])
        return rng.choice([-1, 1]) * 10 ** rng.uniform(-8, 22)

    def text() -> str:
        pick = rng.random()
        x = number()
        if pick < 0.15:
            return repr(x)
        if pick < 0.25:
            return f"{x:.{rng.randint(0, 6)}e}"
        if pick < 0.35:
            return rng.choice([" ", "\t", ""]) + f"{x:.{rng.randint(0, 4)}f}" + rng.choice([" ", "\n", ""])
        if pick < 0.45:
            return str(rng.randint(-(10**6), 10**6))
        if pick < 0.5:
            return rng.choice(["nan", "inf", "-Infinity", "1_0", "0x1f", "1e", ".", "+", "--1", "1e+05", "١٢"])
        letters = "aAbBzZ한글éß_ 0129"
        return "".join(rng.choice(letters) for _ in range(rng.randint(0, 12)))

    return {
        "S": [text() for _ in range(rows)],
        "F": [number() for _ in range(rows)],
        "I": [rng.randint(-1000, 1000) for _ in range(rows)],
        "K1": [rng.choice(KEYS1 + ["a", "c", "ab", "한"]) for _ in range(rows)],
        "K2": [rng.choice([*KEYS2, 4, 25]) for _ in range(rows)],
        "COL": [rng.choice([*COLUMNS, "IC", "ic", "25.0", "1.50"]) for _ in range(rows)],
    }


def write_tables(folder: Path, values: dict[str, list[Any]] | None = None) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    if values is None:
        values = {"S": TEXTS, "F": FLOATS, "I": INTS, "K1": KEYS1, "K2": KEYS2, "COL": COLUMNS}
    rows = len(values["S"])
    pd.DataFrame({"ROW": range(1, rows + 1), **values}).set_index("ROW").to_parquet(folder / "VALS.parquet")
    k1, k2, xs, ys, texts, blanks = [], [], [], [], [], []
    for i, a in enumerate(["A", "AB", "C", "한"]):
        for j, b in enumerate([1, 2, 3, 25]):
            k1.append(a)
            k2.append(b)
            xs.append(i * 1.5 + j)
            ys.append(float(i - j) / 3)
            texts.append(["foo", "Bar", "12", "1.5"][(i + j) % 4])
            blanks.append(None if (i + j) % 3 == 0 else float(i * j))
    frame = pd.DataFrame({"K1": k1, "K2": k2, "X": xs, "Y": ys, "TXT": texts, "BL": blanks})
    frame["25"] = [float(n) for n in range(len(k1))]
    frame["1.5"] = [-float(n) for n in range(len(k1))]
    frame["IC"] = list(range(len(k1)))
    frame.set_index(["K1", "K2"]).to_parquet(folder / "Look.parquet")
    # 수만 있는 표의 빈칸입니다. 이런 표는 문자 배열을 만들지 않습니다.
    mixed = pd.DataFrame({"K2": [1, 2, 3], "Qx": [1.0, float("nan"), 3.0], "QX": [10.0, 20.0, 30.0]})
    mixed.set_index("K2").to_parquet(folder / "MIXED.parquet")
    pd.DataFrame({"KEY": [0.1, float("nan"), 25.0], "V": [1.0, 2.0, 3.0]}).set_index("KEY").to_parquet(
        folder / "NUMKEY.parquet"
    )
    pd.DataFrame({"V": [5.0, 6.0]}).to_parquet(folder / "NOKEY.parquet")


class Info(Record):
    NAME: str
    V: float
    N: int
    FLAG: bool
    ARR: Annotated[Array[float], Shape(3)]
    TXT: Annotated[Array[str], Shape(2)]


class Stress(Uju):
    def s(self, t: int) -> str:
        return self.table_cell_text("VALS", t + 1, "S")

    def f(self, t: int) -> float:
        return self.table_cell("VALS", t + 1, "F")

    def i(self, t: int) -> int:
        return int(self.table_cell("VALS", t + 1, "I"))

    def k1(self, t: int) -> str:
        return self.table_cell_text("VALS", t + 1, "K1")

    def k2(self, t: int) -> float:
        return self.table_cell("VALS", t + 1, "K2")

    def col(self, t: int) -> str:
        return self.table_cell_text("vals", t + 1, "col")

    def t2n(self, t: int) -> float:
        return text_to_num(self.s(t))

    def fl(self, t: int) -> float:
        try:
            return float(self.s(t))
        except ValueError:
            return -1.0

    def n2t(self, t: int) -> str:
        return num_to_text(self.f(t), t % 7)

    def n2t_int(self, t: int) -> str:
        return num_to_text(self.i(t), 2)

    def n2t_raw(self, t: int) -> str:
        return num_to_text(self.table_cell("VALS", t + 1, "F"), 3)

    def left(self, t: int) -> str:
        return text_left(self.s(t), t % 5 - 1)

    def right(self, t: int) -> str:
        return text_right(self.s(t), t % 4)

    def mid(self, t: int) -> str:
        return text_mid(self.s(t), t % 3 - 1, t % 4)

    def len(self, t: int) -> int:
        return text_length(self.s(t))

    def cat(self, t: int) -> str:
        return self.s(t) + "|" + self.left(t) + self.k1(t)

    def same(self, t: int) -> bool:
        return self.s(t) == "ABC" or self.k1(t) != self.col(t)

    def lk(self, t: int) -> float:
        return self.table_lookup("LOOK", self.k1(t), self.k2(t), self.col(t), default=-1.0)

    def lk_int_default(self, t: int) -> float:
        return self.table_lookup("LOOK", self.k1(t), self.k2(t), "BL", default=0) + 1

    def lk_raise(self, t: int) -> float:
        return self.table_lookup("look", self.k1(t), self.k2(t))

    def lkt(self, t: int) -> str:
        return self.table_lookup_text("LOOK", self.k1(t), self.k2(t), "TXT", default="none")

    def lkt_num(self, t: int) -> str:
        return self.table_lookup_text("Look", self.k1(t), self.k2(t), self.col(t), default="-")

    def lk_num_key(self, t: int) -> float:
        return self.table_lookup("LOOK", self.k2(t), self.k2(t), default=0.0)

    def lk_text_key(self, t: int) -> float:
        return self.table_lookup("LOOK", self.k1(t), self.s(t), default=-2.0)

    def lk_col_num(self, t: int) -> float:
        return self.table_lookup("LOOK", "A", 1, self.k2(t), default=-4.0)

    def lk_missing(self, t: int) -> float:
        try:
            return self.table_lookup(self.s(t), 1, default=0.0)
        except FileNotFoundError:
            return -9.0

    def cell(self, t: int) -> float:
        return self.table_cell("LOOK", t % 9 - 4, self.col(t), default=-3.0)

    def cell_float_row(self, t: int) -> float:
        return self.table_cell("LOOK", self.f(t), "X", default=-3.0)

    def cellt(self, t: int) -> str:
        return self.table_cell_text("LOOK", t % 9 - 4, self.col(t), default="?")

    def cell_key(self, t: int) -> float:
        return self.table_cell("Look", t % 5 + 1, "K2")

    def mix(self, t: int) -> float:
        return self.table_lookup("MIXED", self.k2(t), self.col(t), default=0.0)

    def nan(self, t: int) -> float:
        return self.table_lookup("NUMKEY", self.f(t), default=0.0)

    def blank_num(self, t: int) -> float:
        """수만 있는 표의 빈칸을 수로 읽습니다."""
        return self.table_cell("MIXED", t % 4, "Qx", default=-1.0)

    def blank_text(self, t: int) -> str:
        """수만 있는 표의 셀을 문자로 읽습니다."""
        return self.table_cell_text("MIXED", t % 4, "Qx", default="?")

    def nokey(self, t: int) -> float:
        return self.table_cell("NOKEY", t % 3 - 1, "V", default=0.0) + self.table_lookup("NOKEY", "V", default=-1.0)

    @property
    def counts(self) -> int:
        return self.table_row_count("LOOK") * 100 + self.table_column_count("look")

    def rh(self, t: int) -> float:
        return round_half_away(self.f(t), t % 5 - 1)

    def ra(self, t: int) -> float:
        return round_away(self.f(t) * 3, t % 4)

    def rt(self, t: int) -> float:
        return round_toward_zero(self.i(t) * 0.7, t % 3)

    def intf(self, t: int) -> int:
        return int(self.f(t) * 1000)

    def exact(self, t: int) -> int:
        return exact_int(self.f(t))

    def pow(self, t: int) -> float:
        return self.f(t) ** 0.5 + self.i(t) ** 2

    def exp(self, t: int) -> float:
        return math.exp(self.f(t) / 10) + math.log(abs(self.f(t)) + 1)

    def div(self, t: int) -> float:
        return 1.0 / self.f(t) + self.i(t) // 3 + self.i(t) % 7

    def fmod(self, t: int) -> float:
        return self.f(t) % 0.7 + self.f(t) // 0.3

    def imix(self, t: int) -> float:
        return self.table_cell("VALS", t + 1, "I") * 3 + self.i(t) * self.i(t)

    def minmax(self, t: int) -> float:
        return max(self.f(t), self.i(t)) - min(abs(self.f(t)), 2) + abs(self.i(t))

    @property
    def runs(self) -> int:
        return self.valuation_year * 100 + self.valuation_month

    @property
    def names(self) -> Annotated[Array[str], Shape(24)]:
        names = text_array(24)
        for i in range(24):
            names[i] = self.s(i)
        return names

    @property
    def wide(self) -> Annotated[Array[str], Shape(24)]:
        out = return_value()
        for i in range(24):
            out[i] = self.s(i) + self.s(i)
        return out

    @property
    def picked(self) -> str:
        return text_at(self.names, 3) + text_at(self.wide, 30) + text_at(self.wide, 18)

    @property
    def info(self) -> Info:
        rec = return_value(Info)
        rec.NAME = self.s(13)
        rec.V = self.f(2)
        rec.N = self.len(5)
        rec.FLAG = self.same(1)
        rec.ARR[1] = self.f(4)
        rec.TXT[0] = self.k1(6)
        return rec

    @property
    def too_long(self) -> Info:
        rec = return_value(Info)
        rec.NAME = self.s(18) + self.s(18)
        return rec

    def chain(self, t: int) -> float:
        if t == 0:
            return self.info.V
        return self.chain(t - 1) * 0.5 + self.lk(t)


def _stress_makers(folder: Path, rows: int = ROWS) -> list[Callable[[], Any]]:
    def make() -> Any:
        return Stress(projection_months=rows, valuation_year=2025, valuation_month=12, table_dirs=[str(folder)])

    return [make]


def test_stress_model_matches_the_interpreter(build_dir: Path, tmp_path: Path) -> None:
    write_tables(tmp_path / "tables")
    lines, hits = prep_differences(Stress, _stress_makers(tmp_path / "tables"), range(-1, ROWS + 1), build_dir)
    assert not lines, "\n".join(lines[:30])
    assert hits > 800


@pytest.mark.parametrize("seed", range(4))
def test_stress_model_matches_the_interpreter_on_random_values(seed: int, build_dir: Path, tmp_path: Path) -> None:
    rows = 400
    write_tables(tmp_path / "tables", random_values(seed, rows))
    lines, hits = prep_differences(Stress, _stress_makers(tmp_path / "tables", rows), range(rows), build_dir)
    assert not lines, "\n".join(lines[:30])
    assert hits > 10 * rows


def test_stress_model_compiles_its_table_and_text_definitions(build_dir: Path) -> None:
    layout = prep_runner(Stress, build_dir).layout
    assert not layout.interpreted
    assert layout.uses_tables


def test_prep_marks_the_tables_it_reads(build_dir: Path, tmp_path: Path) -> None:
    write_tables(tmp_path / "tables")
    runner = prep_runner(Stress, build_dir)
    instance = _stress_makers(tmp_path / "tables")[0]()
    evaluator = Evaluator(build_model_ir(Stress), instance)
    with runner.policy(evaluator):
        runner.set_end(evaluator.loop_stop())
        evaluator.read_at("lk", 3)
    assert sorted(instance._get_table_pool().tables_read()) == ["Look", "VALS"]


def test_a_prepared_record_holds_a_python_bool(build_dir: Path, tmp_path: Path) -> None:
    """준비 프로그램이 계산한 Record 의 bool 필드도 해석기가 만든 Record 처럼 Python bool 입니다."""
    write_tables(tmp_path / "tables")
    runner = prep_runner(Stress, build_dir)
    make = _stress_makers(tmp_path / "tables")[0]
    plain, prepared = Evaluator(build_model_ir(Stress), make()), Evaluator(build_model_ir(Stress), make())
    with runner.policy(prepared):
        info = prepared.read("info")
    assert runner.hits
    assert type(info.FLAG) is type(plain.read("info").FLAG) is bool


class Stem(Uju):
    @property
    def label(self) -> str:
        return self.table_cell_text("VALS", 1, "S") + "/" + self.stem

    @property
    def stem(self) -> str:
        return self.policy_file_stem

    @property
    def is_first(self) -> bool:
        return self.stem == "FIRST"


def test_policy_file_stem_survives_the_contract_reset(build_dir: Path, tmp_path: Path) -> None:
    """계약을 바꾸면 문자의 코드를 다시 정합니다.

    `policy_file_stem` 의 코드가 표에서 읽은 문자의 코드와 겹치지 않습니다.
    """
    write_tables(tmp_path / "tables")

    def maker(stem: str) -> Callable[[], Any]:
        def make() -> Any:
            model = Stem(
                projection_months=4, valuation_year=2025, valuation_month=12, table_dirs=[str(tmp_path / "tables")]
            )
            path = tmp_path / f"{stem}.parquet"
            pd.DataFrame({"POL": [1]}).to_parquet(path, index=False)
            model._set_policy_filepath(path)
            return model

        return make

    makers = [maker("FIRST"), maker("SECOND"), maker("FIRST")]
    lines, hits = prep_differences(Stem, makers, range(1), build_dir)
    assert not lines, "\n".join(lines)
    assert hits == 9


class Calendar(Uju):
    """`calendar.monthrange` 를 부르는 모델입니다. 1~9999 밖의 연도, 윤년, 1~12 밖의 달을 넘깁니다."""

    def year(self, t: int) -> int:
        return (t * 523) % 12000 - 1000

    def month(self, t: int) -> int:
        return t % 14

    def days(self, t: int) -> int:
        return calendar.monthrange(self.year(t), self.month(t))[1]

    def weekday(self, t: int) -> int:
        return calendar.monthrange(self.year(t), self.month(t))[0]

    def feb(self, t: int) -> int:
        return calendar.monthrange(1600 + 4 * t, 2)[-1]


def test_monthrange_matches_the_interpreter(build_dir: Path) -> None:
    def make() -> Any:
        return Calendar(projection_months=400, valuation_year=2025, valuation_month=12)

    lines, hits = prep_differences(Calendar, [make], range(400), build_dir)
    assert not lines, "\n".join(lines[:30])
    assert not prep_runner(Calendar, build_dir).layout.interpreted
    assert hits > 5 * 400 * 6 // 7


class Named(Uju):
    """이름을 조립해 계약의 필드를 읽는 모델입니다. 없는 필드, 기본값 없음, 문자 필드, 시점마다 다른 이름이 있습니다."""

    @property
    def alloc(self) -> Annotated[Array[float], Shape(4)]:
        out = return_value()
        for i in range(1, 4):
            out[i] = self.policy_field(f"ALLOC({i})", default=0.5)
        return out

    @property
    def strict(self) -> Annotated[Array[float], Shape(5)]:
        out = return_value()
        for i in range(1, 5):
            out[i] = self.policy_field(f"ALLOC({i})", default=float("nan"))
        return out

    @property
    def ids(self) -> Annotated[Array[str], Shape(4)]:
        out = return_value()
        for i in range(1, 4):
            out[i] = self.policy_field(f"FUND_CODE({i})", default="")
        return out

    @property
    def joined(self) -> str:
        return text_at(self.ids, 1) + "|" + text_at(self.ids, 3)

    def pick(self, t: int) -> float:
        return self.policy_field(f"ALLOC({t % 5})", default=-1.0) + self.policy_field(f"ALLOC({2 - t})", default=-2.0)

    def label(self, t: int) -> str:
        return self.policy_field(f"ASSET_{'KEY'}({t % 4})", default="none")


def test_named_policy_fields_match_the_interpreter(build_dir: Path, tmp_path: Path) -> None:
    rows = [
        {
            "ALLOC(1)": 0.25,
            "ALLOC(2)": 1.5,
            "ALLOC(3)": -3.0,
            "ALLOC(4)": 2.0,
            "FUND_CODE(1)": "ab",
            "FUND_CODE(2)": "X",
            "FUND_CODE(3)": "한",
        },
        {
            "ALLOC(1)": 7.0,
            "ALLOC(2)": float("nan"),
            "ALLOC(3)": 0.0,
            "FUND_CODE(1)": "",
            "FUND_CODE(2)": "q",
            "FUND_CODE(3)": "zz",
        },
    ]

    def maker(k: int) -> Callable[[], Any]:
        def make() -> Any:
            model = Named(projection_months=6, valuation_year=2025, valuation_month=12)
            path = tmp_path / f"P{k}.parquet"
            pd.DataFrame([rows[k]]).to_parquet(path, index=False)
            model._set_policy_filepath(path)
            return model

        return make

    lines, hits = prep_differences(Named, [maker(0), maker(1), maker(0)], range(6), build_dir)
    assert not lines, "\n".join(lines[:30])
    assert not prep_runner(Named, build_dir).layout.interpreted
    assert hits > 40


class WithoutDefaults(Uju):
    """계약 필드를 기본값 없이 읽는 모델입니다. 그대로 반환하는 정의의 주석이 값의 종류를 알립니다."""

    sex = policy_field(str)

    @property
    def plan(self) -> str:
        if self.sex == "F":
            return self.policy_field("PLAN_F")
        return self.policy_field("PLAN")

    @property
    def amount(self) -> float:
        return self.policy_field("AMOUNT")

    @property
    def months(self) -> int:
        return self.policy_field("MONTHS")

    @property
    def key(self) -> str:
        return self.sex + "|" + self.plan

    def out(self, t: int) -> float:
        return (self.amount + t) * self.months if self.key == "M|BASIC" else -1.0


def test_policy_fields_without_a_default_match_the_interpreter(build_dir: Path, tmp_path: Path) -> None:
    """파일의 값이 주석과 다른 종류이거나 필드가 없어도 해석기와 같은 값이거나 같은 예외입니다."""
    whole = {"SEX": "m", "PLAN": "basic", "PLAN_F": "한", "AMOUNT": 1.5, "MONTHS": 12}
    rows = [
        whole,
        {**whole, "SEX": "f"},
        {**whole, "SEX": 3, "AMOUNT": "x"},
        {**whole, "MONTHS": 2.5},
        {"AMOUNT": 2.0},
        whole,
    ]

    def maker(k: int) -> Callable[[], Any]:
        def make() -> Any:
            model = WithoutDefaults(projection_months=6, valuation_year=2025, valuation_month=12)
            path = tmp_path / f"W{k}.parquet"
            pd.DataFrame([rows[k]]).to_parquet(path, index=False)
            model._set_policy_filepath(path)
            return model

        return make

    lines, hits = prep_differences(WithoutDefaults, [maker(k) for k in range(len(rows))], range(6), build_dir)
    assert not lines, "\n".join(lines[:30])
    assert not prep_runner(WithoutDefaults, build_dir).layout.interpreted
    assert hits >= 3 * (5 + 6)


def write_grids(folder: Path) -> None:
    """월 격자 셋을 씁니다. 시나리오 축이 없는 표, 시나리오가 1~3 인 표, 키가 수인 표입니다."""
    months = ["202412", "202501", "202502", "202503"]
    keys = ["A", "B", "12"]
    plain = pd.DataFrame([[i * 10 + j for j in range(len(months))] for i in range(len(keys))], columns=months)
    plain.index = pd.Index(keys, name="K")
    plain.astype(float).to_parquet(folder / "GRID.parquet")
    rows = [(sim, key) for sim in (1, 2, 3) for key in ("A", "B")]
    sims = pd.DataFrame([[s * 100 + j for j in range(len(months))] for s, _ in rows], columns=months, dtype=float)
    sims.index = pd.MultiIndex.from_tuples(rows, names=["SIM", "K"])
    sims.to_parquet(folder / "SIMG.parquet")
    numeric = pd.DataFrame([[1.0, 2.0], [3.0, 4.0]], columns=["202501", "202502"])
    numeric.index = pd.Index([25.0, 7.5], name="N")
    numeric.to_parquet(folder / "NUMG.parquet")


class Refs(Record):
    PLAIN: Annotated[Array[int], Shape(5)]
    SIM: Annotated[Array[int], Shape(5)]


class Grids(Uju):
    @property
    def name(self) -> str:
        return self.table_cell_text("VALS", 1, "K1") + "GRID"

    @property
    def refs(self) -> Refs:
        rec = return_value(Refs)
        self.grid_ref(rec.PLAIN, "grid", "A")
        self.grid_ref(rec.SIM, "SIMG", "B")
        return rec

    @property
    def row_absent(self) -> Annotated[Array[int], Shape(5)]:
        out = return_value()
        self.grid_ref(out, "GRID", "ZZ")
        return out

    @property
    def table_absent(self) -> Annotated[Array[int], Shape(5)]:
        out = return_value()
        self.grid_ref(out, "NOPE", "A")
        return out

    @property
    def empty_name(self) -> Annotated[Array[int], Shape(5)]:
        out = return_value()
        self.grid_ref(out, "", "A")
        return out

    @property
    def key_count(self) -> Annotated[Array[int], Shape(5)]:
        out = return_value()
        self.grid_ref(out, "GRID", "A", 1, 2)
        return out

    @property
    def number_at_text(self) -> Annotated[Array[int], Shape(5)]:
        out = return_value()
        self.grid_ref(out, "GRID", 12)
        return out

    @property
    def text_at_number(self) -> Annotated[Array[int], Shape(5)]:
        out = return_value()
        self.grid_ref(out, "NUMG", "25")
        return out

    @property
    def number(self) -> Annotated[Array[int], Shape(5)]:
        out = return_value()
        self.grid_ref(out, "NUMG", 7.5)
        return out

    @property
    def dynamic(self) -> Annotated[Array[int], Shape(5)]:
        out = return_value()
        self.grid_ref(out, self.name, "B")
        return out

    @property
    def not_months(self) -> Annotated[Array[int], Shape(5)]:
        out = return_value()
        self.grid_ref(out, "Look", "A", 1)
        return out

    @property
    def uses(self) -> float:
        return self.grid_cell(self.refs.PLAIN, 0, 2025 * 12 + 2) + self.grid_cell(
            self.row_absent, 0, 2025 * 12 + 1, default=-1.0
        )

    def cell(self, t: int) -> float:
        return self.grid_cell(self.refs.PLAIN, 0, 2025 * 12 + t - 1, default=-5.0)

    def strict_cell(self, t: int) -> float:
        return self.grid_cell(self.refs.PLAIN, 0, 2025 * 12 + 2 * t)

    def sim_cell(self, t: int) -> float:
        return self.grid_cell(self.refs.SIM, 0, 2025 * 12 + t, default=0.0)

    def absent_cell(self, t: int) -> float:
        return self.grid_cell(self.table_absent, 0, 2025 * 12 + t, default=1.0)

    def row_cell(self, t: int) -> float:
        return self.grid_cell(self.row_absent, 0, 2025 * 12 + t)


def test_grid_refs_match_the_interpreter(build_dir: Path, tmp_path: Path) -> None:
    write_tables(tmp_path / "tables")
    write_grids(tmp_path / "tables")

    # 격자 참조의 값은 표 캐시 안의 위치입니다. 해석기와 준비 프로그램이 같은 인스턴스를 써야 같은 값입니다.
    def maker() -> Callable[[], Any]:
        made: list[Any] = []

        def make() -> Any:
            if not made:
                made.append(
                    Grids(
                        projection_months=4,
                        valuation_year=2025,
                        valuation_month=12,
                        table_dirs=[str(tmp_path / "tables")],
                    )
                )
                return made[0]
            return made.pop()

        return make

    lines, hits = prep_differences(Grids, [maker(), maker()], range(4), build_dir)
    assert not lines, "\n".join(lines)
    # 격자 참조 열 개와 셀 읽기는 C 가 계산합니다. not_months 와 읽지 못하는 셀은 해석기가 계산합니다.
    assert hits > 2 * 20
    assert not prep_runner(Grids, build_dir).layout.interpreted


# =============================================================================
# 시나리오 배열
# =============================================================================
LANES = LaneWidth(3)


def write_scenarios(folder: Path) -> None:
    """시나리오 격자 둘을 씁니다. 시나리오가 4개인 표와 시나리오 축이 없는 표입니다. 값에 0 과 음수가 있습니다."""
    months = [f"2025{m:02d}" for m in range(1, 13)] + [f"2026{m:02d}" for m in range(1, 13)]
    rows = [(sim, key) for sim in (1, 2, 3, 4) for key in ("BOND", "EQ")]
    values = [[(s - 2) * 1.5 + j * 0.25 - (k == "EQ") * 3.0 for j in range(len(months))] for s, k in rows]
    sims = pd.DataFrame(values, columns=months, dtype=float)
    sims.index = pd.MultiIndex.from_tuples(rows, names=["SIM", "K"])
    sims.to_parquet(folder / "CURVES.parquet")
    flat = pd.DataFrame([[1.0 + j for j in range(len(months))]], columns=months, dtype=float)
    flat.index = pd.Index(["BOND"], name="K")
    flat.to_parquet(folder / "FLAT.parquet")


class Lanes(Record):
    LEVEL: Annotated[Array[float], Shape(LANES, 30)]
    GROWN: Annotated[Array[float], Shape(LANES, 30)]
    VAL: Annotated[Array[float], Shape(LANES, 4, 30)]
    COUNT: float


class Scenarios(Uju):
    @property
    def sel(self) -> float:
        return self.table_cell("VALS", 2, "F")

    @property
    def mix(self) -> Lanes:
        rec = return_value(Lanes)
        rates = np.zeros((LANES, 30, 3))
        wide = np.zeros((LANES, 150, 40))
        bal = np.zeros((LANES, 30))
        flow = np.zeros((LANES,))
        before = np.zeros((LANES,))
        now = np.zeros((LANES,))
        step = 0
        for half in range(2):
            year = 2025 + half
            for month in range(1, 13):
                rates[:, step, 0] = self.scenario_column("CURVES", "BOND", year, month)
                for k in range(1, 3):
                    rates[:, step, k] = lane_at(rates, step, 0) * (k + 1) - k
                wide[:, step, 3] = self.scenario_column_date("curves", "EQ", year * 100 + month) + k
                flow[:] = lane_at(rates, step, 2) * 0.5 - lane_at(rates, step, 1) + self.sel
                if step > 0:
                    bal[:, step] = lane_at(bal, step - 1) * 0.9 + np.maximum(flow, -1.0)
                else:
                    bal[:, step] = flow
                before[:] = now
                now[:] = lane_at(wide, step, 3) * (2 - step % 2)
                with np.errstate(divide="ignore", invalid="ignore"):
                    rec.VAL[:, step % 4, step] = np.where(before == 0, 0.5, now / before)
                lane_put(rec.LEVEL, step, lane_at(bal, step) + lane_at(wide, 88, 3) - lane_at(bal, step + 60) * 3)
                lane_put(rec.GROWN, step, (1 + lane_at(rec.LEVEL, step) / 80) ** 3 * 4)
                lane_put(rec.GROWN, step + 35, -2.0)
                step = step + 1
        rec.COUNT = step + at(wide, 0, 0, 3)
        return rec

    @property
    def roots(self) -> Annotated[Array[float], Shape(LANES, 30)]:
        out = return_value()
        for month in range(30):
            out[:, month] = (2 + lane_at(self.mix.LEVEL, month) / 100) ** 0.5 - -lane_at(self.mix.VAL, month % 4, month)
        return out

    @property
    def flat(self) -> Annotated[Array[float], Shape(LANES, 3)]:
        out = return_value()
        out[:, 1] = self.scenario_column("FLAT", "BOND", 2025, 3) + 1
        return out

    @property
    def late(self) -> Annotated[Array[float], Shape(LANES, 3)]:
        out = return_value()
        lane_put(out, 0, self.scenario_column("CURVES", "BOND", 2031, 1))
        return out

    @property
    def absent(self) -> Annotated[Array[float], Shape(LANES, 3)]:
        out = return_value()
        out[:, 2] = self.scenario_column("NOPE", "BOND", 2025, 1)
        return out

    @property
    def outside(self) -> Annotated[Array[float], Shape(LANES, 3)]:
        out = return_value()
        out[:, 3] = lane_at(self.roots, 1)
        return out


def test_scenario_vectors_match_the_interpreter(build_dir: Path, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(uju.lanes, "_width", int(LANES))
    write_tables(tmp_path / "tables")
    write_scenarios(tmp_path / "tables")

    def make() -> Any:
        return Scenarios(projection_months=4, table_dirs=[str(tmp_path / "tables")])

    lines, hits = prep_differences(Scenarios, [make, make], range(4), build_dir / "lanes")
    assert not lines, "\n".join(lines)
    assert not prep_runner(Scenarios, build_dir / "lanes").layout.interpreted
    # mix, roots, sel 은 C 가 계산합니다. flat, late, absent, outside 는 해석기가 계산하거나 두 쪽의 오류가 같습니다.
    assert hits >= 2 * 3, hits


def test_table_codes_match_the_runtime() -> None:
    header = "".join((RUNTIME_DIR / name).read_text(encoding="utf-8") for name in ("uju_prep_table.h", "uju_rt.h"))
    found = {name: int(value) for name, value in re.findall(r"UJU_((?:REF|SIM|KIND)_\w+) = (-?\d+)", header)}
    assert found == {name: getattr(codes, name) for name in found}
    assert {"REF_BASE", "REF_IRREGULAR", "SIM_NONE", "KIND_TEXT"} <= found.keys()
    assert codes.NOT_MONTHS == -(2**62)
    assert codes.GRID_REF_WIDTH == 5


def test_the_table_structure_matches_the_runtime() -> None:
    header = (RUNTIME_DIR / "uju_prep_table.h").read_text(encoding="utf-8")
    body = re.sub(r"/\*.*?\*/", "", header[header.index("typedef struct uju_tables {") :].split("}")[0])
    fields = re.findall(r"\*?(\w+)[,;]", body)
    assert fields == [name for name, _type in _Tables._fields_]


def test_caseless_ranges_hold_hangul() -> None:
    assert any(lo <= ord("한") <= hi for lo, hi in caseless_ranges())
    assert not any(lo <= ord("é") <= hi for lo, hi in caseless_ranges())


# =============================================================================
# 정의가 부르는 함수
# =============================================================================
def discounted(amount, rate, months=12):
    return amount * (1.0 + rate) ** (-months / 12)


def doubled(x):
    return x * 2


def quotient(x, y):
    return x // y


def whole_or_half(n):
    if n > 3:
        return n
    return 0.5


def repeated(x, n):
    total = 0.0
    for i in range(n):
        total += discounted(x, 0.01 * i) / quotient(7, i + 1)
    return total


def set_when_large(n):
    if n > 2:
        x = 1.0
    return x


def last_of(n):
    for i in range(n):
        last = i * 1.5
    return last


def halved_until(x, low):
    n = 0
    while x > low:
        x = x // 2
        n += 1
    return n


def code_of(kind, n):
    return text_left(kind, 1) + num_to_text(n, 0)


def rate_of(kind):
    if kind == "A12":
        return 0.02
    return 0.03 if text_length(kind) > 2 else 0.04


def dot(x, y):
    total = 0.0
    for i in range(len(x)):
        total += x[i] * y[i]
    return total


def element(x, i):
    return x[i]


def smoothed_last(x, n):
    y = np.zeros(n)
    y[0] = x[0]
    for i in range(1, n):
        y[i] = 0.5 * y[i - 1] + 0.5 * x[i]
    return y[n - 1]


def sum_of_zeros(n):
    y = np.zeros(n)
    total = 1.0
    for i in range(n):
        total += y[i]
    return total + len(y)


def changed_through_a_name(x):
    y = x
    y[0] = 5.0
    return y[0]


def limited(x):
    if x > 3:
        raise RuntimeError("the value is too large")
    return x * 2.0


def both_large(x, y):
    return x > 1 and y > 1


def weights(n):
    return np.arange(n) + 1.0


def large_array(n):
    x = np.zeros(40_000)
    x[n] = 1.0
    return x[n]


def half_of_the_space(n):
    x = np.zeros(20_000)
    x[n] = 1.0
    return x[n]


def more_than_the_space(n):
    return half_of_the_space(n) + half_of_the_space(n + 1)


class Calls(Uju):
    """`def` 로 쓴 함수를 부르는 정의입니다."""

    amount = policy_field(float, default=0)

    @property
    def curve(self) -> Annotated[Array[np.float64], Shape(4)]:
        x = return_value()
        for i in range(4):
            x[i] = discounted(i + 0.5, 0.1 * i)
        return x

    @property
    def label(self) -> str:
        return num_to_text(limited(1.5), 1)

    def same_types(self, t: int) -> float:
        return discounted(self.amount, 0.03) + discounted(100.0, self.amount, 6) + discounted(t, 0.01, t)

    def integers(self, t: int) -> int:
        return doubled(t) + quotient(t - 5, 3) + halved_until(t * 100, 3)

    def too_large_for_an_integer(self, t: int) -> float:
        return doubled(2**62 + t - 1) * 1.0

    def an_integer_kept_in_a_float(self, t: int) -> float:
        return doubled(whole_or_half(t)) + quotient(whole_or_half(t), 2) + doubled(self.amount)

    def a_function_in_a_function(self, t: int) -> float:
        return repeated(self.amount, t)

    def a_name_that_may_not_be_set(self, t: int) -> float:
        return set_when_large(t)

    def a_loop_that_may_not_run(self, t: int) -> float:
        return last_of(t)

    def the_first_failure_is_raised(self, t: int) -> float:
        try:
            return element(self.curve, t) + limited(t) + int(element(self.curve, 0) / self.amount)
        except (IndexError, ValueError):
            return -1.0

    def values_before_a_failure_remain(self, t: int) -> float:
        total = 0.0
        try:
            for i in range(9):
                total += element(self.curve, t % 3 + i)
        except IndexError:
            total += 100.0
        return total

    def text(self, t: int) -> str:
        return code_of("ABC", t)

    def text_arguments(self, t: int) -> float:
        return rate_of(code_of("ABC", t)) + rate_of("A") + rate_of(self.label)

    def arrays(self, t: int) -> float:
        return dot(self.curve, self.curve) * t + smoothed_last(self.curve, 4)

    def an_array_being_filled(self, t: int) -> float:
        x = np.zeros(4)
        for i in range(4):
            x[i] = dot(x, self.curve) + t
        return x[3]

    def an_array_never_filled(self, t: int) -> float:
        x = np.zeros(4)
        return dot(x, self.curve) + t

    def an_empty_array(self, t: int) -> float:
        x = np.zeros(0)
        return sum_of_zeros(0) + sum_of_zeros(2) + len(x) + t

    def a_bool(self, t: int) -> bool:
        return both_large(t, self.amount)

    def called_when_chosen(self, t: int) -> float:
        return limited(t) if t < 3 else quotient(7, t - 4) * 1.0

    def a_library_function(self, t: int) -> float:
        return finance.discount_factor(0.01 * t, t * 1.0)

    # 해석기가 계산하는 정의입니다.

    def a_negative_length(self, t: int) -> float:
        return sum_of_zeros(-1) + t

    def an_array_returned(self, t: int) -> float:
        return weights(4)[t % 4]

    def a_large_array(self, t: int) -> float:
        return large_array(t)

    def large_arrays_together(self, t: int) -> float:
        return more_than_the_space(t)


def test_functions_match_the_interpreter(build_dir: Path, tmp_path: Path) -> None:
    amounts = [0, 3, 2.5, -1.0, -3.5, 1e300]

    def maker(k: int) -> Callable[[], Any]:
        def make() -> Any:
            model = Calls(projection_months=12, valuation_year=2025, valuation_month=12)
            path = tmp_path / f"C{k}.parquet"
            pd.DataFrame([{"AMOUNT": amounts[k]}]).to_parquet(path, index=False)
            model._set_policy_filepath(path)
            return model

        return make

    lines, hits = prep_differences(Calls, [maker(k) for k in range(len(amounts))], range(-1, 13), build_dir)
    assert not lines, "\n".join(lines[:30])
    interpreted = prep_runner(Calls, build_dir).layout.interpreted
    assert interpreted.keys() == {
        "a_negative_length",
        "an_array_returned",
        "a_large_array",
        "large_arrays_together",
    }
    assert hits > 800


def test_a_function_cannot_change_the_array_it_receives(build_dir: Path) -> None:
    """해석기는 함수에 배열을 읽을 수만 있게 넘깁니다. C 가 부른 쪽의 배열을 바꾸면 안 됩니다."""

    class Changes(Uju):
        @property
        def curve(self) -> Annotated[Array[np.float64], Shape(4)]:
            return return_value()

        def changed(self, t: int) -> float:
            return changed_through_a_name(self.curve) + t

        def unchanged(self, t: int) -> float:
            return self.curve[0] + t

    lines, hits = prep_differences(Changes, [lambda: Changes(projection_months=3)], range(3), build_dir)
    assert not lines, "\n".join(lines)
    assert prep_runner(Changes, build_dir).layout.interpreted.keys() == {"changed"}
    assert hits


# =============================================================================
# 모델 전체의 비교
# =============================================================================
def test_every_form_matches_the_interpreter(build_dir: Path) -> None:
    lines, hits = prep_differences(EveryForm, [lambda: EveryForm(projection_months=24)], range(-1, 26), build_dir)
    assert not lines, "\n".join(lines[:30])
    assert hits


class LeavesATry(Uju):
    """`try` 의 본문에서 `break` 로 나간 뒤에 실패합니다."""

    def total(self, t: int) -> float:
        total = 0.0
        try:
            for i in range(9):
                try:
                    total += self.weights[i]
                    if i == 2:
                        break
                except IndexError:
                    total += 100.0
            return total * self.weights[t]
        except IndexError:
            return total

    @property
    def weights(self) -> Annotated[Array[np.float64], Shape(4)]:
        x = return_value()
        for i in range(4):
            x[i] = i + 0.5
        return x


def test_a_failure_after_a_break_does_not_reach_the_except_that_was_left(build_dir: Path) -> None:
    lines, hits = prep_differences(LeavesATry, [lambda: LeavesATry(projection_months=8)], range(8), build_dir)
    assert not lines, "\n".join(lines)
    assert hits


def _term_differences(source: str, root: Path, build_dir: Path, policies: slice):
    """정기보험 모델의 계약 ``policies`` 를 두 시나리오에서 비교합니다."""
    model_cls, contracts = term_contracts(root, source)
    makers = [make for contract in contracts[policies] for make in contract.values()]
    return prep_differences(model_cls, makers, range(makers[0]().projection_months + 2), build_dir)


@pytest.mark.parametrize("source", termmodel.VARIANTS.values(), ids=termmodel.VARIANTS)
def test_the_term_model_matches_the_interpreter(source: str, tmp_path: Path, build_dir: Path) -> None:
    lines, hits = _term_differences(source, tmp_path / "term", build_dir, slice(-2, None))
    assert not lines, "\n".join(lines[:20])
    assert hits


@pytest.mark.parametrize("seed", range(12))
def test_random_models_match_the_interpreter(seed: int, tmp_path: Path, build_dir: Path, request) -> None:
    source = RandomModel(seed).source()
    lines, _hits = _term_differences(source, tmp_path / "random_term", build_dir, slice(1))
    with source_kept(request, source):
        assert not lines, "\n".join(lines[:20])
