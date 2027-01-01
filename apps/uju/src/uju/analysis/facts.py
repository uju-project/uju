"""실행이 쓰는 분석 결과를 모읍니다.

빌드가 이 결과를 생성한 `main.py` 의 `Model._uju_runtime_facts` 에 적습니다. 실행은 그것을 읽어 분석기를 만들지 않고
캐시를 관리합니다. 큰 모델에서는 분석에 수십 초가 걸립니다. 빌드하지 않은 모델을 직접 임포트하면 이 정보가 없으므로
분석기를 만들어 같은 함수로 구합니다.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from ..definitions import DefinitionKind
from ..graphs import collect_closure
from ..spec import model_spec
from .info import AttributeInfo, FieldReads

if TYPE_CHECKING:
    from .analyzer import ModelAnalyzer

#: 다음 계약에서 값을 다시 쓸 수 있는지 정하는 이름입니다. 의존하는 속성, 계약 필드, 필드 이름의 앞부분입니다.
CarryNames = tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]


def carry_static(attributes: Mapping[str, AttributeInfo], name: str) -> CarryNames | None:
    """속성의 값을 정하는 이름을 모읍니다. 이 이름들의 값이 같은 계약끼리는 속성의 값도 같습니다.

    값을 정하는 것을 다 알 수 없으면 `None` 입니다. 이름을 모르는 필드를 읽거나 `self.policy_id` 를 읽는 경우입니다.
    계약 번호는 계약마다 다르므로 다시 쓸 수 있는 계약이 없습니다.
    """
    graph = {reader: (*info.dependencies, *info.weak_dependencies) for reader, info in attributes.items()}
    closure = collect_closure(graph, [name])
    infos = [attributes[member] for member in closure if member in attributes]
    fields = FieldReads.union([info.policy_fields for info in infos])
    if fields.opaque or any("policy_id" in info.uju_property_reads for info in infos):
        return None
    return tuple(sorted(closure)), tuple(sorted(fields.names)), tuple(sorted(fields.prefixes))


def runtime_facts(analyzer: ModelAnalyzer) -> dict[str, Any]:
    """실행이 쓰는 분석 결과입니다. 빌드가 언제나 같은 코드를 만들도록 이름을 정렬합니다."""
    attributes = analyzer.attributes

    def names(*, where) -> tuple[str, ...]:
        return tuple(sorted(name for name, info in attributes.items() if where(info)))

    calls_framework = names(where=lambda info: info.uju_method_calls)
    return {
        "properties": names(where=lambda info: info.kind is DefinitionKind.PROPERTY),
        "time_methods": names(where=lambda info: info.kind is DefinitionKind.TIME_METHOD),
        "policy_dependent": names(where=lambda info: info.is_policy_dependent),
        "scenario_dependent": names(where=lambda info: info.is_scenario_dependent),
        "table_lookup_dependent": tuple(sorted(analyzer.downstream(calls_framework, include_weak=True))),
        "carry_columns": {
            name: carry_static(attributes, name)
            for name in sorted(model_spec(analyzer.model_cls).carry_across_policies)
        },
    }
