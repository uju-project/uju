"""속성 하나를 분석할 때 필요한 모델 클래스의 사실입니다. 분석기가 한 번 만들어 모든 속성에 씁니다."""

from __future__ import annotations

import ast
import functools
import re
from collections.abc import Collection, Iterable

from ..frameworknames import instance_state_names
from ..nameorigin import framework_method_names
from ..schema import Record
from .info import FieldReads
from .modelclasses import (
    helper_field_reads,
    helper_method_names,
    helper_property_names,
    helper_sources,
    helper_state_reads,
    name_taking_helpers,
    package_modules,
    record_classes,
)
from .selfescape import EscapeMember, escape_members


class ClassFacts:
    """모델 클래스가 아는 이름과, 헬퍼가 읽는 것입니다. 헬퍼의 소스는 처음 필요할 때 읽습니다."""

    def __init__(self, model_cls: type, *, attribute_names: Collection[str], absent_names: Collection[str]) -> None:
        self.model_cls = model_cls
        self.attribute_names = frozenset(attribute_names)
        #: 고른 상품에는 정의가 없는 속성입니다. 읽으면 오류입니다.
        self.absent_names = frozenset(absent_names)
        self.helper_methods = helper_method_names(model_cls)
        self.helper_properties = helper_property_names(model_cls)
        self.framework_methods = framework_method_names()

    @functools.cached_property
    def self_names(self) -> frozenset[str]:
        """`self.X` 로 읽을 수 있는 이름입니다. 프레임워크가 인스턴스에 넣는 이름도 포함합니다."""
        from ..core import framework_classes  # pandas 를 임포트합니다.

        class_names = {name for cls in self.model_cls.__mro__ for name in vars(cls)}
        return frozenset(class_names.union(*(instance_state_names(cls) for cls in framework_classes())))

    @functools.cached_property
    def bare_method_call(self) -> re.Pattern[str]:
        """프레임워크 메서드를 `self.` 없이 부른 것처럼 보이는 소스를 찾는 정규식입니다."""
        names = "|".join(map(re.escape, sorted(self.framework_methods)))
        return re.compile(rf"(?<![\w.])(?:{names})\s*\(")

    @functools.cached_property
    def record_classes(self) -> dict[str, type[Record]]:
        return record_classes(package_modules(self.model_cls))

    @functools.cached_property
    def escape_members(self) -> dict[str, EscapeMember]:
        return escape_members(self.model_cls, self.attribute_names | self.absent_names)

    @functools.cached_property
    def helper_sources(self) -> dict[str, ast.Module]:
        return helper_sources(self.model_cls)

    @functools.cached_property
    def helper_state_reads(self) -> dict[str, set[str]]:
        return helper_state_reads(self.helper_sources)

    @functools.cached_property
    def name_taking_helpers(self) -> frozenset[str]:
        return name_taking_helpers(self.helper_sources)

    @functools.cached_property
    def helper_field_reads(self) -> dict[str, FieldReads]:
        return helper_field_reads(self.helper_sources, self.name_taking_helpers)

    def state_read_through(self, helpers: Iterable[str]) -> set[str]:
        """헬퍼들이 읽는 상태입니다."""
        return set().union(*(self.helper_state_reads.get(name, ()) for name in helpers))
