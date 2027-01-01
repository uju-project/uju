"""부를 수 없는 이름을 부르는 정의가 있으면 분석을 중단하고, 어떻게 불러야 하는지 적습니다.

모델과 uju 어디에도 없는 `self.X(…)` 와, `self.` 없이 부른 프레임워크 메서드가 대상입니다.
"""

from __future__ import annotations

from enum import StrEnum

import numpy as np
import pytest
from modelsource import marked_line

import uju
from uju import ModelSpec, Uju, case
from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.findings import GateError
from uju.analysis.wrongcalls import BARE_CALL, SELF_CALL, wrong_call_hint
from uju.build import builder
from uju.build import vars as build_vars
from uju.cli.check import shape
from uju.cli.check.model import check_model
from uju.tablemethods import _TableReader

FUNCTION_AT = "`at` is a function; call it as `at(…)` (`from uju import at`)"
METHOD_TABLE_LOOKUP = "`table_lookup` is a method; call it as `self.table_lookup(…)`"
NOWHERE = "this name is in neither the model nor uju"


def _line(marker: str) -> int:
    return marked_line(__file__, marker)


def _found(model_cls: type, **kwargs) -> list[tuple[str, int, str, str]]:
    """분석이 찾은 문제의 `(속성, 줄, 호출, 안내)` 입니다."""
    with pytest.raises(GateError) as caught:
        ModelAnalyzer(model_cls, **kwargs)
    assert caught.value.check == "call_forms"
    fields = [found.fields for found in caught.value.findings]
    return [(item["attribute"], item["line"], item["form"], item["hint"]) for item in fields]


# =============================================================================
# 잘못된 호출과 안내
# =============================================================================


class _FunctionAsMethod(Uju):
    @property
    def out(self) -> float:
        values = np.zeros(3)
        return float(self.at(values, 1))  # 함수를-메서드로


class _Typo(Uju):
    @property
    def rate(self) -> float:
        return float(self.table_lokup("T", 1))  # 오타


class _Nowhere(Uju):
    def out(self, t: int) -> float:
        return float(self.no_such_name()) + t  # 없는-이름


class _BareMethod(Uju):
    @property
    def rate(self) -> float:
        return float(table_lookup("T", 1))  # noqa: F821  # 맨이름-메서드


class _TextHelperAsMethod(Uju):
    @property
    def head(self) -> str:
        return self.text_left("ABC", 2)  # 문자-도우미를-메서드로


class _CarryAsMethod(Uju):
    def out(self, t: int) -> float:
        values = np.zeros(1)
        self.carry_into(values, values)  # 이월을-메서드로
        return float(t)


class _UnknownMethod(Uju):
    @property
    def rate(self) -> float:
        return float(self.find_row("T", AGE=30)["RATE"])  # 없는-메서드


def test_a_uju_function_called_as_a_method_says_it_is_a_function() -> None:
    assert _found(_FunctionAsMethod) == [("out", _line("함수를-메서드로"), "self.at(…)", FUNCTION_AT)]


@pytest.mark.parametrize(
    ("model_cls", "attribute", "marker", "name"),
    [
        (_TextHelperAsMethod, "head", "문자-도우미를-메서드로", "text_left"),
        (_CarryAsMethod, "out", "이월을-메서드로", "carry_into"),
    ],
)
def test_a_text_helper_or_the_carry_called_as_a_method_says_it_is_a_function(
    model_cls, attribute, marker, name
) -> None:
    assert _found(model_cls) == [
        (
            attribute,
            _line(marker),
            f"self.{name}(…)",
            f"`{name}` is a function; call it as `{name}(…)` (`from uju import {name}`)",
        )
    ]


def test_a_typo_suggests_the_close_name() -> None:
    [(attribute, line, form, hint)] = _found(_Typo)

    assert (attribute, line, form) == ("rate", _line("오타"), "self.table_lokup(…)")
    assert hint == f"{NOWHERE}; did you mean `table_lookup`?"


def test_a_name_that_is_nowhere_says_so() -> None:
    assert _found(_Nowhere) == [("out", _line("없는-이름"), "self.no_such_name(…)", NOWHERE)]


def test_a_bare_framework_method_says_it_is_a_method() -> None:
    assert _found(_BareMethod) == [("rate", _line("맨이름-메서드"), "table_lookup(…)", METHOD_TABLE_LOOKUP)]


def test_a_method_that_uju_does_not_have_is_a_name_that_is_nowhere() -> None:
    assert _found(_UnknownMethod) == [("rate", _line("없는-메서드"), "self.find_row(…)", NOWHERE)]


def test_the_error_message_says_attribute_line_form_and_hint() -> None:
    with pytest.raises(ValueError) as caught:
        ModelAnalyzer(_FunctionAsMethod)

    message = str(caught.value)
    assert f"out:{_line('함수를-메서드로')}: self.at(…); {FUNCTION_AT}" in message
    assert caught.value.hint in message


# =============================================================================
# 올바른 호출
# =============================================================================


class _SelfMethod(Uju):
    @property
    def rate(self) -> float:
        return float(self.table_lookup("T", 1))


class _LocalFunction(Uju):
    @property
    def rate(self) -> float:
        table_lookup = self.table_lookup
        return float(table_lookup("T", 1))

    def out(self, t: int) -> float:
        def table_cell(name: str, key: int) -> float:
            return float(key)

        return table_cell("T", t) + self.rate


class _OwnPlainMethod(Uju):
    @property
    def rate(self) -> float:
        return self._scaled(0.5)

    def _scaled(self, value: float) -> float:
        return value * 2.0


@pytest.mark.parametrize("model_cls", [_SelfMethod, _LocalFunction, _OwnPlainMethod])
def test_calls_that_resolve_pass(model_cls: type) -> None:
    assert all(info.wrong_calls == [] for info in ModelAnalyzer(model_cls).attributes.values())


def test_a_bare_name_bound_in_a_closure_passes() -> None:
    def table_lookup(name: str, key: int) -> float:
        return float(key)

    class Own(Uju):
        @property
        def rate(self) -> float:
            return table_lookup("T", 1)

    assert ModelAnalyzer(Own).attributes["rate"].wrong_calls == []


class _Product(StrEnum):
    TL = "TL"
    UL = "UL"


class _CaseFunctionAsMethod(Uju):
    uju_spec = ModelSpec(products=_Product)

    @case(_Product.TL)
    def out(self, t: int) -> float:
        return float(t)

    @case(_Product.UL)
    def out(self, t: int) -> float:
        return float(self.at(np.zeros(3), t))  # 상품-UL


def test_case_definitions_are_checked_one_by_one() -> None:
    expected = [("out", _line("상품-UL"), "self.at(…)", FUNCTION_AT)]

    assert _found(_CaseFunctionAsMethod) == expected
    assert _found(_CaseFunctionAsMethod, product=_Product.UL) == expected
    assert ModelAnalyzer(_CaseFunctionAsMethod, product=_Product.TL).attributes["out"].wrong_calls == []


# =============================================================================
# 안내가 아는 이름
# =============================================================================


def test_the_function_hint_follows_uju_all(monkeypatch) -> None:
    def fresh_idiom(value: float) -> float:
        return value

    monkeypatch.setattr(uju, "__all__", (*uju.__all__, "fresh_idiom"))
    monkeypatch.setattr(uju, "fresh_idiom", fresh_idiom, raising=False)

    class Model(Uju):
        @property
        def rate(self) -> float:
            return self.fresh_idiom(0.5)

    [(_attribute, _line_number, form, hint)] = _found(Model)
    assert form == "self.fresh_idiom(…)"
    assert hint == "`fresh_idiom` is a function; call it as `fresh_idiom(…)` (`from uju import fresh_idiom`)"


def test_the_method_hint_and_close_names_follow_the_framework_classes(monkeypatch) -> None:
    def fetch(self, name: str, key: int) -> float:
        return float(key)

    # 이 함수의 이름이 `table_fetch` 이면 모델이 부르는 `table_fetch(…)` 가 이 함수를 찾습니다.
    monkeypatch.setattr(_TableReader, "table_fetch", fetch, raising=False)

    class Model(Uju):
        @property
        def rate(self) -> float:
            return table_fetch("T", 1)  # noqa: F821

        def out(self, t: int) -> float:
            return self.table_fetc("T", t)

    hints = {form: hint for _attribute, _line_number, form, hint in _found(Model)}
    assert hints == {
        "table_fetch(…)": "`table_fetch` is a method; call it as `self.table_fetch(…)`",
        "self.table_fetc(…)": f"{NOWHERE}; did you mean `table_fetch`?",
    }
    assert wrong_call_hint(BARE_CALL, "table_fetch") == hints["table_fetch(…)"]


def test_close_names_include_model_attributes() -> None:
    assert wrong_call_hint(SELF_CALL, "CASH_FLOWW", ["CASH_FLOW"]) == f"{NOWHERE}; did you mean `CASH_FLOW`?"


# =============================================================================
# uju build, uju index, uju check
# =============================================================================

MODEL_INIT = '''"""프로퍼티가 uju 함수 `at` 을 메서드로 부르는 모델입니다."""
import numpy as np

from uju import Uju


class Model(Uju):
    @property
    def rate(self) -> float:
        return float(self.at(np.zeros(3), 1))

    def cash(self, t: int) -> float:
        return self.rate + t
'''

#: `MODEL_INIT` 에서 `self.at(…)` 의 줄.
AT_LINE = 10

MODEL_OWN_TABLE_LOOKUP = '''"""모듈에 자신의 함수 `table_lookup` 이 있는 모델입니다."""
from uju import Uju


def table_lookup(name: str, key: int) -> float:
    return float(key)


class Model(Uju):
    @property
    def rate(self) -> float:
        return table_lookup("T", 1)

    def cash(self, t: int) -> float:
        return self.rate + t
'''


def test_the_sample_line_matches_the_source() -> None:
    assert MODEL_INIT.splitlines()[AT_LINE - 1].strip() == "return float(self.at(np.zeros(3), 1))"


def test_a_models_own_module_function_passes(load_package) -> None:
    _module, model_cls = load_package("owntablelookupmodel", MODEL_OWN_TABLE_LOOKUP)

    assert ModelAnalyzer(model_cls).attributes["rate"].wrong_calls == []


def test_build_and_index_stop_before_writing_anything(load_package, tmp_path) -> None:
    module, model_cls = load_package("callformmodel", MODEL_INIT)
    index_dir = tmp_path / "index-out"
    build_dir = tmp_path / "build-out"
    pattern = rf"rate:{AT_LINE}: self\.at\(…\); `at` is a function"

    with pytest.raises(ValueError, match=pattern):
        builder.index(model_cls, str(index_dir))
    with pytest.raises(ValueError, match=pattern):
        builder.run(module, model_cls, str(build_dir), outputs=build_vars.configured_vars("cash"))

    assert not [path for path in index_dir.rglob("*") if path.is_file()]
    assert not build_dir.exists() or not [path for path in build_dir.rglob("*") if path.is_file()]


def test_check_reports_each_site_and_exits_non_zero(load_package, capsys) -> None:
    module, model_cls = load_package("callformmodel", MODEL_INIT)

    status = check_model(module, model_cls)

    err = capsys.readouterr().err
    assert status == 1
    assert f"[error] rate:{AT_LINE}: self.at(…); {FUNCTION_AT}" in err
    assert "Call model attributes and framework methods as `self.X(…)`" in err


def test_check_says_ok_when_every_call_resolves(capsys) -> None:
    assert shape.report_analyzer_gates(_SelfMethod) is not None
    assert (
        "[ok] model attributes and framework methods are called through self, and bare-name calls resolve to a name"
        in capsys.readouterr().out
    )
