"""분석기가 모델을 다 읽은 뒤 돌리는 검증입니다. 통과하지 못한 모델은 빌드할 수 없습니다.

검증은 :data:`MODEL_GATES` 의 순서로 돌고, 처음 통과하지 못한 검증이 예외를 냅니다. 새 검증은 그 표에 더합니다.
"""

from __future__ import annotations

import ast
import inspect
import weakref
from collections import defaultdict
from collections.abc import Callable, Collection
from typing import TYPE_CHECKING

from ..definitions import DefinitionKind
from ..frameworknames import CASES_ATTRIBUTE, model_classes
from ..sourcetree import source_tree
from ..spec import model_spec
from .bindings import FRAMEWORK_NAME_BINDING_HINT
from .findings import Finding, GateError, in_source_order
from .info import FieldReads
from .wrongcalls import wrong_call_hint, wrong_call_text

if TYPE_CHECKING:
    from .analyzer import ModelAnalyzer

#: 클래스마다 두 번 이상 정의한 공개 이름과 그 줄입니다. 상품마다 분석기를 만들어도 소스는 한 번만 읽습니다.
_DUPLICATES: weakref.WeakKeyDictionary[type, dict[str, list[int]]] = weakref.WeakKeyDictionary()


def _is_case_decorator(decorator: ast.expr) -> bool:
    """`@case(…)` 나 `@case.default` 처럼 쓴 데코레이터인지 이름으로 봅니다."""
    match decorator:
        case ast.Call(func=named) | ast.Attribute(attr="default", value=named):
            return (isinstance(named, ast.Name) and named.id == "case") or (
                isinstance(named, ast.Attribute) and named.attr == "case"
            )
    return False


def _duplicate_definitions(cls: type) -> dict[str, list[int]]:
    """클래스 하나가 두 번 이상 정의한 공개 이름과 그 줄입니다. 소스를 읽지 못하면 비어 있습니다."""
    if cls in _DUPLICATES:
        return _DUPLICATES[cls]
    tree = source_tree(cls)
    if tree is None:
        return {}
    # 메타클래스가 묶은 이름은 상품마다 정의가 하나씩이므로 여러 번 나와도 됩니다. 모델이 만든 다른 `case` 데코레이터를
    # 붙인 정의는 여기에 없으므로 중복입니다.
    cases: Collection[str] = cls.__dict__.get(CASES_ATTRIBUTE) or ()
    lines: defaultdict[str, list[int]] = defaultdict(list)
    for class_node in tree.body:
        if not isinstance(class_node, ast.ClassDef):
            continue
        for item in class_node.body:
            if not isinstance(item, (ast.FunctionDef, ast.ClassDef)) or item.name.startswith("_"):
                continue
            if item.name in cases and any(_is_case_decorator(decorator) for decorator in item.decorator_list):
                continue
            lines[item.name].append(item.lineno)
    _DUPLICATES[cls] = {name: found for name, found in lines.items() if len(found) > 1}
    return _DUPLICATES[cls]


def require_single_definitions(analyzer: ModelAnalyzer) -> None:
    """한 클래스가 같은 이름을 두 번 정의하면 앞의 정의가 조용히 사라지므로 중단합니다."""
    lines = [
        f"  - '{name}': defined more than once in class '{cls.__name__}' (lines: {', '.join(map(str, found))}).\n"
        for cls in model_classes(analyzer.model_cls)
        for name, found in _duplicate_definitions(cls).items()
    ]
    if lines:
        raise ValueError(
            f"Duplicate definitions were found in model '{analyzer.model_cls.__name__}'.\n\n"
            f"Members defined more than once:\n{''.join(lines)}\nEach member must be defined once in a class."
        )


def require_uju_names_unbound(analyzer: ModelAnalyzer) -> None:
    """모델 패키지가 uju 의 공개 이름을 다른 것으로 정의하면 중단합니다(`uju.analysis.bindings`)."""
    lines = [f"  - {binding.describe()}\n" for binding in analyzer.framework_name_bindings]
    if lines:
        raise ValueError(
            f"The package source of model '{analyzer.model_cls.__name__}' binds public uju names outside uju:\n"
            f"{''.join(lines)}{FRAMEWORK_NAME_BINDING_HINT}"
        )


def unknown_spec_names(analyzer: ModelAnalyzer) -> list[tuple[str, str]]:
    """`uju_spec` 에 적었지만 모델에 없는 이름의 `(항목, 이름)` 입니다.

    - `carry_across_policies` 는 모델 속성의 이름입니다. 다른 상품에만 있는 속성도 됩니다.
    - `outputs` 는 이 상품에 있는 시간 메서드의 이름입니다.
    - `optional_policy_fields` 는 모델이 읽는 계약 필드의 이름입니다. 상품마다 읽는 필드가 다르므로 상품을 고르지 않은
      분석기에서만 확인합니다. 필드 이름을 실행 중에 만드는 정의가 있으면 확인할 수 없습니다.
    """
    spec = model_spec(analyzer.model_cls)
    attributes = analyzer.attributes
    known = attributes.keys() | analyzer.absent_names
    unknown = [("carry_across_policies", name) for name in spec.carry_across_policies if name not in known]
    unknown += [
        ("outputs", name)
        for name in spec.outputs
        if name not in attributes or attributes[name].kind is not DefinitionKind.TIME_METHOD
    ]
    fields = FieldReads.union([info.policy_fields for info in attributes.values()])
    if analyzer.product is None and not fields.opaque and not fields.prefixes:
        known_fields = {field.upper() for field in fields.names}
        unknown += [
            ("optional_policy_fields", name) for name in spec.optional_policy_fields if name.upper() not in known_fields
        ]
    return unknown


def require_spec_names(analyzer: ModelAnalyzer) -> None:
    """`uju_spec` 에 모델에 없는 이름을 적으면 중단합니다."""
    unknown = unknown_spec_names(analyzer)
    if unknown:
        raise GateError(
            "spec_names",
            f"uju_spec of model '{analyzer.model_cls.__name__}' lists names that are not in the model",
            [
                Finding(
                    f"A name in uju_spec.{field} is not in the model: {name}", {"spec_field": field, "spec_name": name}
                )
                for field, name in unknown
            ],
            hint="Names in uju_spec must exist in the model: carry_across_policies holds model attribute names, "
            "optional_policy_fields holds policy field names the model reads as literals, and outputs holds names of "
            "time methods that exist for every product in the build.",
            next_step="Fix the names in the model contract (uju_spec) and run again.",
        )


def require_no_overrides(analyzer: ModelAnalyzer) -> None:
    """상속하는 클래스들이 같은 속성을 정의하면 중단합니다. 어느 정의를 분석한 것인지 알기 어렵습니다."""
    lines = [
        f"  - '{name}': defined in '{overriding.__name__}' and also in '{overridden.__name__}'.\n"
        for name, overriding, overridden in analyzer.overrides
    ]
    if lines:
        raise ValueError(
            f"Attribute overrides were found in model '{analyzer.model_cls.__name__}'.\n\n"
            f"Overridden attributes:\n{''.join(lines)}\n"
            "An attribute must be defined once in the inheritance hierarchy."
        )


def require_return_annotations(analyzer: ModelAnalyzer) -> None:
    """반환 타입 주석이 없는 정의가 있으면 중단합니다."""
    for name, info in analyzer.attributes.items():
        if info.return_type is None or info.return_type is inspect.Signature.empty:
            raise ValueError(f"A return type annotation is required: {info.class_name}.{name}")


def require_one_time_direction(analyzer: ModelAnalyzer) -> None:
    """자기 과거와 자기 미래를 함께 읽는 시간 메서드가 있으면 중단합니다. 어느 방향으로 계산해도 아직 없는 값을
    읽습니다.

    다른 속성의 미래를 읽는 것은 그 속성을 먼저 계산하면 되므로 막지 않습니다(`uju.analysis.computation`).
    """
    for name, info in analyzer.attributes.items():
        if info.time_ref_conflict:
            raise ValueError(
                "A time method cannot read both its own future (t+...) and its own past or an unclear time (t-..., "
                f"func(t) and so on): {info.class_name}.{name}. The same applies when it reads itself with an index "
                "that cannot be placed before or after t (`self.X(t + self.K)`, `self.X(self.elapsed(t) + 1)`). Write "
                "the index of a self read in a form that shows its direction, such as `t - 1` or `t + 1`"
            )


def require_timeless_properties(analyzer: ModelAnalyzer) -> None:
    """시간 메서드를 읽는 프로퍼티가 있으면 중단합니다."""
    attributes = analyzer.attributes
    for name, info in attributes.items():
        if info.kind is not DefinitionKind.PROPERTY:
            continue
        time_methods = sorted(
            read
            for read in info.dependencies
            if read in attributes and attributes[read].kind is DefinitionKind.TIME_METHOD
        )
        if time_methods:
            raise ValueError(f"A property cannot depend on a time method: {name} -> {time_methods}")


def require_plain_returns(analyzer: ModelAnalyzer) -> None:
    """`return` 문이 반환할 Record 를 식에 쓰면 중단합니다(`returnslots.operated_return_slots`)."""
    lines = [
        f"  - '{info.class_name}.{name}': Record '{variable}' is used in an expression in a return statement "
        f"(line {line}).\n"
        for name, info in analyzer.attributes.items()
        for variable, line in info.operated_return_slots
    ]
    if lines:
        raise ValueError(
            f"Invalid use of a return value object was found in model '{analyzer.model_cls.__name__}'.\n\n"
            f"A Record received from return_value(…) may only be returned as a bare name:\n"
            f"{''.join(lines)}\n"
            "Set the fields of the Record first and write 'return rec' on the next line. To choose between two "
            "Records, write one return in each branch of an if."
        )


def require_return_slot_calls(analyzer: ModelAnalyzer) -> None:
    """`return_value(…)` 호출, 값을 돌려주지 않는 길, Record 생성이 파이썬과 C 엔진에서 다르게 동작하면 중단합니다."""
    found = in_source_order(
        Finding.at(name, line, form, form=form)
        for name, info in analyzer.attributes.items()
        for line, form in info.return_slot_calls
    )
    if found:
        raise GateError(
            "return_slot_calls",
            f"Definitions of model '{analyzer.model_cls.__name__}' use the return slot differently from the Python "
            "path",
            found,
            hint="`return_value()` is a new zero value on every call on the Python path, but in the C engine it is the "
            "one return slot of this definition. Call it once per definition and only in the form of the return "
            "annotation (`return_value()` for an array, `return_value(records.X)` for a Record). Inside a definition a "
            "Record cannot be created with its constructor (`records.X()`); create local arrays with "
            "`np.zeros(shape)`. A definition that calls it returns a value on every path: without `return` the C "
            "engine keeps what was written to the slot and the Python path returns zeros.",
            next_step="Fix the definitions that create the return slot and run again.",
        )


def require_known_calls(analyzer: ModelAnalyzer) -> None:
    """부를 수 없는 이름을 부르거나, 분석기가 따라갈 수 없게 `self` 를 넘기는 정의가 있으면 중단합니다."""
    model_names = list(analyzer.attributes)
    hints = {
        (kind, name): wrong_call_hint(kind, name, model_names)
        for info in analyzer.attributes.values()
        for _, kind, name in info.wrong_calls
    }
    found = in_source_order(
        Finding.at(attribute, line, f"{form}; {hint}", form=form, hint=hint)
        for attribute, info in analyzer.attributes.items()
        for line, kind, name in info.wrong_calls
        for form, hint in [(wrong_call_text(kind, name), hints[kind, name])]
    )
    if found:
        raise GateError(
            "call_forms",
            f"Definitions of model '{analyzer.model_cls.__name__}' make calls in a form that cannot be called",
            found,
            hint="Call model attributes and framework methods as `self.X(…)`, and uju functions as `X(…)` after "
            "`from uju import X`. A call the analyzer does not know fails the policy at run time with "
            "`AttributeError` or `NameError`.",
            next_step="Fix the calls that cannot be called and run again.",
        )


#: 검증과 그 순서입니다. 처음 통과하지 못한 검증의 예외만 나오므로 사용자가 고치는 순서이기도 합니다.
MODEL_GATES: tuple[Callable[[ModelAnalyzer], None], ...] = (
    require_single_definitions,
    require_uju_names_unbound,
    require_spec_names,
    require_no_overrides,
    require_return_annotations,
    require_one_time_direction,
    require_timeless_properties,
    require_plain_returns,
    require_return_slot_calls,
    require_known_calls,
)


def run_model_gates(analyzer: ModelAnalyzer) -> None:
    for gate in MODEL_GATES:
        gate(analyzer)
