"""모델 클래스 하나를 IR 로 바꾸고, 상품마다 쓰는 정의를 고릅니다.

정의는 메타클래스(`uju.meta.UjuMeta`)가 클래스에 넣어 둔 프로퍼티(`functools.cached_property`)와 시간 메서드
(`TimeMethodCache`)에서 찾습니다. 같은 이름이 여럿이면 MRO 의 앞 클래스가 이깁니다. 정의의 본문은 실행하지 않습니다.
"""

from __future__ import annotations

import dataclasses
import functools
from collections.abc import Callable
from typing import Any

from ..cases import case_functions, select_case
from ..definitions import DefinitionKind, TimeMethodCache
from ..frameworknames import model_classes
from . import nodes as ir
from .parse import Functions, parse_function
from .valuetypes import UNKNOWN, ValueType, parsed_type


@dataclasses.dataclass(frozen=True)
class DefinitionGroup:
    """이름 하나의 정의들입니다. `@case` 로 나누지 않은 정의는 하나입니다."""

    name: str
    kind: DefinitionKind
    definitions: tuple[ir.Definition, ...]

    @property
    def returns(self) -> ValueType:
        found = {parsed_type(definition.returns) for definition in self.definitions}
        return found.pop() if len(found) == 1 else UNKNOWN

    def select(self, product: Any) -> ir.Definition | None:
        """상품이 쓰는 정의입니다. 없으면 `None` 입니다. 고르는 규칙은 `uju.cases.select_case` 입니다."""
        if self.definitions[0].products is None:
            return self.definitions[0]
        return select_case(((d.products, d) for d in self.definitions), product)


@dataclasses.dataclass
class ModelIR:
    """모델 클래스의 IR 입니다."""

    model_cls: type
    groups: dict[str, DefinitionGroup]

    @functools.cached_property
    def has_cases(self) -> bool:
        """상품마다 나눈 정의가 있는지입니다."""
        return any(definition.products is not None for definition in self.definitions())

    @functools.cached_property
    def returns(self) -> dict[str, ValueType]:
        """정의마다의 반환 타입입니다. 상품마다 반환 타입이 다른 정의는 모르는 타입입니다."""
        return {name: group.returns for name, group in self.groups.items()}

    def definitions(self) -> list[ir.Definition]:
        """모든 정의입니다. 상품마다 나눈 정의는 따로따로 들어 있습니다."""
        return [definition for group in self.groups.values() for definition in group.definitions]

    def rejections(self) -> list[ir.Rejection]:
        """모델 문법에 없는 코드를 파일과 줄 순서로 반환합니다."""
        found = [rejection for definition in self.definitions() for rejection in definition.rejections]
        return sorted(found, key=lambda r: (r.path, r.line, r.name, r.form))

    def view(self, product: Any = None) -> ProductView:
        """상품이 쓰는 정의만 고릅니다. 상품을 나누지 않는 모델은 `None` 을 줍니다."""
        chosen = {name: group.select(product) for name, group in self.groups.items()}
        return ProductView(
            product,
            {name: definition for name, definition in chosen.items() if definition is not None},
            frozenset(name for name, definition in chosen.items() if definition is None),
        )


@dataclasses.dataclass
class ProductView:
    """상품 하나가 쓰는 정의입니다."""

    product: Any
    definitions: dict[str, ir.Definition]
    #: 모델에는 있지만 이 상품에는 정의가 없는 이름입니다.
    absent: frozenset[str]

    @functools.cached_property
    def returns(self) -> dict[str, ValueType]:
        """정의마다의 반환 타입입니다."""
        return {name: parsed_type(definition.returns) for name, definition in self.definitions.items()}


def build_model_ir(model_cls: type) -> ModelIR:
    """모델 클래스의 IR 을 만듭니다."""
    found: dict[str, tuple[DefinitionKind, Callable]] = {}
    for klass in model_classes(model_cls):
        for name, member in vars(klass).items():
            if name.startswith("_") or name in found:
                continue
            if isinstance(member, functools.cached_property):
                found[name] = (DefinitionKind.PROPERTY, member.func)
            elif isinstance(member, TimeMethodCache):
                found[name] = (DefinitionKind.TIME_METHOD, member.func)
    names, functions = frozenset(found), Functions()
    groups = {}
    for name, (kind, function) in found.items():
        definitions = tuple(
            parse_function(case, name=name, kind=kind, products=products, definition_names=names, functions=functions)
            for products, case in case_functions(function)
        )
        groups[name] = DefinitionGroup(name, kind, definitions)
    return ModelIR(model_cls, groups)
