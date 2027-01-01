"""`uju check` 의 `property_t` 점검입니다. 프로퍼티에는 시점이 없어 `t` 를 읽으면 실행할 때 `NameError` 가 납니다."""

from __future__ import annotations

import pytest
from modelsource import function_node, marked_line

from uju import Uju
from uju.analysis.staticgates import PROPERTY_T, free_t_reads
from uju.cli import output as cli_output
from uju.cli.check import shape
from uju.cli.check.model import check_model


def _line(marker: str) -> int:
    return marked_line(__file__, marker)


def _reads(body: str) -> list[int]:
    return free_t_reads(function_node(body, "def loaded(self) -> float:"))


def test_a_free_t_is_counted_once_per_line() -> None:
    assert _reads("return 2.0 * t + t") == [2]


@pytest.mark.parametrize(
    "body",
    [
        "t = 3\nreturn 2.0 * t",
        "return sum(t for t in range(3))",
        "for t in range(3):\n    pass\nreturn 1.0",
        "def inner(t):\n    return t\nreturn inner(1)",
        "return (t := 3) + t",
        "with open('x') as t:\n    return 1.0",
        "import t\nreturn 1.0",
        "return 1.0",
    ],
)
def test_a_bound_t_is_not_counted(body) -> None:
    assert _reads(body) == []


class _FreeT(Uju):
    @property
    def loaded(self) -> float:
        return 2.0 * t  # noqa: F821  # 자유-t

    def x(self, t: int) -> float:
        return float(t)


class _BoundT(Uju):
    @property
    def loaded(self) -> float:
        t = 3
        return 2.0 * t


def test_the_finding_says_attribute_and_line() -> None:
    (found,) = PROPERTY_T.findings(_FreeT)
    assert found.fields == {"attribute": "loaded", "line": _line("자유-t")}
    assert PROPERTY_T.findings(_BoundT) == []


def test_a_t_that_resolves_in_the_closure_is_not_free() -> None:
    t = 3

    class Model(Uju):
        @property
        def loaded(self) -> float:
            return 2.0 * t

    assert PROPERTY_T.findings(Model) == []


# =============================================================================
# uju check
# =============================================================================
MODEL_INIT = '''"""프로퍼티가 t 를 읽는 모델입니다."""
from uju import Uju


class Model(Uju):
    @property
    def loaded(self) -> float:
        return 2.0 * t

    def cash(self, t: int) -> float:
        return self.loaded + t
'''

#: `MODEL_INIT` 에서 `return 2.0 * t` 의 줄.
T_LINE = 8


def test_the_sample_line_matches_the_source() -> None:
    assert MODEL_INIT.splitlines()[T_LINE - 1].strip() == "return 2.0 * t"


def test_check_reports_the_site_and_exits_non_zero(load_package, capsys) -> None:
    module, model_cls = load_package("propertytmodel", MODEL_INIT)

    with cli_output.json_output(True) as report:
        status = check_model(module, model_cls)

    err = capsys.readouterr().err
    assert status == 1
    assert f"[error] loaded:{T_LINE}: free name t in a property body" in err
    assert PROPERTY_T.hint in err
    errors = [item for item in report.items if item["status"] == "error"]
    assert [(item["name"], item["attribute"], item["line"]) for item in errors] == [("property_t", "loaded", T_LINE)]


def test_check_says_ok_without_a_free_t(capsys) -> None:
    assert shape.report_static_gate(PROPERTY_T, _BoundT)
    assert "[ok] no free name t in property bodies" in capsys.readouterr().out
