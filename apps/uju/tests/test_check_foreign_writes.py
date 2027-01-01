"""`uju check` 의 `foreign_writes` 점검입니다.

`self.acc[0] = …` 처럼 다른 속성의 값을 고치면, 읽는 쪽이 고치기 전의 값을 볼지 고친 값을 볼지가 계산 순서에 따라
달라집니다.
"""

from __future__ import annotations

from typing import Annotated

import pytest
from modelsource import function_node, marked_line

from uju import Array, Shape, Uju, return_value
from uju.analysis.foreignwrites import foreign_writes
from uju.analysis.staticgates import FOREIGN_WRITES
from uju.cli import output as cli_output
from uju.cli.check import shape
from uju.cli.check.model import check_model


def _line(marker: str) -> int:
    return marked_line(__file__, marker)


def _writes(body: str) -> list[tuple[str, str]]:
    return [(target, form) for _, target, form in foreign_writes(function_node(body), "loaded", arrays={"acc"})]


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("self.acc[0] = self.acc[0] + float(t)\nreturn self.acc[0]", [("acc", "self.acc[0]")]),
        ("self.acc[0] += 1.0\nreturn 0.0", [("acc", "self.acc[0]")]),
        ("self.REC.X = 1.0\nreturn 0.0", [("REC", "self.REC.X")]),
        ("self.REC(t).X = 1.0\nreturn 0.0", [("REC", "self.REC(t).X")]),
        ("self.REC(t).X[2] = 1.0\nreturn 0.0", [("REC", "self.REC(t).X[2]")]),
        ("self.acc[0], k = 1.0, 2\nreturn float(k)", [("acc", "self.acc[0]")]),
        ("self.acc[0]: float = 1.0\nreturn 0.0", [("acc", "self.acc[0]")]),
    ],
)
def test_writing_into_another_attribute_is_counted(body, expected) -> None:
    assert _writes(body) == expected


@pytest.mark.parametrize(
    "body",
    [
        "arr = return_value()\narr[0] = 1.0\nreturn arr[0]",
        "self.loaded[0] = 1.0\nreturn 0.0",
        "self.SCRATCH = t * 2.0\nreturn self.SCRATCH",
        "xs = [0.0]\nxs[0] = self.acc[0]\nreturn xs[0]",
        "k = self.acc[0] + 1.0\nreturn k",
    ],
)
def test_own_slot_local_and_plain_self_assignments_pass(body) -> None:
    assert _writes(body) == []


class _Mutates(Uju):
    @property
    def acc(self) -> Annotated[Array[float], Shape(3)]:
        arr = return_value()
        arr[0] = 1.0
        return arr

    def writer(self, t: int) -> float:
        self.acc[0] = self.acc[0] + float(t)  # 다른-속성-쓰기
        return self.acc[0]


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("a = self.acc\na[0] += 1.0\nreturn a[0]", [("acc", "a[0]")]),
        ("a = self.acc\na[:] = 2.0\nreturn a[0]", [("acc", "a[:]")]),
        ("rec = self.REC(t)\nrec.X = 1.0\nreturn rec.X", [("REC", "rec.X")]),
        ("xs = self.REC(t).X\nxs[1] = 1.0\nreturn xs[1]", [("REC", "xs[1]")]),
        ("a = self.acc\na.fill(0.0)\nreturn a[0]", [("acc", "a.fill")]),
        ("a = self.acc\na += 1.0\nreturn a[0]", [("acc", "a")]),
    ],
)
def test_writing_through_a_local_alias_is_counted(body, expected) -> None:
    assert _writes(body) == expected


@pytest.mark.parametrize(
    "body",
    [
        "a = self.acc.copy()\na[0] += 1.0\nreturn a[0]",
        "a = self.SCALAR\na += 1.0\nreturn a",
        "a = self.acc[0]\na += 1.0\nreturn a",
        "a = self.loaded(t - 1)\nreturn a + 1.0",
    ],
)
def test_aliases_that_do_not_write_pass(body) -> None:
    assert _writes(body) == []


def _clear_first(rows, scale):
    rows[0] = scale


def _add_one(value):
    value += 1.0
    return value


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ("_clear_first(self.acc, 0.0)\nreturn 0.0", [("acc", "rows[0] inside _clear_first(…)")]),
        ("_clear_first(scale=0.0, rows=self.acc)\nreturn 0.0", [("acc", "rows[0] inside _clear_first(…)")]),
        ("a = self.acc\n_clear_first(a, 0.0)\nreturn 0.0", [("acc", "rows[0] inside _clear_first(…)")]),
        ("return _add_one(self.acc)[0]", [("acc", "value inside _add_one(…)")]),
        ("return _add_one(self.acc[0])", []),
        ("_clear_first(self.loaded, self.acc[0])\nreturn 0.0", []),
    ],
    ids=["positional", "keyword", "alias", "whole-array", "one-element", "only-read"],
)
def test_writing_inside_a_helper_function_is_counted(body, expected) -> None:
    """다른 속성의 값을 함수에 넘기고 그 함수가 인자를 고치는 경우입니다."""
    found = foreign_writes(function_node(body), "loaded", globals(), arrays={"acc"})
    assert [(target, form) for _, target, form in found] == expected


def test_the_finding_says_attribute_line_target_and_form() -> None:
    (found,) = FOREIGN_WRITES.findings(_Mutates)
    assert found.fields == {
        "attribute": "writer",
        "line": _line("다른-속성-쓰기"),
        "target": "acc",
        "form": "self.acc[0]",
    }


# =============================================================================
# uju check
# =============================================================================
MODEL_INIT = '''"""시간 메서드가 프로퍼티의 배열을 고치는 모델입니다."""
from typing import Annotated

from uju import Array, Shape, Uju, return_value


class Model(Uju):
    @property
    def acc(self) -> Annotated[Array[float], Shape(3)]:
        arr = return_value()
        arr[0] = 1.0
        return arr

    def writer(self, t: int) -> float:
        self.acc[0] = self.acc[0] + float(t)
        return self.acc[0]
'''

#: `MODEL_INIT` 에서 `self.acc[0] = …` 의 줄.
WRITE_LINE = 15


def test_the_sample_line_matches_the_source() -> None:
    assert MODEL_INIT.splitlines()[WRITE_LINE - 1].strip() == "self.acc[0] = self.acc[0] + float(t)"


def test_check_reports_the_site_and_exits_non_zero(load_package, capsys) -> None:
    module, model_cls = load_package("foreignwritemodel", MODEL_INIT)

    with cli_output.json_output(True) as report:
        status = check_model(module, model_cls)

    err = capsys.readouterr().err
    assert status == 1
    assert f"[error] writer:{WRITE_LINE}: writes to the slot of another attribute acc: self.acc[0]" in err
    assert FOREIGN_WRITES.hint in err
    errors = [item for item in report.items if item["status"] == "error"]
    assert [(item["name"], item["attribute"], item["line"], item["target"], item["form"]) for item in errors] == [
        ("foreign_writes", "writer", WRITE_LINE, "acc", "self.acc[0]")
    ]


def test_check_says_ok_when_every_write_is_to_the_own_slot(capsys) -> None:
    class Model(Uju):
        @property
        def acc(self) -> Annotated[Array[float], Shape(3)]:
            arr = return_value()
            arr[0] = 1.0
            return arr

        def reader(self, t: int) -> float:
            self.SCRATCH = self.acc[0] + float(t)
            return self.SCRATCH

    assert shape.report_static_gate(FOREIGN_WRITES, Model)
    assert "[ok] no definition writes to the return value of another attribute" in capsys.readouterr().out
