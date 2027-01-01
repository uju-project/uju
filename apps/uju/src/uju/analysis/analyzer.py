"""모델 클래스의 속성과 그 사이의 의존을 분석합니다."""

from __future__ import annotations

import dataclasses
import functools
from collections.abc import Collection, Iterable
from typing import TYPE_CHECKING, Any

from uju.plural import counted

from .. import params
from ..definitions import DefinitionKind
from ..graphs import Graph, collect_closure, reverse_graph, topological_order
from ..spec import model_spec
from ..timeaxis import Direction
from .attribute import AttributeAnalysis, analyze_attribute, propagate_dependent_traits
from .bindings import FrameworkNameBinding, model_framework_name_bindings
from .classfacts import ClassFacts
from .computation import computation_phases, same_step_reads
from .info import AttributeInfo, PolicyFieldReads, SameStepRead, TableReads
from .modelclasses import (
    axis_declarations,
    collect_user_attributes,
    package_modules,
    package_name,
    param_declarations,
)
from .modelgates import run_model_gates
from .policyreads import policy_field_readers
from .reuse import Reuse, source_facts
from .tablereads import table_readers

if TYPE_CHECKING:
    from ..core import Uju


class ModelAnalyzer:
    """모델 하나를 분석한 결과입니다. 상품마다 정의가 다른 모델은 상품마다 따로 분석합니다(:meth:`for_product`)."""

    def __init__(
        self,
        model_cls: type[Uju],
        product: Any = None,
        *,
        gates: bool = True,
        reuse: ModelAnalyzer | None = None,
        reusable: bool = False,
    ) -> None:
        """Args:
        product: `@case` 로 나눈 정의 가운데 어느 상품의 것을 볼지 정합니다. 상품이 있는 모델에 주지 않으면 모든 상품의
            정의를 합칩니다. 합친 결과는 찾아보는 데만 쓰고 빌드하지 않습니다(:attr:`is_union`).
        gates: 거짓이면 빌드할 수 있는 모델인지 검증하지 않습니다. 파이썬으로 계산하거나 색인을 만들 때는 검증이 필요
            없습니다.
        reuse: 같은 모델을 앞에서 분석한 것입니다. 소스가 그대로인 정의는 그 결과를 씁니다.
        reusable: 다음 분석에 이 분석을 `reuse` 로 넘길 것인지입니다. 검증하지 않는 분석과 `reuse` 를 받은 분석은 언제나
            넘길 수 있습니다.
        """
        self.model_cls = model_cls
        self.product = product
        self.gates = gates
        #: 상품마다의 분석입니다. 한 모델에서 만든 분석기들이 함께 씁니다.
        self._views: dict[Any, ModelAnalyzer] = {product: self}

        collected = collect_user_attributes(model_cls, product)
        self._definitions = collected.definitions
        self.overrides = collected.overrides
        #: 고른 상품에는 정의가 없는 속성입니다.
        self.absent_names = collected.absent_names
        #: 여러 상품의 정의를 합친 결과인지입니다. 어느 상품에도 없는 순환이 생길 수 있어 빌드할 수 없습니다.
        self.is_union = product is None and collected.differ_by_product
        self._facts = ClassFacts(model_cls, attribute_names=collected.definitions, absent_names=collected.absent_names)
        self._source_facts = None
        if reusable or reuse is not None or not gates:
            every = collected if product is None else collect_user_attributes(model_cls, None)
            self._source_facts = source_facts(
                collected.definitions,
                every.definitions,
                package=package_name(model_cls),
                names=self._facts.attribute_names | self._facts.absent_names | self._facts.self_names,
                previous=reuse._source_facts if reuse is not None else None,
            )
        if reuse is None:
            self.reuse = Reuse()
        else:
            self.reuse = Reuse(reuse._source_facts, reuse._analyses, self._source_facts)

        self._analyses: dict[str, AttributeAnalysis] = {
            name: self.reuse.lookup(name, cases) or analyze_attribute(self._facts, name, cases)
            for name, cases in collected.definitions.items()
        }
        self._require_defined_reads()
        # 의존하는 속성의 성질을 더하기 전의 결과는 다음 분석이 다시 쓰도록 그대로 둡니다.
        self.attributes: dict[str, AttributeInfo] = {
            name: dataclasses.replace(analysis.info) for name, analysis in self._analyses.items()
        }
        propagate_dependent_traits(self.attributes)
        if not self.is_union:
            # 순환이 있으면 여기서 중단합니다.
            self.topological_sort()
        if gates:
            run_model_gates(self)

    def _require_defined_reads(self) -> None:
        """고른 상품에 정의가 없는 이름을 읽는 속성이 있으면 `ValueError` 입니다."""
        lines = [
            f"  {name} → " + ", ".join(sorted(analysis.absent_reads))
            for name, analysis in sorted(self._analyses.items())
            if analysis.absent_reads
        ]
        if lines:
            raise ValueError(
                f"For product {self.product!r}, {counted(len(lines), 'definition reads', 'definitions read')} a name "
                f"that has no definition:\n" + "\n".join(lines[:20]) + ("\n  …" if len(lines) > 20 else "")
            )

    # =========================================================================
    # 상품
    # =========================================================================

    @property
    def products(self) -> tuple:
        """모델이 선언한 상품입니다(`uju_spec.products`)."""
        return tuple(model_spec(self.model_cls).products)

    def for_product(self, product: Any) -> ModelAnalyzer:
        """상품 하나의 정의만 분석한 결과입니다. 한 번 분석한 상품은 다시 분석하지 않습니다."""
        if product not in self._views:
            # 검증하는 분석은 앞의 결과를 쓰지 않습니다. 빌드가 쓰는 분석은 언제나 처음부터 합니다.
            view = ModelAnalyzer(self.model_cls, product, gates=self.gates, reuse=None if self.gates else self)
            self._views[product] = view
            view._views = self._views
        return self._views[product]

    # =========================================================================
    # 모델이 선언하고 읽는 것
    # =========================================================================

    @functools.cached_property
    def framework_name_bindings(self) -> list[FrameworkNameBinding]:
        """모델 패키지가 uju 의 공개 이름을 다른 것에 쓴 위치입니다."""
        return model_framework_name_bindings(self.model_cls)

    @functools.cached_property
    def axis_defaults(self) -> dict[str, int]:
        """모델이 `run_axis("이름", 기본값)` 으로 선언한 폭과 기본값입니다."""
        return axis_declarations(package_modules(self.model_cls))

    @functools.cached_property
    def param_defaults(self) -> dict[str, params.ParamValue]:
        """모델이 `self.run_param("이름", 기본값)` 으로 선언한 실행 매개변수와 기본값입니다."""
        declaring = {
            name: cases
            for name, cases in self._definitions.items()
            if f"{params.METHOD_NAME}(" in self.attributes[name].full_code
        }
        return param_declarations(declaring, self._facts.helper_sources)

    def policy_field_reads(self, names: Collection[str] | None = None) -> PolicyFieldReads:
        """`names` 를 계산하는 동안 읽는 계약 필드입니다. `names` 가 없으면 모든 속성이 읽는 것입니다."""
        return policy_field_readers(self.attributes, self._needed_for(names))

    def table_reads(self, names: Collection[str] | None = None) -> TableReads:
        """`names` 를 계산하는 동안 리터럴 이름으로 읽는 표입니다. `names` 가 없으면 모든 속성이 읽는 것입니다."""
        return table_readers(self.attributes, self._needed_for(names))

    # =========================================================================
    # 의존 그래프
    # =========================================================================

    @functools.cached_property
    def _same_time_graph(self) -> dict[str, frozenset[str]]:
        return {name: frozenset(info.dependencies) for name, info in self.attributes.items()}

    @functools.cached_property
    def _full_graph(self) -> dict[str, frozenset[str]]:
        return {
            name: self._same_time_graph[name].union(info.weak_dependencies) for name, info in self.attributes.items()
        }

    def dependency_graph(self, *, include_weak: bool = False) -> dict[str, frozenset[str]]:
        """속성마다 그것이 읽는 속성입니다. `include_weak` 이 참이면 다른 시점에서 읽는 것도 포함합니다."""
        return self._full_graph if include_weak else self._same_time_graph

    def _needed_for(self, names: Iterable[str] | None) -> Collection[str]:
        """`names` 를 계산하는 데 필요한 속성입니다. `names` 가 없으면 모든 속성입니다."""
        return self.attributes.keys() if names is None else self.upstream(names, include_weak=True)

    def upstream(self, names: str | Iterable[str], *, include_weak: bool = False) -> list[str]:
        """`names` 와, `names` 가 직접 또는 거쳐서 읽는 속성을 계산하는 순서로 반환합니다."""
        return self._reached(self.dependency_graph(include_weak=include_weak), names, include_weak)

    def downstream(self, names: str | Iterable[str], *, include_weak: bool = False) -> list[str]:
        """`names` 와, `names` 를 직접 또는 거쳐서 읽는 속성을 계산하는 순서로 반환합니다."""
        return self._reached(reverse_graph(self.dependency_graph(include_weak=include_weak)), names, include_weak)

    def _reached(self, graph: Graph, names: str | Iterable[str], include_weak: bool) -> list[str]:
        start = [names] if isinstance(names, str) else list(names)
        if unknown := [name for name in start if name not in graph]:
            raise KeyError(f"Attributes to analyze were not found: {unknown}")
        reached = collect_closure(graph, start)
        return [name for name in self.topological_sort(include_weak=include_weak) if name in reached]

    # =========================================================================
    # 계산 순서
    # =========================================================================

    @functools.cached_property
    def _same_step_reads(self) -> list[SameStepRead]:
        return same_step_reads(self.attributes, reverse_graph(self._same_time_graph))

    def same_step_reads(self) -> list[SameStepRead]:
        """시간 메서드가 `t` 와 같을 수 있는 시점에서 다른 시간 메서드를 읽는 호출입니다."""
        return self._same_step_reads

    def same_step_conflicts(self, required: Collection[str]) -> list[tuple[SameStepRead, int]]:
        """`required` 안에서 같은 층의 메서드를 읽는 호출과 그 층입니다. 앞의 층은 모든 시점을 이미 계산했습니다."""
        phases = self.computation_phases(required)
        return [
            (read, phases[read.reader])
            for read in self._same_step_reads
            if read.reader in phases and phases[read.reader] == phases.get(read.target)
        ]

    def _ordered(self, hints: Graph | None) -> list[str]:
        """프로퍼티, 시점을 읽지 않는 메서드, 앞 시점부터 계산하는 메서드, 거꾸로 계산하는 메서드의 순서입니다."""

        def priority(name: str) -> tuple[bool, Direction]:
            info = self.attributes[name]
            return info.kind is DefinitionKind.TIME_METHOD, info.time_direction

        constraints = [(read.target, read.reader) for read in self._same_step_reads if read.ordered]
        return topological_order(self._same_time_graph, priority, constraints=constraints, hints=hints)

    @functools.cached_property
    def _same_time_order(self) -> list[str]:
        return self._ordered(None)

    @functools.cached_property
    def _full_order(self) -> list[str]:
        return self._ordered(self._full_graph)

    def topological_sort(self, *, include_weak: bool = False) -> list[str]:
        """모든 속성을 읽히는 속성이 앞에 오도록 늘어놓습니다.

        다른 시점에서 읽는 의존은 순서를 강제하지 않습니다. `include_weak` 이 참이면 가능한 한 그 의존도 앞에 둡니다.
        """
        return list(self._full_order if include_weak else self._same_time_order)

    def computation_phases(self, required: Collection[str]) -> dict[str, int]:
        """`required` 를 계산하는 층의 번호입니다(:func:`uju.analysis.computation.computation_phases`)."""
        return computation_phases(self.attributes, self._full_graph, required)

    def computation_order(self, names: str | Iterable[str]) -> list[str]:
        """`names` 를 계산하는 데 필요한 속성을 계산하는 순서로 반환합니다. 층을 정할 수 없으면 `ValueError` 입니다."""
        order = self.upstream(names, include_weak=True)
        self.computation_phases(order)
        return order
