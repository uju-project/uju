"""모델 속성 하나를 분석하고, 상품마다의 결과를 합치고, 의존하는 속성으로 성질을 전합니다."""

from __future__ import annotations

import dataclasses
import inspect
from collections.abc import Collection, Iterable, Mapping, Sequence
from typing import Any, NamedTuple

from ..definitions import DefinitionKind, return_annotation
from ..graphs import collect_closure, reverse_graph
from ..nameorigin import function_namespace
from ..timeaxis import Direction
from .classfacts import ClassFacts
from .info import AttributeInfo, FieldReads, ReturnKind, TableRead, classify_return_kind
from .modelclasses import STATE_ATTRIBUTES, UserDefinition, case_products
from .policyreads import scan_policy_reads
from .returnslots import operated_return_slots, return_slot_calls
from .selfescape import SelfEscapes, resolve_self_escapes
from .selfreads import SelfReads
from .tablereads import scan_table_reads
from .textconstants import definition_tree
from .timereads import TimeReads
from .wrongcalls import SELF_ESCAPE, wrong_calls

#: `self` 를 따라가지 못한 정의가 읽는다고 보는 상태입니다. 시나리오마다 다시 계산하지는 않습니다. 그렇게 두면 모델
#: 점검보다 빌드가 먼저 다른 이유로 실패합니다.
_ASSUMED_STATE = STATE_ATTRIBUTES - {"scenario_id"}


class AttributeAnalysis(NamedTuple):
    """속성 하나의 분석입니다. 의존하는 속성의 성질은 아직 더하지 않았습니다."""

    info: AttributeInfo
    #: 고른 상품에는 정의가 없는데 이 속성이 읽는 이름입니다.
    absent_reads: frozenset[str]


# =============================================================================
# 정의 하나
# =============================================================================


def analyze_definition(facts: ClassFacts, name: str, definition: UserDefinition) -> AttributeAnalysis:
    function = definition.function
    source, start_line = _source_of(function)
    tree = definition_tree(source, function)
    namespace = function_namespace(function)

    return_type = return_annotation(function)
    return_kind = classify_return_kind(return_type)
    takes_time = list(inspect.signature(function).parameters) == ["self", "t"]
    info = AttributeInfo(
        name=name,
        kind=DefinitionKind.TIME_METHOD if takes_time else DefinitionKind.PROPERTY,
        return_kind=return_kind,
        full_code=source,
        module=function.__module__,
        class_name=definition.owner.__name__,
        start_line=start_line,
        return_type=return_type,
        products=definition.products,
    )

    escapes = resolve_self_escapes(tree, namespace, facts.escape_members, function_namespace)
    reads = SelfReads(escapes.tree)
    followed = [SelfReads(helper) for helper in escapes.helpers]
    names = set().union(*(found.read | found.called for found in (reads, *followed)))
    _set_dependencies(info, facts, escapes, reads, followed)
    _set_inputs(info, facts, escapes, names)

    record_classes = facts.record_classes
    info.return_slot_calls = return_slot_calls(tree, start_line, return_type, return_kind, record_classes, namespace)
    if return_kind is ReturnKind.RECORD:
        info.operated_return_slots = operated_return_slots(tree, start_line, {return_type.__name__}, namespace)
    missing = reads.called - facts.self_names
    if missing or facts.bare_method_call.search(source):
        info.wrong_calls = wrong_calls(tree, start_line, missing, facts.framework_methods, namespace)
    if escapes.opaque:
        found = {(site.line + max(start_line, 1) - 1, SELF_ESCAPE, site.form) for site in escapes.opaque}
        info.wrong_calls = sorted({*info.wrong_calls, *found})
    return AttributeAnalysis(info, frozenset(names & facts.absent_names))


def _source_of(function: Any) -> tuple[str, int]:
    """정의의 소스와 시작 줄입니다. 실행 중에 만든 함수처럼 소스가 없으면 빈 문자열과 0 입니다."""
    try:
        lines, start_line = inspect.getsourcelines(function)
    except (TypeError, OSError):
        return "", 0
    return "".join(lines), start_line


def _set_dependencies(
    info: AttributeInfo, facts: ClassFacts, escapes: SelfEscapes, reads: SelfReads, followed: Sequence[SelfReads]
) -> None:
    """읽는 속성과 그 시점을 채웁니다."""
    # 다른 함수가 `self` 를 받으면 반환할 Record 를 그 함수가 고칠 수 있으므로 필드의 범위를 추론하지 않습니다.
    record = info.return_type if not escapes.helpers and not escapes.opaque else None
    takes_time = info.kind is DefinitionKind.TIME_METHOD
    timing = TimeReads(info.name, escapes.tree, takes_time=takes_time, record=record)
    for target, call in reads.calls:
        if target in facts.attribute_names:
            timing.add(target, call)
    for helper in followed:
        for target, call in helper.calls:
            if target in facts.attribute_names:
                timing.add_followed(target, call)
    read = reads.read.union(*(helper.read - {info.name} for helper in followed))
    info.dependencies = sorted(timing.strong | (read & facts.attribute_names))
    info.weak_dependencies = sorted(timing.weak)
    info.future_dependencies = sorted(timing.future)
    info.past_dependencies = sorted(timing.past)
    info.same_step_reads = sorted(set(timing.same_step))
    info.requires_forward = timing.own_past
    info.time_ref_conflict = timing.own_past and timing.own_future
    info.time_direction = timing.direction


def _set_inputs(info: AttributeInfo, facts: ClassFacts, escapes: SelfEscapes, names: Collection[str]) -> None:
    """프레임워크에서 읽는 것을 채웁니다. 상태, 계약 필드, 표가 있습니다."""
    methods, properties = names & facts.helper_methods, names & facts.helper_properties
    state = (properties & STATE_ATTRIBUTES) | facts.state_read_through(methods | properties)
    info.uju_method_calls = sorted(methods)
    info.uju_property_reads = sorted(properties)
    info.state_reads = frozenset(state | _ASSUMED_STATE if escapes.opaque else state)

    # 믹스인의 메서드가 읽는 필드는 `helper_field_reads` 에 있습니다.
    followed = [tree for tree in escapes.helpers if getattr(tree, "name", None) not in facts.helper_sources]
    trees = [escapes.tree, *followed]
    fields = FieldReads.union(
        [
            *(scan_policy_reads(tree, facts.name_taking_helpers) for tree in trees),
            *(facts.helper_field_reads[name] for name in methods | properties if name in facts.helper_field_reads),
        ]
    )
    # 필드 이름을 함수의 인자로 받는 읽기가 남아 있으면 그 이름을 정하는 곳이 없습니다.
    info.policy_fields = dataclasses.replace(
        fields, opaque=fields.opaque or fields.parameterized or bool(escapes.opaque), parameterized=False
    )
    info.table_reads = _merged_table_reads(scan_table_reads(tree) for tree in trees)


def _merged_table_reads(reads: Iterable[Iterable[TableRead]]) -> tuple[TableRead, ...]:
    return tuple(dict.fromkeys(read for found in reads for read in found))


# =============================================================================
# 상품마다의 정의 합치기
# =============================================================================


def analyze_attribute(facts: ClassFacts, name: str, definitions: Sequence[UserDefinition]) -> AttributeAnalysis:
    """속성 하나를 분석합니다. 정의가 여럿이면 결과를 합칩니다."""
    analyses = [analyze_definition(facts, name, definition) for definition in definitions]
    info = analyses[0].info
    if len(analyses) > 1:
        info = _merged([analysis.info for analysis in analyses])
        info.products = case_products(definitions)
    return AttributeAnalysis(info, frozenset().union(*(analysis.absent_reads for analysis in analyses)))


def _merged(infos: Sequence[AttributeInfo]) -> AttributeInfo:
    """상품마다의 정의를 합쳐 어느 상품에서든 읽는 것을 모두 담습니다.

    합친 결과는 찾아보는 데만 씁니다. 어느 상품에도 없는 순환이 생길 수 있어 계산 순서를 정하는 데는 쓸 수 없습니다.
    반환 타입처럼 하나만 고를 수 있는 것은 첫 정의의 것입니다.
    """

    def every(field: str) -> list:
        return sorted({value for info in infos for value in getattr(info, field)})

    listed = (
        "dependencies",
        "weak_dependencies",
        "future_dependencies",
        "past_dependencies",
        "same_step_reads",
        "uju_method_calls",
        "uju_property_reads",
        "return_slot_calls",
        "operated_return_slots",
        "wrong_calls",
    )
    kinds = {info.kind for info in infos}
    return_kinds = {info.return_kind for info in infos}
    return dataclasses.replace(
        infos[0],
        **{field: every(field) for field in listed},
        kind=DefinitionKind.TIME_METHOD if DefinitionKind.TIME_METHOD in kinds else DefinitionKind.PROPERTY,
        return_kind=infos[0].return_kind if len(return_kinds) == 1 else ReturnKind.UNKNOWN,
        full_code="\n".join(info.full_code for info in infos),
        requires_forward=any(info.requires_forward for info in infos),
        time_ref_conflict=any(info.time_ref_conflict for info in infos),
        time_direction=max(info.time_direction for info in infos),
        state_reads=frozenset().union(*(info.state_reads for info in infos)),
        policy_fields=FieldReads.union([info.policy_fields for info in infos]),
        table_reads=_merged_table_reads(info.table_reads for info in infos),
    )


# =============================================================================
# 의존하는 속성의 성질
# =============================================================================


def propagate_dependent_traits(attributes: Mapping[str, AttributeInfo]) -> None:
    """의존하는 속성의 성질을 더합니다.

    - 거꾸로 계산하는 속성을 같은 시점에서 읽는 시간 메서드는 함께 거꾸로 계산합니다. 자기 앞 시점을 읽는 메서드는 그럴
      수 없으므로 그대로 둡니다. 그 메서드가 읽는 속성을 먼저 계산합니다(`uju.analysis.computation`).
    - 계약이나 시나리오에 따라 값이 다른 속성을 읽으면 그 속성도 계약이나 시나리오에 따라 다릅니다.
    """
    same_time = {
        name: () if info.kind is not DefinitionKind.TIME_METHOD or info.requires_forward else info.dependencies
        for name, info in attributes.items()
    }
    backward = [name for name, info in attributes.items() if info.time_direction is Direction.BACKWARD]
    for name in collect_closure(reverse_graph(same_time), backward):
        attributes[name].time_direction = Direction.BACKWARD

    readers = reverse_graph({name: {*info.dependencies, *info.weak_dependencies} for name, info in attributes.items()})
    policy_state = {"policy", "policy_id", "policy_file_stem"}
    by_policy = [name for name, info in attributes.items() if info.state_reads & policy_state]
    for name in collect_closure(readers, by_policy):
        attributes[name].is_policy_dependent = True
    by_scenario = [name for name, info in attributes.items() if "scenario_id" in info.state_reads]
    for name in collect_closure(readers, by_scenario):
        attributes[name].is_scenario_dependent = True
