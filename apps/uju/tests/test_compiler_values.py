"""컴파일한 커널의 값이 해석기의 값과 바이트까지 같은지 확인합니다.

비교하는 방법은 `kernelvalues.py` 에 있습니다. 레인 폭은 1(스칼라)과 4(벡터)입니다. 레인 폭이 달라도 값은 같아야 합니다.
커널은 대부분 검사 모드로 빌드합니다.

모델은 정기보험 모델(`termmodel.py`), `irmodels.py` 의 `EveryForm` 과 무작위 모델, 그리고 컴파일러가 특별히 다루는
코드를 모은 모델입니다. 컴파일할 수 없는 정의에 의존하는 출력은 빼고 비교합니다.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Annotated

import numpy as np
import pytest
import termmodel
from irmodels import Contract, EveryForm, RandomModel, source_kept, term_contracts
from kernelvalues import RUN_RTOL, Compiled, assert_same_values, scenarios

from uju import Array, Record, Shape, Uju, carry_into, return_value
from uju.compiler.failures import CompileError
from uju.compiler.kernel.artifact import KernelError
from uju.compiler.kernel.host import Host
from uju.compiler.kernel.program import Program
from uju.compiler.plan import build_plan
from uju.ir.model import build_model_ir
from uju.spec import model_spec

# =============================================================================
# 정기보험 모델
# =============================================================================
every_variant = pytest.mark.parametrize(
    "source",
    [
        pytest.param(source, id=name)
        for name, source in termmodel.VARIANTS.items()
        if source != termmodel.TIME_REASSIGNED
    ],
)


def test_a_model_that_assigns_the_time_is_refused(tmp_path: Path, build_dir) -> None:
    model_cls, _contracts = term_contracts(tmp_path / "term", termmodel.TIME_REASSIGNED)
    with pytest.raises(CompileError):
        Compiled(model_cls, build_dir, lanes=4)


@pytest.mark.parametrize(("lanes", "prepared"), [(1, False), (4, False), (4, True)], ids=["1", "4", "4-prepared"])
@every_variant
def test_the_term_model_matches_the_interpreter(
    source: str, lanes: int, prepared: bool, tmp_path: Path, build_dir
) -> None:
    model_cls, contracts = term_contracts(tmp_path / "term", source)
    assert_same_values(Compiled(model_cls, build_dir, lanes=lanes), contracts, prepared=prepared)


def test_the_profiled_build_keeps_the_values_and_counts_every_kernel_definition(tmp_path: Path, build_dir) -> None:
    """`Program(profile=True)` 는 정의마다 걸린 시간과 부른 횟수를 기록합니다. 값은 달라지지 않습니다."""
    model_cls, contracts = term_contracts(tmp_path / "term")
    compiled = Compiled(model_cls, build_dir, lanes=4, profile=True)
    assert_same_values(compiled, contracts)
    profile = compiled.artifact.profile()
    assert set(profile) == set(compiled.plan.kernel)
    assert all(calls > 0 for _ticks, calls in profile.values())
    assert sum(ticks for ticks, _calls in profile.values()) > 0
    assert all(calls == 0 for _ticks, calls in compiled.artifact.profile().values()), "읽은 뒤에는 0 이어야 합니다"


@every_variant
def test_run_build_stays_within_the_tolerance(source: str, tmp_path: Path, build_dir) -> None:
    model_cls, contracts = term_contracts(tmp_path / "term", source)
    assert_same_values(Compiled(model_cls, build_dir, lanes=4, check=False), contracts, rtol=RUN_RTOL)


# =============================================================================
# 모델 문법의 모든 코드
# =============================================================================


@pytest.mark.parametrize("lanes", [1, 4])
def test_every_form_matches_the_interpreter(lanes: int, build_dir) -> None:
    """20개월은 끝까지 계산합니다. 24개월은 `check(21)` 의 `raise` 에서 해석기와 같은 예외를 냅니다."""
    # `guarded` 의 배열끼리의 산술(`np.maximum(배열, 스칼라)`)은 컴파일하지 않습니다.
    compiled = Compiled(EveryForm, build_dir, lanes=lanes, skip=frozenset({"guarded"}))
    assert {"fallback", "label", "days"} <= set(compiled.plan.host), "try, 문자열, calendar 는 호스트가 계산합니다"
    finished: Contract = {0: lambda: EveryForm(projection_months=20)}
    stopped: Contract = {0: lambda: EveryForm(projection_months=24)}
    assert_same_values(compiled, [finished, stopped])
    frame = Host(compiled.model_ir, compiled.layout).frame(stopped[0]())
    with pytest.raises(KernelError) as caught:
        list(compiled.artifact.run(frame, [0]))
    assert (caught.value.definition, caught.value.t, caught.value.error_type) == ("check", 21, RuntimeError)
    # 예외의 종류는 한 번만 적습니다. 메시지의 식은 엔진이 값을 채우지 않습니다.
    assert str(caught.value).startswith("RuntimeError: t={…} 은 받지 않습니다 ({…}) at check (line ")


# =============================================================================
# 시나리오마다 다른 분기
# =============================================================================


class Path6(Record):
    amounts: Annotated[Array[float], Shape(6)]
    count: int


class LoopExits(Uju):
    """루프를 떠나는 시점이 시나리오마다 다른 모델입니다. 먼저 떠난 레인의 값은 그 뒤로 달라지지 않아야 합니다."""

    def level(self, t: int) -> float:
        return float(self.scenario_id + 1) + t

    def return_in_for(self, t: int) -> float:
        total = 0.0
        for _i in range(5):
            total = total + self.level(t)
            if total > 10:
                return total
        return -1.0

    def return_in_while(self, t: int) -> float:
        total = 0.0
        i = 0
        while i < 5:
            total = total + self.level(t)
            i = i + 1
            if total > 10:
                return total
        return -1.0

    def return_in_nested(self, t: int) -> float:
        total = 0.0
        for j in range(3):
            for _i in range(4):
                total = total + self.level(t) * (j + 1)
                if total > 25:
                    return total + 1000 * j
            total = total + 1
        return total

    def return_record(self, t: int) -> Path6:
        rec = return_value(Path6)
        for i in range(5):
            rec.amounts[i] = self.level(t) * i
            rec.count = i
            if rec.amounts[i] > 10:
                return rec
        rec.amounts[5] = 1.0
        rec.count = 99
        return rec

    def return_array(self, t: int) -> Annotated[Array[float], Shape(6)]:
        out = return_value()
        for i in range(5):
            out[i] = self.level(t) * i
            if out[i] > 10:
                return out
        return out

    def break_out(self, t: int) -> float:
        total = 0.0
        for i in range(5):
            if self.level(t) * i > 10:
                break
            total = total + i
        return total + 100

    def continue_on(self, t: int) -> float:
        total = 0.0
        for i in range(5):
            if self.level(t) * i > 10:
                continue
            total = total + i
        return total


@pytest.mark.parametrize("lanes", [1, 4])
def test_a_scenario_that_left_a_loop_keeps_its_value(lanes: int, build_dir) -> None:
    compiled = Compiled(LoopExits, build_dir, lanes=lanes)
    assert not compiled.excluded
    assert_same_values(compiled, [scenarios(LoopExits, 8)])


class Slices(Uju):
    """길이가 1 이거나 차원이 적은 배열을 슬라이스에 대입하는 모델입니다."""

    def one(self, t: int) -> Annotated[Array[float], Shape(1)]:
        out = return_value()
        out[0] = t + self.scenario_id
        return out

    def three(self, t: int) -> Annotated[Array[float], Shape(3)]:
        out = return_value()
        for i in range(3):
            out[i] = i + t * self.scenario_id
        return out

    def stretched(self, t: int) -> Annotated[Array[float], Shape(5)]:
        out = return_value()
        out[1:4] = self.one(t)
        return out

    def every_row(self, t: int) -> Annotated[Array[float], Shape(2, 3)]:
        out = return_value()
        out[:, :] = self.three(t)
        return out

    def one_row(self, t: int) -> Annotated[Array[float], Shape(2, 3)]:
        out = return_value()
        out[0:1, :] = self.three(t)
        return out

    def mismatched(self, t: int) -> Annotated[Array[float], Shape(5)]:
        out = return_value()
        out[0 : 3 + t // 2] = self.three(t)
        return out


class LaneIndexes(Uju):
    """읽는 시점이나 배열의 인덱스가 시나리오마다 다른 모델입니다."""

    def level(self, t: int) -> float:
        return float(10 * self.scenario_id + t)

    def shared(self, t: int) -> float:
        return t * 1.5

    def later(self, t: int) -> float:
        return self.level(t + self.scenario_id % 2)

    def later_shared(self, t: int) -> float:
        return self.shared(t + self.scenario_id)

    def balance(self, t: int) -> float:
        if t == 0:
            return self.level(0)
        return self.interest(t - 1) + 1

    def interest(self, t: int) -> float:
        return self.balance(t - self.scenario_id // 5) * 1.1 if t > 0 else 0.0

    def outside(self, t: int) -> float:
        return self.level(t + 1000 * self.scenario_id)

    def first_half(self, t: int) -> float:
        return self.level(t) if t == 0 else self.second_half(t - 1)

    def second_half(self, t: int) -> float:
        return self.first_half(t - 1 + self.scenario_id) if t > 0 else 0.0

    def filled(self, t: int) -> Annotated[Array[float], Shape(5)]:
        out = return_value()
        out[self.scenario_id % 3 : 4] = self.level(t)
        return out

    def raised(self, t: int) -> Annotated[Array[float], Shape(5)]:
        out = return_value()
        for i in range(5):
            out[i] = i
        out[self.scenario_id % 3] += self.level(t)
        out[4] += 1
        return out

    def carried(self, t: int) -> Path6:
        rec = return_value(Path6)
        if t > 0 and self.scenario_id % 2 == 0:
            carry_into(rec, self.carried(t - 1))
        rec.amounts[t] += self.level(t)
        rec.count += 1
        return rec

    def chosen(self, t: int) -> float:
        return np.where(self.level(t) > 11, self.level(t), t) + np.where(t > 1, 2.5, 1)


@pytest.mark.parametrize("lanes", [1, 4])
def test_indexes_that_differ_per_scenario_match_the_interpreter(lanes: int, build_dir) -> None:
    compiled = Compiled(LaneIndexes, build_dir, lanes=lanes, skip=frozenset({"outside", "first_half", "second_half"}))
    assert not compiled.excluded
    assert_same_values(compiled, [scenarios(LaneIndexes, 8)])


@pytest.mark.parametrize(
    ("name", "scenario", "message"),
    [("outside", 1, "outside the time axis"), ("second_half", 2, "read before it is computed")],
)
def test_the_scenario_that_reads_a_wrong_time_is_named(name, scenario, message, build_dir) -> None:
    compiled = Compiled(LaneIndexes, build_dir, lanes=4, outputs=[name])
    frame = Host(compiled.model_ir, compiled.layout).frame(scenarios(LaneIndexes, 1)[0]())
    with pytest.raises(KernelError, match=message) as caught:
        list(compiled.artifact.run(frame, range(4)))
    failure = caught.value
    assert (failure.definition, failure.scenario, failure.error_type) == (name, scenario, IndexError)


class LaneFieldWithoutDefault(Uju):
    """시나리오마다 계산하는 정의가 계약 필드를 기본값 없이 읽습니다."""

    @property
    def flag(self) -> bool:
        if self.scenario_id == 0:
            return True
        return self.policy_field("FLAG")

    def out(self, t: int) -> float:
        return 1.0 if self.flag else 0.0


def test_a_lane_field_without_a_default_is_refused(build_dir) -> None:
    """주석을 믿고 옮기면, 파일의 값이 문자 `"0"` 일 때 커널은 거짓으로 읽고 Python 은 참으로 읽습니다."""
    with pytest.raises(CompileError, match="is not a scalar"):
        Compiled(LaneFieldWithoutDefault, build_dir, lanes=4, outputs=["out"])


class OppositeLoops(Uju):
    """앞 시점부터 계산하는 정의와 마지막 시점부터 계산하는 정의가 서로 읽는 모델입니다."""

    def forward(self, t: int) -> float:
        return 1.0 if t == 0 else self.backward(t - 1)

    def backward(self, t: int) -> float:
        return 0.0 if t > 1 else self.forward(t + 1)


def test_definitions_that_need_each_other_completely_are_refused(build_dir) -> None:
    with pytest.raises(CompileError, match="needs every value of (forward|backward), but"):
        Compiled(OppositeLoops, build_dir, lanes=1)


@pytest.mark.parametrize("lanes", [1, 4])
def test_slice_assignment_broadcasts_like_numpy(lanes: int, build_dir) -> None:
    compiled = Compiled(Slices, build_dir, lanes=lanes, skip=frozenset({"mismatched"}))
    assert not compiled.excluded
    assert_same_values(compiled, [scenarios(Slices, 4)])


def test_a_slice_of_another_length_stops_the_kernel(build_dir) -> None:
    compiled = Compiled(Slices, build_dir, lanes=4)
    assert_same_values(compiled, [scenarios(Slices, 4)])
    frame = Host(compiled.model_ir, compiled.layout).frame(scenarios(Slices, 1)[0]())
    with pytest.raises(KernelError, match="could not broadcast") as caught:
        list(compiled.artifact.run(frame, [0]))
    assert (caught.value.definition, caught.value.t, caught.value.error_type) == ("mismatched", 2, ValueError)


# =============================================================================
# 컴파일러가 특별히 다루는 코드 (정기보험 모델에 정의를 더해 확인)
# =============================================================================

#: 더하는 정의가 쓰는 import 와 Record 입니다. 모델 클래스보다 먼저 있어야 합니다.
_HEAD = """from typing import Annotated

import numpy as np

from uju import Array, Record, Shape, at, carry_into


class Acc(Record):
    A: Annotated[Array[float], Shape(3)]
    B: float
    C: Annotated[Array[float], Shape(2)]
"""


def _term_with(definitions: str, tmp_path: Path, head: str = "") -> tuple[type[Uju], list[Contract]]:
    """정기보험 모델의 앞에 `head` 를, 클래스 끝에 `definitions` 를 더한 모델과 그 계약들입니다."""
    return term_contracts(tmp_path / "term", f"{_HEAD}{head}\n\n{termmodel.SOURCE}{definitions}")


#: 0 에서 시작하는 배열과 Record 를, 읽기 전에 다 쓰는 정의와 그렇지 않은 정의입니다.
_FILL_BODY = """
    def f_whole(self, t: int) -> float:
        x = np.zeros(4)
        x[...] = self.interest_rate(t)
        return x[0] + x[3]

    def f_part(self, t: int) -> float:
        x = np.zeros(4)
        x[1] = self.interest_rate(t)
        return x[0] + x[1] + x[3]

    def f_branch(self, t: int) -> float:
        x = np.zeros((2, 3))
        if t % 3 == 0:
            x[:, :] = 2.0
        elif t % 3 == 1:
            x[1, 2] = 1.0
        return x[0, 0] + x[1, 2] + t

    def f_branch_only(self, t: int) -> float:
        x = np.zeros(3)
        total = 1.0
        if t % 2 == 0:
            x[...] = 0.5 * t
            total = x[1]
        return total

    def f_carry(self, t: int) -> Acc:
        rec = return_value(Acc)
        if t > 0:
            carry_into(rec, self.f_carry(t - 1))
        rec.B = rec.B + 1.0
        rec.A[t % 3] = at(rec.A, t % 3) + self.interest_rate(t)
        return rec

    def f_fields(self, t: int) -> Acc:
        rec = return_value(Acc)
        rec.A[...] = t * 0.5
        rec.C[1] = self.interest_rate(t)
        rec.B = rec.A[2] + rec.C[0]
        return rec

    def f_loop(self, t: int) -> float:
        total = 0.0
        x = np.zeros(2)
        x[0] = 1.0
        for i in range(3):
            total += x[0] + x[1]
            x = np.zeros(2)
        return total + t

    def f_break(self, t: int) -> float:
        x = np.zeros(2)
        for i in range(4):
            x = np.zeros(2)
            if i == t % 4:
                break
            x[...] = 3.0
        return x[0] + x[1]

    def f_array(self, t: int) -> Annotated[Array[float], Shape(3)]:
        x = np.zeros(3)
        x[t % 3] = self.interest_rate(t)
        return x

    def f_lane(self, t: int) -> float:
        x = np.zeros(3)
        y = np.zeros(2)
        total = 0.0
        if (t + self.scenario_id) % 2 == 0:
            x[...] = self.interest_rate(t)
            total = x[0] + x[2]
            y[0] = 1.0
        else:
            x[1] = 2.0
            total = x[0] + x[1]
        return total + y[0] + y[1]

    def f_lane_only(self, t: int) -> float:
        x = np.zeros(3)
        total = 0.0
        if (t + self.scenario_id) % 2 == 0:
            x[...] = self.interest_rate(t)
            total = x[1]
        return total

    def f_lane_part(self, t: int) -> float:
        x = np.zeros(3)
        total = 0.0
        if (t + self.scenario_id) % 3 == 0:
            x[2] = self.interest_rate(t)
            total = x[0] + x[2]
        return total

    def f_lane_rec(self, t: int) -> Acc:
        rec = return_value(Acc)
        if (t + self.scenario_id) % 2 == 0:
            rec.A[...] = self.interest_rate(t)
        rec.B = rec.A[1] + 1.0
        return rec

    def f_unread(self, t: int) -> float:
        x = np.zeros(3)
        x[1] = 5.0
        return t * 1.0

    def f_first(self, t: int) -> float:
        x = np.zeros((3, 2))
        total = 0.0
        x[...] = 0
        for i in range(3):
            if (t + self.scenario_id + i) % 2 == 0:
                x[i, 0] = self.interest_rate(t) + i
            else:
                x[i, 0] = 2.0 * i
            for j in range(2):
                x[i, 1] = x[i, 0] * j
                total += x[i, 1] + x[i, 0]
        return total

    def f_first_part(self, t: int) -> float:
        x = np.zeros(2)
        if (t + self.scenario_id) % 2 == 0:
            x[0] = 1.0
        elif t % 3 == 0:
            x[0] = 2.0
        return x[0] + t

    def f_first_moved(self, t: int) -> float:
        x = np.zeros(3)
        i = t % 2
        x[i] = 1.0
        i = i + 1
        return x[i] + t
"""

#: 정의마다, 0 에서 시작하는 배열과 Record 를 채운 결과입니다(`uju.compiler.emit.fills.FillRecord.verdict`).
_FILL_VERDICTS = {
    "f_whole": ["proven"],
    "f_part": ["filled"],
    "f_branch": ["partial"],
    "f_branch_only": ["proven"],
    "f_carry": ["partial"],
    "f_fields": ["partial"],
    "f_loop": ["filled", "filled"],
    "f_break": ["filled", "filled"],
    "f_array": ["proven", "filled"],
    "f_lane": ["partial", "filled"],
    "f_lane_only": ["proven"],
    "f_lane_part": ["filled"],
    "f_lane_rec": ["filled"],
    "f_unread": ["unread"],
    "f_first": ["first"],
    "f_first_part": ["filled"],
    "f_first_moved": ["filled"],
}


@pytest.mark.parametrize("lanes", [1, 4])
def test_fill_reduction_keeps_the_values(lanes: int, tmp_path: Path, build_dir) -> None:
    model_cls, contracts = _term_with(_FILL_BODY, tmp_path)
    compiled = Compiled(model_cls, build_dir, lanes=lanes)
    assert {"f_lane", "f_lane_only", "f_lane_rec", "f_first", "f_first_part"} <= compiled.plan.lane
    fills = Program(compiled.plan, lanes=lanes, check=True).fills
    assert {name: [record.verdict for record in fills[name]] for name in _FILL_VERDICTS} == _FILL_VERDICTS
    assert_same_values(compiled, contracts)


#: 앞 시점의 Record 를 이어 쓰는 정의입니다. 앞 시점을 읽는 곳이 `carry_into` 뿐이면 값을 옮기지 않고 같은 곳에 이어
#: 씁니다 (`uju.compiler.retention.inplace_carry`). `t >= 9500` 안의 읽기는 시간 축이 닿지 않으므로 세지 않습니다.
_CARRY_BODY = """
    def c_self(self, t: int) -> Acc:
        rec = return_value(Acc)
        if t > 0:
            carry_into(rec, self.c_self(t - 1))
        rec.B = rec.B + self.interest_rate(t)
        rec.A[t % 3] = at(rec.A, t % 3) + 1.0
        if t >= 9500:
            rec.B = rec.B - self.c_self(t - 1).B
        return rec

    def c_lane(self, t: int) -> Acc:
        rec = return_value(Acc)
        if t > 0:
            carry_into(rec, self.c_lane(t - 1))
        if (t + self.scenario_id) % 2 == 0:
            rec.B = rec.B + self.interest_rate(t)
        rec.C[1] = rec.B * 0.5
        return rec

    def c_peek(self, t: int) -> Acc:
        rec = return_value(Acc)
        if t > 0:
            carry_into(rec, self.c_peek(t - 1))
        rec.B = rec.B + 1.0 + self.scenario_id
        return rec

    def c_out(self, t: int) -> float:
        return self.c_self(t).B + at(self.c_self(t).A, 1)

    def c_out_lane(self, t: int) -> float:
        total = at(self.c_lane(t).C, 1) + self.c_peek(t).B
        if t > 0:
            total += self.c_peek(t - 1).B
        return total
"""


@pytest.mark.parametrize("lanes", [1, 4])
def test_inplace_carry_keeps_the_values(lanes: int, tmp_path: Path, build_dir) -> None:
    model_cls, contracts = _term_with(_CARRY_BODY, tmp_path)
    compiled = Compiled(model_cls, build_dir, lanes=lanes, outputs=["c_out", "c_out_lane"])
    plan = compiled.plan
    assert (plan.window["c_self"], plan.window["c_lane"], plan.window["c_peek"]) == (1, 1, 2)
    assert set(plan.carries) == {"c_self", "c_lane"}
    assert Program(plan, lanes=lanes, check=True).source().count("/* in-place carry */") == 2
    assert_same_values(compiled, contracts)

    assert plan.unreachable_t == 9500
    compiled.layout.unreachable_t = 5
    frame = Host(compiled.model_ir, compiled.layout).frame(contracts[0][1]())
    with pytest.raises(ValueError, match="t < 5"):
        list(compiled.artifact.run(frame, [1]))


def _function_body(source: str, name: str) -> str:
    """C 소스에서 그 정의의 함수입니다."""
    body = source[source.index(f"static void d_{name}(") :]
    return body[: body.index("\n}\n")]


#: 시나리오마다 다른 값을 쓰지 않는 Record 필드는 모든 레인이 함께 쓰는 스칼라로
#: 읽습니다(`uju.compiler.lanefacts.LaneFacts`).
_UNIFORM_HEAD = """

class Grid(Record):
    N: int
    POS: Annotated[Array[float], Shape(4)]
    VAL: Annotated[Array[float], Shape(4)]
    TOTAL: float
    FLAG: bool
"""

_UNIFORM_BODY = """
    def u_rec(self, t: int) -> Grid:
        rec = return_value(Grid)
        if t > 0:
            carry_into(rec, self.u_rec(t - 1))
        if rec.N == 0:
            rec.N = 3
            for i in range(int(rec.N)):
                rec.POS[i] = i + 1
        rec.FLAG = t % 2 == 0
        for i in range(int(rec.N)):
            j = int(at(rec.POS, i))
            rec.VAL[j] = at(rec.VAL, j) + self.interest_rate(t) * (1 + self.scenario_id)
        rec.TOTAL = rec.VAL[1] + rec.VAL[2]
        return rec

    def u_read(self, t: int) -> float:
        total = 0.0
        for i in range(int(self.u_rec(t).N)):
            total += at(self.u_rec(t).VAL, int(self.u_rec(t).POS[i]) % 4)
        if self.u_rec(t).FLAG:
            total += 1.0
        return total

    def u_diverge(self, t: int) -> Grid:
        rec = return_value(Grid)
        if (t + self.scenario_id) % 2 == 0:
            rec.N = 1
        rec.TOTAL = rec.N * 2.0
        rec.POS[1] = t
        return rec
"""


@pytest.mark.parametrize("lanes", [1, 4])
def test_uniform_fields_keep_the_values(lanes: int, tmp_path: Path, build_dir) -> None:
    """균일한 필드가 상한이나 첨자인 루프는 레인마다 돌지 않습니다.

    레인마다 다른 조건 안에서 쓴 필드는 균일하지 않습니다.
    """
    model_cls, contracts = _term_with(_UNIFORM_BODY, tmp_path, _UNIFORM_HEAD)
    compiled = Compiled(model_cls, build_dir, lanes=lanes)
    assert {"u_rec", "u_read", "u_diverge"} <= compiled.plan.lane
    program = Program(compiled.plan, lanes=lanes, check=True)
    assert set(program.uniform_fields["u_rec"]) == {"N", "POS", "FLAG"}
    assert set(program.uniform_fields["u_diverge"]) == {"POS", "VAL", "FLAG"}
    source = program.source()
    for name in ("u_rec", "u_read"):
        body = _function_body(source, name)
        assert "uju_range_len" not in body and "UJU_LANES" not in body, name
    assert_same_values(compiled, contracts)


#: 배열 전체를 채우는 대입(`x[...] = c`)입니다. 레인마다 다른 조건 안에서는 조건이 참인 레인만 채워야 합니다.
_WHOLE_BODY = """
    def w_refill(self, t: int) -> float:
        x = np.zeros((2, 3))
        total = 0.0
        for i in range(3):
            x[...] = 0
            x[i % 2, i] = self.interest_rate(t) + i
            total += x[0, 0] + x[1, 1] + x[0, 2]
        return total

    def w_masked(self, t: int) -> Grid:
        rec = return_value(Grid)
        if t > 0:
            carry_into(rec, self.w_masked(t - 1))
        if (t + self.scenario_id) % 2 == 0:
            rec.VAL[...] = 0
        else:
            rec.VAL[:] = t * 0.25 + self.scenario_id
        rec.POS[...] = 1.5
        rec.TOTAL = rec.VAL[0] + rec.VAL[3] + rec.POS[2]
        return rec

    def w_out(self, t: int) -> float:
        return self.w_refill(t) + self.w_masked(t).TOTAL
"""


@pytest.mark.parametrize("lanes", [1, 4])
def test_whole_fills_keep_the_values(lanes: int, tmp_path: Path, build_dir) -> None:
    """조건 밖의 채움은 루프 하나로 줄이고, 반환값을 받은 이름을 반환하면 값을 복사하지 않습니다."""
    model_cls, contracts = _term_with(_WHOLE_BODY, tmp_path, _UNIFORM_HEAD)
    compiled = Compiled(model_cls, build_dir, lanes=lanes, outputs=["w_out"])
    source = Program(compiled.plan, lanes=lanes, check=True).source()
    refill, masked = _function_body(source, "w_refill"), _function_body(source, "w_masked")
    assert f"uju_zero(L_x, {6 * lanes})" in refill and "uju_slice" not in refill
    assert masked.count("uju_slice") == 2
    assert "uju_copy(R, L_rec" not in masked
    assert_same_values(compiled, contracts)


#: 레인마다 다른 정의 안에 있는, 호스트가 계산해야 하는 식입니다(`uju.compiler.hosttrace`). 루프 변수가 키인 표 읽기,
#: 문자열 계산, 시점이 드는 키입니다. `try` 는 모든 레인이 함께 실패할 때만 컴파일합니다.
_TRACE_HEAD = "\nfrom uju import num_to_text\n"
_TRACE_BODY = """
    def h_loop(self, t: int) -> float:
        total = 0.0
        name = "ra" + "tes"
        for k in range(2):
            sex = "M" if k == 0 else "F"
            total += self.table_lookup(name, self.prod, sex, "QX") * self.interest_rate(t)
        return total + self.table_lookup("rates", self.prod, "M" if t % 2 == 0 else "F", "LOAD")

    def h_time(self, t: int) -> float:
        if t >= 2:
            label = num_to_text(t % 3, 0)
            if label == "1":
                return self.interest_rate(t) + self.table_lookup("rates", self.prod, self.sex, "LOAD")
        return self.interest_rate(t)

    @property
    def h_prop(self) -> float:
        acc = 0.0
        for k in range(3):
            acc += self.table_lookup("rates", "A" if k % 2 == 0 else "B", self.sex, "QX")
        return acc * self.interest_rate(1)

    @property
    def h_try(self) -> float:
        try:
            return self.interest_rate(self.age // 10)
        except IndexError:
            return -1.0

    @property
    def h_try_fail(self) -> float:
        try:
            return self.interest_rate(self.age * 1000)
        except IndexError:
            return -1.0

    def h_out(self, t: int) -> float:
        return self.h_loop(t) + self.h_time(t) + self.h_prop + self.h_try + self.h_try_fail
"""


@pytest.mark.parametrize("lanes", [1, 4])
def test_host_expressions_in_lane_definitions_keep_the_values(lanes: int, tmp_path: Path, build_dir) -> None:
    model_cls, contracts = _term_with(_TRACE_BODY, tmp_path, _TRACE_HEAD)
    compiled = Compiled(model_cls, build_dir, lanes=lanes)
    assert not compiled.excluded
    assert {"h_loop", "h_time", "h_prop"} <= set(compiled.plan.traces)
    assert {"h_try", "h_try_fail"} <= compiled.plan.lane
    assert_same_values(compiled, contracts)


#: 시나리오마다 다른 값에 의존하는 호스트 식과, 일부 레인만 실패할 수 있는 `try` 입니다.
_TRACE_REJECT_BODY = """
    def r_lane_key(self, t: int) -> float:
        return self.table_lookup("rates", self.prod, "M" if self.interest_rate(t) > 0.03 else "F", "QX")

    def r_lane_guard(self, t: int) -> float:
        if self.interest_rate(t) > 0.03:
            return self.table_lookup("rates", self.prod, "M" if t % 2 == 0 else "F", "QX")
        return 0.0

    @property
    def r_lane_try(self) -> float:
        try:
            return self.interest_rate(int(self.interest_rate(0) * 1000))
        except IndexError:
            return -1.0

    @property
    def r_lane_power(self) -> float:
        try:
            x = 2
            x **= self.scenario_id - 2
            return x * 1.0
        except ValueError:
            return -1.0
"""


def test_lane_dependent_host_expressions_are_refused(tmp_path: Path) -> None:
    model_cls, _contracts = _term_with(_TRACE_REJECT_BODY, tmp_path)
    view = build_model_ir(model_cls).view(None)
    for name, expected in [
        ("r_lane_key", "reads a lane value"),
        ("r_lane_guard", "is under a lane condition"),
        ("r_lane_try", "can fail per lane"),
        ("r_lane_power", "can fail per lane"),
    ]:
        with pytest.raises(CompileError, match=expected) as caught:
            build_plan(view, model_spec(model_cls), [name])
        assert name in caught.value.names


# =============================================================================
# 무작위 모델
# =============================================================================

#: Windows 의 C 컴파일러가 쓰는 `exp` 와 `log` 는 CPython 이 쓰는 것과 마지막 비트 한두 개가 다를 수 있습니다. 그래서
#: Windows 에서 이 함수를 부르는 모델은 상대 허용오차로 비교합니다. Linux 에서는 둘 다 glibc 라 바이트까지 같습니다.
WINDOWS_LIBM_RTOL = 1e-13


@pytest.mark.parametrize("seed", range(24))
def test_random_models_match_the_interpreter(seed: int, tmp_path: Path, build_dir, request) -> None:
    source = RandomModel(seed).source()
    model_cls, contracts = term_contracts(tmp_path / "random_term", source)
    compiled = Compiled(model_cls, build_dir, lanes=(1, 2, 4)[seed % 3])
    platform_libm = sys.platform == "win32" and ("math.exp" in source or "math.log" in source)
    with source_kept(request, source):
        assert_same_values(compiled, contracts, rtol=WINDOWS_LIBM_RTOL if platform_libm else None)
