"""코드 화면에서 이름의 종류와, 누르면 여는 변수를 찾습니다."""

from __future__ import annotations

from pathlib import Path

import pytest

from ujuboard.artifacts.index import ProductIndex
from ujuboard.graph.highlight import Highlighter

#: 변수는 `rate`, Record `Flow` 를 반환하는 `flow`, 시점마다 `Flow` 를 반환하는 `flows` 입니다.
INDEX = ProductIndex(
    folder=Path(),
    products=[],
    product=None,
    graph={
        "rate": {"name": "rate"},
        "flow": {"name": "flow", "record": "Flow"},
        "flows": {"name": "flows", "record": "Flow"},
    },
    definitions={},
    records=[
        {
            "name": "Flow",
            "fields": [{"name": "amount", "data_kind": "scalar"}, {"name": "parts", "data_kind": "array"}],
        }
    ],
    enums=[{"name": "Sex"}],
)


def _names(body: str) -> dict[str, dict]:
    """`body` 를 본문으로 하는 정의에서 찾은 이름입니다. 이름이 여러 번 있으면 마지막 것입니다."""
    source = f"def x(self, t):\n    {body}\n"
    lines = source.splitlines()
    marks = Highlighter(INDEX).marks(source)
    return {lines[mark["line"]][mark["start"] : mark["end"]]: mark for mark in marks if mark["kind"][:7] != "bracket"}


@pytest.mark.parametrize(
    ("body", "name", "kind"),
    [
        ("return self.rate", "rate", "variable"),
        ("return self.flows(t)", "flows", "function"),
        ("return np.zeros(3)", "np", "type"),
        ("return np.zeros(3)", "zeros", "function"),
        ("return return_value(Flow)", "Flow", "type"),
        ("return Sex.MALE", "MALE", "constant"),
        ("return enums.Sex.MALE", "Sex", "type"),
        ("return AGE_CAP", "AGE_CAP", "constant"),
        ("total = 1\n    return total", "total", "variable"),
        ("return self.rate", "t", "variable"),
        ("return max(1, 2, key=abs)", "key", "variable"),
    ],
)
def test_names_have_a_kind(body, name, kind) -> None:
    assert _names(body)[name]["kind"] == kind


def test_a_local_object_is_not_a_module() -> None:
    """정의 안에서 값을 넣은 이름은 그 속성을 읽어도 모듈로 보지 않습니다."""
    assert _names("out = self.flow\n    return out.amount")["out"]["kind"] == "variable"


@pytest.mark.parametrize(
    ("body", "name", "link"),
    [
        ("return self.rate", "rate", {"variable": "rate"}),
        ("return self.flow.amount", "amount", {"variable": "flow"}),
        ("return self.flow.parts[0]", "parts", {"variable": "flow", "field": "parts"}),
        ("return self.flows(t).parts", "parts", {"variable": "flows", "field": "parts"}),
        ("return self.valuation_year", "valuation_year", {}),
        ("return self.flow.missing", "missing", {}),
        ("return other.flow.parts", "parts", {}),
    ],
)
def test_names_of_variables_open_them(body, name, link) -> None:
    mark = _names(body)[name]
    assert {key: mark[key] for key in ("variable", "field") if key in mark} == link


def test_places_count_utf16_units() -> None:
    """화면은 글자의 위치를 UTF-16 단위로 셉니다. 한글은 하나이고 이모지는 둘입니다."""
    (_x, y) = Highlighter(INDEX).marks('x = "가😀", y')
    assert (y["start"], y["end"]) == (11, 12)


def test_an_indented_source_keeps_its_places() -> None:
    """왼쪽 끝에서 시작하는 docstring 줄이 있으면 색인의 소스는 들여쓴 그대로입니다."""
    marks = Highlighter(INDEX).marks(
        '    def x(self, t):\n        """Title\ntext\n        """\n        return self.rate'
    )
    assert {"line": 4, "start": 20, "end": 24, "kind": "variable", "variable": "rate"} in marks
    assert [mark["line"] for mark in marks if mark["kind"] == "bracket0"] == [0, 0]


def test_brackets_have_their_depth() -> None:
    marks = Highlighter(INDEX).marks('f(a[(1)], "(")')
    assert [(mark["start"], mark["kind"]) for mark in marks if mark["kind"].startswith("bracket")] == [
        (1, "bracket0"),
        (3, "bracket1"),
        (4, "bracket2"),
        (6, "bracket2"),
        (7, "bracket1"),
        (13, "bracket0"),
    ]
