"""모델이 프레임워크의 이름을 다시 정의하면 클래스를 만들 때 중단하는지 확인합니다
(`uju.frameworknames.validate_framework_names`).

모델이 `policy`, `run_param` 같은 이름을 정의하면 파이썬 경로는 모델의 정의를 쓰고 C 엔진은 프레임워크의 것을 씁니다. 두
결과가 다를 수 있으므로 막습니다.
"""

from __future__ import annotations

import ast
import inspect
import re
import textwrap
from enum import StrEnum

import pytest

from uju import ModelSpec, Uju, case, core, frameworknames, meta
from uju.tablemethods import _TableReader

#: 인스턴스 상태를 적는 프레임워크 클래스입니다.
FRAMEWORK_CLASSES = (Uju, _TableReader)

#: `self.__dict__` 에서 이름을 문자열로 읽고 쓰는 메서드입니다.
_DICT_METHODS = frozenset({"get", "setdefault", "pop"})


# =============================================================================
# 인스턴스 상태의 이름
# =============================================================================


def _is_self_dict(node: ast.AST, aliases: set[str]) -> bool:
    """`self.__dict__` 이거나 그것을 대입한 지역 이름인지 봅니다."""
    if isinstance(node, ast.Attribute) and node.attr == "__dict__":
        return isinstance(node.value, ast.Name) and node.value.id == "self"
    return isinstance(node, ast.Name) and node.id in aliases


def _string_constant(node: ast.AST | None) -> str | None:
    """문자열 리터럴이면 그 값을, 아니면 `None` 을 반환합니다."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _state_names_in_source(cls: type) -> set[str]:
    """클래스의 메서드들이 인스턴스에 저장하는 이름입니다. 클래스 `__dict__` 에 있는 이름은 뺍니다.

    `self.<이름>` 에 대입하는 문장과, `self.__dict__` 를 문자열 키로 쓰는 첨자, `get`, `setdefault`, `pop` 에서
    모읍니다. `self.valuation_year = …` 는 프로퍼티의 setter 이므로 클래스 `__dict__` 에 있습니다.
    """
    classdef = ast.parse(textwrap.dedent(inspect.getsource(cls))).body[0]
    names: set[str] = set()
    for method in classdef.body:
        if not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not method.args.args or method.args.args[0].arg != "self":
            continue
        aliases = {
            target.id
            for node in ast.walk(method)
            if isinstance(node, ast.Assign) and _is_self_dict(node.value, set())
            for target in node.targets
            if isinstance(target, ast.Name)
        }
        for node in ast.walk(method):
            if (
                isinstance(node, ast.Attribute)
                and isinstance(node.ctx, ast.Store)
                and isinstance(node.value, ast.Name)
                and node.value.id == "self"
            ):
                names.add(node.attr)
            elif isinstance(node, ast.Subscript) and _is_self_dict(node.value, aliases):
                key = _string_constant(node.slice)
                if key is not None:
                    names.add(key)
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in _DICT_METHODS
                and _is_self_dict(node.func.value, aliases)
                and node.args
            ):
                key = _string_constant(node.args[0])
                if key is not None:
                    names.add(key)
    return names - set(vars(cls))


@pytest.mark.parametrize("cls", FRAMEWORK_CLASSES, ids=lambda cls: cls.__name__)
def test_instance_state_constant_matches_the_source(cls: type) -> None:
    """클래스마다 상수에 적은 상태의 이름이 소스에서 저장하는 이름과 같습니다."""
    attribute = frameworknames._instance_state_attribute(cls)
    declared = vars(cls).get(attribute)

    assert declared is not None, f"{cls.__name__} 에 {attribute} 가 없습니다"
    assert set(declared) == _state_names_in_source(cls)


def test_framework_classes_are_uju_and_its_table_base() -> None:
    """프레임워크 클래스는 `Uju` 의 MRO 에서 찾습니다. 표 메서드는 `Uju` 가 상속하는 클래스에 있습니다.

    상수의 이름은 앞의 밑줄을 뗀 클래스 이름을 대문자로 바꿔 만듭니다.
    """
    assert core.framework_classes() == FRAMEWORK_CLASSES
    assert frameworknames._instance_state_attribute(Uju) == "_UJU_INSTANCE_NAMES"
    assert frameworknames._instance_state_attribute(_TableReader) == "_TABLEREADER_INSTANCE_NAMES"


def test_the_source_collector_sees_the_forms_it_claims() -> None:
    """이름을 모으는 함수가 대입 셋과 `__dict__` 를 쓰는 코드를 모두 찾습니다."""

    class Sample:
        value = 0

        def fill(self) -> None:
            self._plain = 1
            self._annotated: int = 2
            self._augmented += 3
            self.value = 4  # 클래스 `__dict__` 에 있는 이름이라 빠집니다
            self.__dict__["_subscript"] = 5
            self.__dict__.setdefault("_setdefault", {})
            cache = self.__dict__
            cache.get("_aliased")

    assert _state_names_in_source(Sample) == {
        "_plain",
        "_annotated",
        "_augmented",
        "_subscript",
        "_setdefault",
        "_aliased",
    }


def test_the_only_model_filled_name_is_the_spec() -> None:
    """모델이 정할 수 있는 프레임워크의 속성은 `uju_spec` 하나입니다.

    `_carry_across_policies` 는 도구가 인스턴스에서 바꾸는 설정이라 모델이 정의할 수 없습니다.
    """
    reserved = core.reserved_model_names()

    assert reserved.model_filled == frozenset({"uju_spec"})
    assert "uju_spec" not in reserved.framework
    assert "_carry_across_policies" in reserved.framework


# =============================================================================
# 거절하는 정의
# =============================================================================


def test_property_shadowing_policy_is_refused() -> None:
    """프로퍼티 `policy` 는 거절합니다. 메시지에 이름과 두 정의의 종류를 적습니다."""
    with pytest.raises(TypeError) as caught:

        class Model(Uju):
            @property
            def policy(self) -> float:
                return 1.0

    message = str(caught.value)
    assert "Model.policy [property]" in message
    assert "Uju.policy [property]" in message
    assert "Use other names" in message


def test_time_method_shadowing_run_param_is_refused() -> None:
    """시간 메서드 `run_param` 은 거절합니다."""
    with pytest.raises(TypeError) as caught:

        class Model(Uju):
            def run_param(self, t: int) -> float:
                return 0.0

    message = str(caught.value)
    assert "Model.run_param [time method]" in message
    assert "Uju.run_param [method]" in message


def test_plain_method_shadowing_compute_is_refused() -> None:
    """메서드 `compute` 는 거절합니다."""
    with pytest.raises(TypeError, match=r"Model\.compute \[method\] ← framework Uju\.compute \[method\]"):

        class Model(Uju):
            def compute(self, names):
                return names


def test_class_attribute_shadowing_a_private_framework_member_is_refused() -> None:
    """밑줄로 시작하는 프레임워크 이름 `_carry_columns` 도 거절합니다."""
    with pytest.raises(TypeError, match=r"Model\._carry_columns \[class attribute\] ← framework Uju\._carry_columns"):

        class Model(Uju):
            _carry_columns = None


def test_class_attribute_shadowing_table_pool_state_is_refused() -> None:
    """클래스 속성 `_table_pool` 은 `Uju` 가 `__init__` 에서 넣는 인스턴스 상태를 가립니다."""
    with pytest.raises(
        TypeError, match=r"Model\._table_pool \[class attribute\] ← framework Uju\._table_pool \[instance state\]"
    ):

        class Model(Uju):
            _table_pool = None


def test_helper_method_named_like_instance_state_is_refused() -> None:
    """인스턴스 상태의 이름인 `_policy_id` 는 메서드로도 정의할 수 없습니다."""
    with pytest.raises(TypeError, match=r"Model\._policy_id \[method\] ← framework Uju\._policy_id \[instance state\]"):

        class Model(Uju):
            def _policy_id(self):
                return 0


def test_helper_mixin_in_front_shadowing_policy_is_refused() -> None:
    """`Uju` 를 상속하지 않는 도우미 클래스가 `policy` 를 정의해도 거절합니다."""

    class Helper:
        @property
        def policy(self):
            return None

    with pytest.raises(TypeError, match=r"Helper\.policy \[property\] ← framework Uju\.policy"):

        class Model(Helper, Uju):
            pass


def test_shadowing_a_table_method_is_refused_and_named_as_uju() -> None:
    """표 메서드 `table_lookup` 도 거절합니다. 메시지에는 `Uju` 의 메서드라고 적습니다."""
    with pytest.raises(TypeError, match=r"Model\.table_lookup \[method\] ← framework Uju\.table_lookup \[method\]"):

        class Model(Uju):
            def table_lookup(self, name, *keys):
                return 0.0


def test_shadowing_table_instance_state_is_refused() -> None:
    """표 메서드가 있는 클래스가 인스턴스에 저장하는 이름(`_month_grids`)도 거절합니다."""
    with pytest.raises(
        TypeError, match=r"Model\._month_grids \[class attribute\] ← framework Uju\._month_grids \[instance state\]"
    ):

        class Model(Uju):
            _month_grids = None


def test_every_table_base_name_is_reserved_for_a_uju_model() -> None:
    """표 메서드가 있는 클래스의 모든 이름은 모델이 쓸 수 없습니다."""
    table_names = {name for name in vars(_TableReader) if not frameworknames._is_dunder(name)}
    table_names |= frameworknames.instance_state_names(_TableReader)
    expected = {
        "table_lookup",
        "table_lookup_text",
        "table_cell",
        "table_cell_text",
        "table_row_count",
        "table_column_count",
        "global_value",
        "scenario_column",
        "scenario_column_date",
        "grid_ref",
        "grid_cell",
        "_read_table",
        "_TABLEREADER_INSTANCE_NAMES",
        "_month_grids",
    }

    assert expected <= table_names
    assert table_names <= core.reserved_model_names().framework
    assert table_names <= set(frameworknames._framework_names(Uju.__mro__))


def test_every_shadow_is_listed_in_one_error() -> None:
    """다시 정의한 이름이 여럿이면 오류 하나에 모두 적습니다."""
    with pytest.raises(TypeError) as caught:

        class Model(Uju):
            _policies = None

            def compute(self):
                return None

    message = str(caught.value)
    assert "Model._policies" in message
    assert "Model.compute" in message


def test_uju_spec_as_a_property_is_refused() -> None:
    """`uju_spec` 을 프로퍼티로 정의하면 거절합니다."""
    with pytest.raises(TypeError) as caught:

        class Model(Uju):
            @property
            def uju_spec(self) -> ModelSpec:
                return ModelSpec()

    message = str(caught.value)
    assert "Model.uju_spec [property]" in message
    assert "ModelSpec` instance" in message


def test_uju_spec_as_another_value_is_refused() -> None:
    """`uju_spec` 이 `ModelSpec` 이 아니면 거절합니다."""
    with pytest.raises(TypeError, match=r"Model\.uju_spec \[class attribute\]"):

        class Model(Uju):
            uju_spec = {"calc_origin": "months_since_issue"}


def test_uju_spec_on_a_helper_mixin_is_refused() -> None:
    """도우미 클래스가 `uju_spec` 을 프로퍼티로 정의해도 거절합니다."""

    class Helper:
        @property
        def uju_spec(self):
            return ModelSpec()

    with pytest.raises(TypeError, match=r"Helper\.uju_spec \[property\]"):

        class Model(Helper, Uju):
            pass


# =============================================================================
# 허용하는 정의
# =============================================================================


class _Product(StrEnum):
    A = "A"
    B = "B"


def test_a_model_spec_fills_the_contract() -> None:
    """`uju_spec` 에는 `ModelSpec` 을 둡니다. 상품의 열거형 클래스는 튜플로 바뀝니다."""

    class Model(Uju):
        uju_spec = ModelSpec(
            calc_origin="months_since_issue",
            calc_end="LAST_MONTH + 1",
            calc_end_max=1212,
            products=_Product,
            optional_policy_fields=("X",),
            carry_across_policies=("RATE_TABLE",),
        )

        @property
        def months_since_issue(self) -> int:
            return 0

    assert Model.uju_spec.calc_end_max == 1212
    assert Model.uju_spec.products == (_Product.A, _Product.B)
    assert Model.uju_spec.carry_across_policies == ("RATE_TABLE",)


def test_model_dunders_and_unrelated_model_names_are_allowed() -> None:
    """프레임워크 이름과 겹치지 않는 이름과, 프레임워크가 쓰지 않는 던더(`__repr__`)는 정의할 수 있습니다."""

    class Model(Uju):
        def __repr__(self) -> str:
            return "Model"

        @property
        def policy_term(self) -> int:
            return 12

        def cash_flow(self, t: int) -> float:
            return float(t)

        def _model_helper(self) -> int:
            return 1

    assert Model().cash_flow(3) == 3.0


def test_case_definitions_are_allowed() -> None:
    """메타클래스가 `@case` 모델에 넣는 `_cases` 는 모델이 정의한 이름이 아닙니다."""

    class Model(Uju):
        uju_spec = ModelSpec(products=_Product)

        @case(_Product.A)
        def rate(self, t: int) -> float:
            return 1.0

        @case(_Product.B)
        def rate(self, t: int) -> float:
            return 2.0

    assert "rate" in Model._cases


def test_assignment_after_creation_does_not_block_subclasses() -> None:
    """클래스를 만든 뒤의 대입(`Model._uju_build_product = …`)은 검사하지 않습니다. 그 모델을 상속할 수 있습니다."""

    class Model(Uju):
        uju_spec = ModelSpec(products=_Product)

    Model._uju_build_product = _Product.A

    class Stamped(Model):
        pass

    assert Stamped._uju_build_product is _Product.A
    # 클래스의 `product` 는 상품을 정하지 않은 상태입니다. 인스턴스에 대입한 상품은 그 인스턴스에만 있습니다.
    stamped = Stamped()
    assert stamped.product is _Product.A
    stamped.product = _Product.B
    assert stamped.product is _Product.B
    assert Stamped._uju_build_product is _Product.A


def test_reserved_model_names_match_the_class_creation_check() -> None:
    """`reserved_model_names()` 의 이름은 클래스를 만들 때 막는 이름과 같습니다.

    모델 코드를 생성하는 도구가 이 함수로 이름을 미리 확인합니다. 이름마다 실제로 클래스를 만들어 비교합니다.
    """
    reserved = core.reserved_model_names()
    bases = (Uju,)

    class Full(*bases):
        pass

    assert reserved.framework == frozenset(frameworknames._framework_names(Full.__mro__))
    assert reserved.model_filled == frameworknames._MODEL_FILLED_NAMES
    assert {"product", "_uju_build_product", "_uju_runtime_facts"} <= reserved.framework
    assert {"table_lookup", "grid_cell", "_month_grids"} <= reserved.framework

    for name in sorted(reserved.framework):
        with pytest.raises(TypeError, match=rf"M\.{re.escape(name)} \[class attribute\] ← framework"):
            meta.UjuMeta("M", bases, {"__module__": __name__, name: None})
    for name in sorted(reserved.model_filled):
        with pytest.raises(TypeError, match=rf"M\.{re.escape(name)} \[property\]"):
            meta.UjuMeta("M", bases, {"__module__": __name__, name: property(lambda self: ())})
        # 모델이 채우는 속성은 `ModelSpec` 이면 됩니다.
        meta.UjuMeta("M", bases, {"__module__": __name__, name: ModelSpec()})
    # 두 목록에 없는 이름은 쓸 수 있습니다. 정의 함수의 이름은 속성 이름과 같아야 합니다(`meta._reject_user_wrappers`).
    for name in ("rate", "data", "rows", "model", "np", "main"):

        def getter(self) -> float:
            return 0.0

        getter.__name__ = name
        meta.UjuMeta("M", bases, {"__module__": __name__, name: property(getter)})


def test_intermediate_model_class_is_checked_once() -> None:
    """부모 모델이 정의한 이름은 자식에서 다시 검사하지 않습니다. 자식이 새로 정의한 이름만 검사합니다."""

    class Base(Uju):
        @property
        def rate(self) -> float:
            return 1.0

    with pytest.raises(TypeError, match=r"Child\.run_param \[method\]"):

        class Child(Base):
            def run_param(self, name):
                return name
