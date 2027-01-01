"""모델 클래스에서 분석에 필요한 사실을 모읍니다.

모델이 정의한 속성, 프레임워크 메서드가 읽는 상태와 계약 필드, 모델 패키지의 모듈과 Record 를 여기서 찾습니다.
"""

from __future__ import annotations

import ast
import functools
import inspect
import sys
from collections.abc import Collection, Iterable, Mapping
from types import ModuleType
from typing import Any, NamedTuple

from .. import modelpackage, params
from ..axes import AxisWidth
from ..cases import case_functions, select_case
from ..definitions import TimeMethodCache
from ..frameworknames import framework_base, is_framework_class, model_classes
from ..graphs import collect_closure
from ..nameorigin import in_package
from ..schema import Record
from ..sourcetree import source_tree
from .info import FieldReads
from .policyreads import scan_policy_reads
from .textconstants import definition_tree

#: 실행 중에 프레임워크가 바꾸는 상태입니다. 상태가 바뀌면 그것을 읽는 속성을 다시 계산합니다.
STATE_ATTRIBUTES = frozenset({"policy", "policy_id", "policy_file_stem", "scenario_id", "run_id", "global_table_name"})


def package_name(model_cls: type) -> str:
    """모델 클래스가 있는 패키지의 이름입니다."""
    return model_cls.__module__.partition(".")[0]


# =============================================================================
# 모델이 정의한 속성
# =============================================================================


class UserDefinition(NamedTuple):
    """모델 속성의 정의 하나입니다."""

    #: 데코레이터를 벗긴 함수입니다.
    function: Any
    #: 정의가 있는 클래스입니다.
    owner: type
    #: 이 정의를 쓰는 상품입니다. 모든 상품이 쓰면 `None` 입니다.
    products: tuple | None = None


class Override(NamedTuple):
    """상속하는 두 클래스가 같은 속성을 정의한 것입니다."""

    name: str
    overriding: type
    overridden: type


class UserAttributes(NamedTuple):
    """모델 클래스와 그 부모 클래스가 정의한 속성입니다."""

    #: 속성마다의 정의입니다. 상품을 고르지 않으면 `@case` 로 나눈 정의가 여럿 있을 수 있습니다.
    definitions: dict[str, tuple[UserDefinition, ...]]
    overrides: list[Override]
    #: 고른 상품에는 정의가 없는 속성입니다.
    absent_names: frozenset[str]

    @property
    def differ_by_product(self) -> bool:
        """상품마다 다른 정의가 있는지입니다."""
        return any(case.products is not None for cases in self.definitions.values() for case in cases)


def collect_user_attributes(model_cls: type, product: Any) -> UserAttributes:
    """메타클래스가 변환한 프로퍼티와 시간 메서드를 모읍니다.

    `product` 가 `None` 이 아니면 `@case` 로 나눈 정의 가운데 그 상품의 것만 고릅니다. `Uju` 를 상속하지 않는 믹스인의
    속성은 메타클래스가 변환하지 않으므로 모델 속성이 아닙니다.
    """
    found: dict[str, tuple[Any, type]] = {}
    overrides: list[Override] = []
    for cls in model_classes(model_cls):
        for name, member in vars(cls).items():
            if name.startswith("_") or not isinstance(member, (functools.cached_property, TimeMethodCache)):
                continue
            if name in found:
                overrides.append(Override(name, found[name][1], cls))
            else:
                found[name] = (member.func, cls)

    definitions: dict[str, tuple[UserDefinition, ...]] = {}
    for name, (function, owner) in found.items():
        cases = tuple(UserDefinition(case, owner, products or None) for products, case in case_functions(function))
        if product is not None:
            chosen = select_case(((case.products, case) for case in cases), product)
            cases = () if chosen is None else (chosen,)
        if cases:
            definitions[name] = cases
    return UserAttributes(definitions, overrides, frozenset(found.keys() - definitions.keys()))


def case_products(definitions: Collection[UserDefinition]) -> tuple | None:
    """정의들을 쓰는 상품을 모두 모읍니다. 모든 상품이 쓰는 정의가 있으면 `None` 입니다."""
    if any(definition.products is None for definition in definitions):
        return None
    return tuple(sorted({product for definition in definitions for product in definition.products}, key=str))


# =============================================================================
# 헬퍼 (프레임워크와 믹스인이 모델에 주는 메서드와 프로퍼티)
# =============================================================================


def own_classes(model_cls: type) -> list[type]:
    """모델 클래스와 그 부모 클래스 가운데 프레임워크가 정의하지 않은 것입니다."""
    return [cls for cls in model_cls.__mro__ if cls is not object and not is_framework_class(cls)]


def _helper_classes(model_cls: type) -> list[type]:
    """`Uju` 와, 모델이 상속하지만 `Uju` 의 서브클래스가 아닌 클래스입니다. 이 클래스들의 멤버를 헬퍼라고 부릅니다."""
    base = framework_base(model_cls)
    if base is None:
        return []
    return [base, *(cls for cls in model_cls.__mro__ if cls is not object and not issubclass(cls, base))]


def helper_property_names(model_cls: type) -> set[str]:
    """`self.X` 로 읽는 헬퍼의 이름입니다. 밑줄로 시작하는 이름은 뺍니다."""
    return {
        name
        for cls in _helper_classes(model_cls)
        for name, member in vars(cls).items()
        if not name.startswith("_") and isinstance(member, (property, functools.cached_property))
    }


def helper_method_names(model_cls: type) -> set[str]:
    """`self.X(…)` 로 부르는 헬퍼의 이름입니다. 밑줄로 시작하는 이름은 뺍니다."""
    return {
        name
        for cls in _helper_classes(model_cls)
        for name, member in vars(cls).items()
        if not name.startswith("_") and callable(member)
    }


def helper_sources(model_cls: type) -> dict[str, ast.Module]:
    """헬퍼의 소스입니다. 밑줄로 시작하는 것도 포함합니다."""
    sources: dict[str, ast.Module] = {}
    for cls in _helper_classes(model_cls):
        for name, member in vars(cls).items():
            if isinstance(member, (property, functools.cached_property)):
                member = member.fget if isinstance(member, property) else member.func
            if name not in sources and callable(member) and (tree := source_tree(member)) is not None:
                sources[name] = tree
    return sources


def helper_state_reads(sources: Mapping[str, ast.AST]) -> dict[str, set[str]]:
    """헬퍼마다 읽는 상태(:data:`STATE_ATTRIBUTES`)입니다. 헬퍼가 부르는 다른 헬퍼의 읽기도 포함합니다.

    모델 정의의 소스에는 `self.policy_field(…)` 만 있고 `self.policy` 를 읽는 코드는 프레임워크 안에 있습니다. 어느
    헬퍼가 무엇을 읽는지 손으로 적으면 새 헬퍼를 만들 때 빠뜨릴 수 있어 소스에서 찾습니다.
    """
    reads: dict[str, set[str]] = {
        name: {
            node.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self"
        }
        for name, tree in sources.items()
    }
    helpers = {name: found for name, found in reads.items() if name not in STATE_ATTRIBUTES}
    return {name: collect_closure(helpers, found) & STATE_ATTRIBUTES for name, found in reads.items()}


def name_taking_helpers(sources: Mapping[str, ast.AST]) -> frozenset[str]:
    """계약 필드의 이름을 인자로 받는 헬퍼입니다. 다른 헬퍼에 인자를 넘겨 읽는 헬퍼도 포함합니다."""
    found: frozenset[str] = frozenset()
    while True:
        larger = frozenset(name for name, tree in sources.items() if scan_policy_reads(tree, found).parameterized)
        if larger <= found:
            return found
        found |= larger


def helper_field_reads(sources: Mapping[str, ast.AST], name_taking: Collection[str]) -> dict[str, FieldReads]:
    """헬퍼마다 자기 소스에서 이름을 정해 읽는 계약 필드입니다. 인자로 받은 이름은 호출하는 정의에서 셉니다."""
    scanned = {name: scan_policy_reads(tree, name_taking) for name, tree in sources.items()}
    return {name: FieldReads(reads.names, reads.prefixes, reads.opaque) for name, reads in scanned.items()}


# =============================================================================
# 모델 패키지의 모듈
# =============================================================================


def package_modules(model_cls: type) -> list[ModuleType]:
    """모델 클래스들이 있는 모듈과, 그 모듈이 이름으로 가리키는 같은 패키지의 모듈을 이름 순서로 모읍니다.

    모델 패키지이면 임포트한 모듈을 모두 모읍니다. 하위 모듈은 패키지의 속성이라 `from .sizes import FUND_SLOTS` 로만
    읽은 모듈도 찾습니다. 모델 패키지 밖에서 정의한 모델은 패키지에서 찾지 않습니다. 테스트 폴더처럼 다른 모델이 함께
    있는 패키지일 수 있습니다.
    """
    package = package_name(model_cls)
    names = [cls.__module__ for cls in own_classes(model_cls)]
    if modelpackage.package_dir_of_model(model_cls) is not None:
        names.append(package)
    pending = [sys.modules[name] for name in names if name in sys.modules]
    modules: dict[str, ModuleType] = {}
    while pending:
        module = pending.pop()
        if module.__name__ in modules:
            continue
        modules[module.__name__] = module
        pending += [
            value
            for value in vars(module).values()
            if isinstance(value, ModuleType) and in_package(value.__name__, package)
        ]
    return [modules[name] for name in sorted(modules)]


def record_classes(modules: Iterable[ModuleType]) -> dict[str, type[Record]]:
    """모듈들에 있는 Record 클래스입니다. 이름이 같으면 앞 모듈의 것을 씁니다."""
    found: dict[str, type[Record]] = {}
    for module in modules:
        for name, value in vars(module).items():
            if isinstance(value, type) and issubclass(value, Record) and value is not Record:
                found.setdefault(name, value)
    return found


def axis_declarations(modules: Iterable[ModuleType]) -> dict[str, int]:
    """모델이 `NUM_FUNDS = run_axis("NUM_FUNDS", 10)` 처럼 선언한 축과 기본값입니다."""
    widths = [value for module in modules for value in vars(module).values() if isinstance(value, AxisWidth)]
    return dict(sorted({width.name: width.default for width in widths}.items()))


def param_declarations(
    definitions: Mapping[str, Collection[UserDefinition]], helpers: Mapping[str, ast.AST]
) -> dict[str, params.ParamValue]:
    """모델이 `self.run_param("이름", 기본값)` 으로 선언한 실행 매개변수와 기본값입니다.

    같은 이름을 다른 기본값으로 선언하면 `ValueError` 입니다.
    """
    trees = [
        (name, definition_tree(inspect.getsource(case.function), case.function))
        for name, cases in sorted(definitions.items())
        for case in cases
    ]
    found: dict[str, params.ParamValue] = {}
    for name, tree in [*trees, *sorted(helpers.items())]:
        params.merge_declarations(found, params.declarations_in(tree, where=name), where=name)
    return dict(sorted(found.items()))
