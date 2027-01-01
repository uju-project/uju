"""반환하는 Record 의 필드를 시점으로 쓰는 읽기가 앞 시점인지 증명합니다(`uju.analysis.timeindex`).

`rec.SEEN` 에 넣는 값이 언제나 `t` 이하이고 나머지는 앞 시점에서 옮겨 온 값이면, `bonus(int(rec.SEEN))` 은 `t` 보다 뒤를
읽지 않습니다. 증명하지 못하면 C 엔진이 실행하면서 검사합니다.
"""

from __future__ import annotations

import ast
import math

import numpy as np
import pytest

from uju import Record, Uju, carry_into, return_value
from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.timeindex import TimeIndexScope

MONTHS = 8
NUM_SCENARIOS = 2
INF = math.inf


class _Risk(Record):
    SEEN: float
    VAL: float


class _Count(Record):
    N: int
    VAL: float


class _Base(Uju):
    def bonus(self, t: int) -> float:
        if t == 0:
            return 1.0 + self.scenario_id
        return self.bonus(t - 1) * 1.1 + t


class _PastField(_Base):
    """앞 시점의 값을 받는 필드 `SEEN` 에 `t` 와 `t - 1` 만 넣고, 분기 안에서 `bonus(int(rec.SEEN))` 를 읽습니다."""

    def risk(self, t: int) -> _Risk:
        rec = return_value(_Risk)
        if t > 0:
            carry_into(rec, self.risk(t - 1))
        if t % 3 == 0:
            rec.SEEN = t
        elif t % 3 == 1 and t != 0:
            rec.SEEN = t - 1
        if t >= 2:
            rec.VAL = self.bonus(int(rec.SEEN)) + rec.SEEN
        return rec

    def out(self, t: int) -> float:
        return self.risk(t).VAL


class _FutureField(_Base):
    """한 분기가 `t + 1` 을 넣습니다. 필드의 값이 `t` 보다 클 수 있으므로 실행할 때 검사합니다."""

    def risk(self, t: int) -> _Risk:
        rec = return_value(_Risk)
        if t > 0:
            carry_into(rec, self.risk(t - 1))
        if t == 5:
            rec.SEEN = t + 1
        elif t % 2 == 0:
            rec.SEEN = t
        if t >= 2:
            rec.VAL = self.bonus(int(rec.SEEN))
        return rec

    def out(self, t: int) -> float:
        return self.risk(t).VAL


def _scaled_bonus(model, t: int) -> float:
    return model.bonus(t) * 2.0


class _EscapingSelf(_Base):
    """`self` 를 넘겨받은 도우미가 필드를 고칠 수 있으므로 필드의 값을 알 수 없습니다."""

    def risk(self, t: int) -> _Risk:
        rec = return_value(_Risk)
        if t > 0:
            carry_into(rec, self.risk(t - 1))
        rec.SEEN = t
        if t >= 2:
            rec.VAL = self.bonus(int(rec.SEEN)) + _scaled_bonus(self, t)
        return rec


def _python_values(model_cls, name: str) -> list[list[float]]:
    model = model_cls(projection_months=MONTHS)
    model._set_policies(np.array([(0,)], dtype=[("Z", "i4")]))
    rows = []
    for scenario in range(NUM_SCENARIOS):
        model.scenario_id = scenario
        model._clear_caches("scenario_id")
        rows.append([float(getattr(model, name)(t)) for t in range(MONTHS)])
    return rows


def test_a_self_escape_keeps_the_field_unknown() -> None:
    analyzer = ModelAnalyzer(_EscapingSelf)
    assert ("bonus", "int(rec.SEEN)", -INF, INF) in analyzer.attributes["risk"].same_step_reads


def test_the_check_gate_passes_the_proven_read(capsys) -> None:
    from uju.cli.check import times

    assert times.report_same_step_reads(ModelAnalyzer(_PastField), ["out"]) is True
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert "risk reads bonus(int(rec.SEEN)): layer 0" in text
    assert "[warning]" not in text


_HEAD = (
    "def risk(self, t):\n    rec = return_value(records.risk)\n"
    "    if t > 0:\n        carry_into(rec, self.risk(t - 1))\n"
)


def _offsets(body: str, index: str = "int(rec.SEEN)", *, head: str = _HEAD, record: type = _Risk):
    tree = ast.parse(head + body)
    (call,) = [
        node for node in ast.walk(tree) if ast.unparse(node) == f"self.bonus({index})" and type(node) is ast.Call
    ]
    return TimeIndexScope(tree, record=record).relation(call.args[0], call)


@pytest.mark.parametrize(
    ("body", "index", "expected"),
    [
        # 처음 값이 0 이라 `t - 2` 만 대입해도 상한은 0 입니다.
        ("    rec.SEEN = t - 2\n    if t > 3:\n        x = self.bonus(int(rec.SEEN))\n", "int(rec.SEEN)", 0.0),
        (
            "    rec.SEEN = t\n    if t > 3:\n        x = self.bonus(int(rec.SEEN - 1))\n",
            "int(rec.SEEN - 1)",
            -1.0,
        ),
        # `t >= 12` 안에서 `12` 는 `t` 를 넘지 않습니다.
        (
            "    if t >= 12:\n        rec.SEEN = 12\n    if t > 3:\n        x = self.bonus(int(rec.SEEN))\n",
            "int(rec.SEEN)",
            0.0,
        ),
        # 필드를 지역 변수에 넣어 읽습니다.
        ("    rec.SEEN = t\n    k = int(rec.SEEN)\n    if t > 3:\n        x = self.bonus(k)\n", "k", 0.0),
        # 앞 시점의 Record 에서 필드 하나를 읽기만 합니다.
        (
            (
                "    if t > 1:\n        rec.VAL = self.risk(t - 1).VAL * 0.5\n    rec.SEEN = t\n"
                "    if t > 3:\n        x = self.bonus(int(rec.SEEN))\n"
            ),
            "int(rec.SEEN)",
            0.0,
        ),
        ("    rec.SEEN = t + 1\n    if t > 3:\n        x = self.bonus(int(rec.SEEN))\n", "int(rec.SEEN)", 1.0),
    ],
)
def test_proven_field_bounds(body: str, index: str, expected: float) -> None:
    assert _offsets(body, index) == (-INF, expected)


@pytest.mark.parametrize(
    "body",
    [
        # 프로퍼티의 값
        "    rec.SEEN = self.DUR0\n",
        # 시점마다 쌓는 값
        "    rec.SEEN += 1\n",
        # 튜플 풀기
        "    rec.SEEN, y = t, 0\n",
        # 다른 이름으로 고친 필드
        "    other = rec\n    other.SEEN = t + 5\n",
        # 도우미에 넘긴 Record
        "    bump(rec)\n",
        "    setattr(rec, 'SEEN', t + 5)\n",
        # Record 를 담은 변수에 다른 값을 대입
        "    for rec in range(3):\n        pass\n",
        # 앞 시점 Record 를 정의 안에서 고침
        "    self.risk(t - 1).SEEN = t + 5\n",
        # 앞 시점 Record 를 도우미에 넘김
        "    bump(self.risk(t - 1))\n",
        # `t` 에 다른 값을 대입
        "    t = t + 1\n    rec.SEEN = t\n",
        # 중첩 함수
        "    def g(t):\n        rec.SEEN = t\n    g(t + 3)\n",
        # 다른 Record 를 반환하면 다음 시점이 그 값을 옮겨 받습니다.
        "    rec.SEEN = t\n    return self.OTHER(t)\n",
    ],
)
def test_unproven_field_forms(body: str) -> None:
    code = body + "    if t > 3:\n        x = self.bonus(int(rec.SEEN))\n"
    assert _offsets(code) == (-INF, INF)


@pytest.mark.parametrize(
    "head",
    [
        # 뒤 시점에서 옮겨 받음
        "def risk(self, t):\n    rec = return_value(records.risk)\n    carry_into(rec, self.risk(t + 1))\n",
        # 다른 정의에서 옮겨 받음
        (
            "def risk(self, t):\n    rec = return_value(records.risk)\n"
            "    if t > 0:\n        carry_into(rec, self.OTHER(t - 1))\n"
        ),
        # `t` 가 0 일 때 -1 시점을 읽습니다.
        "def risk(self, t):\n    rec = return_value(records.risk)\n    carry_into(rec, self.risk(t - 1))\n",
        # 지역 변수에 받아서 옮김
        (
            "def risk(self, t):\n    rec = return_value(records.risk)\n    prev = self.risk(t - 1)\n"
            "    if t > 0:\n        carry_into(rec, prev)\n"
        ),
    ],
)
def test_unproven_carries(head: str) -> None:
    code = "    rec.SEEN = t\n    if t > 3:\n        x = self.bonus(int(rec.SEEN))\n"
    assert _offsets(code, head=head) == (-INF, INF)


def test_an_integer_field_needs_integral_writes() -> None:
    head = "def risk(self, t):\n    rec = return_value(records.risk)\n"
    proven = "    rec.N = t - 1\n    if t > 3:\n        x = self.bonus(rec.N)\n"
    assert _offsets(proven, "rec.N", head=head, record=_Count) == (-INF, 0.0)
    # 정수 필드에 실수를 대입하면 0 쪽으로 잘려, 음수는 커집니다.
    truncated = "    rec.N = t / 2\n    if t > 3:\n        x = self.bonus(rec.N)\n"
    assert _offsets(truncated, "rec.N", head=head, record=_Count) == (-INF, INF)


def test_without_the_record_class_nothing_changes() -> None:
    tree = ast.parse(_HEAD + "    rec.SEEN = t\n")
    read = ast.parse("int(rec.SEEN)", mode="eval").body
    assert TimeIndexScope(tree).relation(read) == (-INF, INF)
    assert TimeIndexScope(tree, record=_Risk).relation(read) == (-INF, 0.0)
