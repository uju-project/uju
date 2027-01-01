"""모델이 다시 정의할 수 없는 프레임워크의 이름을 정하고 검사합니다.

메타클래스는 클래스를 만들 때 :func:`validate_framework_names` 로 검사하고, 모델 코드를 생성하는 도구는
`uju.core.reserved_model_names` 로 이름을 미리 확인합니다. 두 쪽이 이 모듈의 규칙을 씁니다. 프레임워크의 클래스인지
확인하는 함수도 여기 있습니다.

`Uju` 를 만드는 메타클래스가 이 모듈을 쓰므로 `Uju` 를 import 할 수 없습니다. `Uju` 의 MRO 를 읽는 `framework_classes()`
는 `uju.core` 에 있습니다.
"""

from __future__ import annotations

import dataclasses
import functools
import inspect
from collections.abc import Iterable, Iterator
from typing import NamedTuple

from .cases import CaseGroup
from .definitions import TimeMethodCache
from .spec import SPEC_ATTRIBUTE, ModelContractError, ModelSpec

# =============================================================================
# 프레임워크 클래스 알아보기
# =============================================================================

#: 이 패키지에서 정의한 클래스는 프레임워크 클래스입니다.
_FRAMEWORK_PACKAGE = "uju"

#: 메타클래스(`uju.meta.UjuMeta`)가 만드는 클래스마다 적는 속성입니다. `Uju` 만 참입니다.
BASE_MARKER = "_is_base_uju"
#: 메타클래스가 `@case` 정의(이름 → `uju.cases.CaseGroup`)를 저장하는 클래스 속성입니다.
CASES_ATTRIBUTE = "_cases"
#: 메타클래스가 모든 클래스에 넣는 이름입니다. 모델이 정의한 것이 아닙니다.
_META_INJECTED_NAMES = frozenset({BASE_MARKER, CASES_ATTRIBUTE})


def is_framework_class(klass: type) -> bool:
    """uju 패키지에서 정의한 클래스인지입니다."""
    module = getattr(klass, "__module__", None) or ""
    return module == _FRAMEWORK_PACKAGE or module.startswith(_FRAMEWORK_PACKAGE + ".")


def framework_base(cls: type) -> type | None:
    """`cls` 의 MRO 에 있는 `Uju` 입니다. 없으면 `None` 입니다."""
    return next((klass for klass in cls.__mro__ if klass.__dict__.get(BASE_MARKER) is True), None)


def model_classes(cls: type) -> list[type]:
    """모델의 정의가 들어 있는 클래스를 MRO 순서로 반환합니다.

    프레임워크 클래스와 `object`, `Uju` 를 상속하지 않는 믹스인은 뺍니다. `cls` 가 `Uju` 의 하위 클래스가 아니면
    믹스인도 넣습니다.
    """
    base = framework_base(cls)
    return [
        klass
        for klass in cls.__mro__
        if klass is not object and not is_framework_class(klass) and (base is None or issubclass(klass, base))
    ]


def _made_by_the_metaclass(klass: type) -> bool:
    """메타클래스가 만든 클래스인지입니다."""
    return BASE_MARKER in vars(klass)


# =============================================================================
# 프레임워크 이름
# =============================================================================


def _instance_state_attribute(klass: type) -> str:
    """프레임워크 클래스가 인스턴스 속성의 이름을 적는 클래스 상수의 이름(`_UJU_INSTANCE_NAMES`)입니다.

    `__init__` 이 `self._x = …` 로 만드는 이름은 클래스 `__dict__` 에 없어 따로 적습니다. MRO 의 프레임워크 클래스마다
    상수가 따로 있도록 클래스 이름을 붙입니다. 이름이 밑줄로 시작하는 클래스(`_TableReader`)는 그 밑줄을 뗍니다. 밑줄
    둘로 시작하는 이름은 파이썬이 클래스 안에서 바꾸기 때문입니다. 소스와 같은지는 `tests/test_meta_framework_names.py`
    가 확인합니다.
    """
    return f"_{klass.__name__.lstrip('_').upper()}_INSTANCE_NAMES"


def instance_state_names(klass: type) -> frozenset[str]:
    """프레임워크 클래스가 만드는 인스턴스 속성의 이름입니다."""
    return frozenset(vars(klass).get(_instance_state_attribute(klass), ()))


#: 모델 클래스가 정의할 수 없는 특수 메서드입니다.
#:
#: - `__init__`, `__new__`: 모델이 `super().__init__()` 을 부르지 않으면 프레임워크의 인스턴스 속성이 없어서 실행이
#:   `AttributeError` 로 끝납니다. 부르더라도 실행기가 넘기는 인자와 맞지 않을 수 있습니다.
#: - `__getattr__`, `__getattribute__`, `__setattr__`, `__delattr__`: 값의 캐시와 계약 필드 읽기가 모두 인스턴스 속성을
#:   거칩니다. 모델이 이것을 바꾸면 파이썬으로 계산한 값만 달라집니다.
#: - `__init_subclass__`: 메타클래스가 모델 계약을 검사하기 전에 실행됩니다.
#:
#: 그 밖의 특수 메서드(`__repr__`, `__str__` 등)는 정의할 수 있습니다.
FRAMEWORK_DUNDERS = frozenset(
    {"__init__", "__new__", "__getattr__", "__getattribute__", "__setattr__", "__delattr__", "__init_subclass__"}
)

#: 모델이 정의하는 프레임워크 이름입니다. 모델 계약 하나이고, `ModelSpec` 인스턴스여야 합니다.
_MODEL_FILLED_NAMES = frozenset({SPEC_ATTRIBUTE})


def _is_dunder(name: str) -> bool:
    """`__x__` 형태의 이름인지입니다."""
    return len(name) > 4 and name.startswith("__") and name.endswith("__")


def _is_callable_member(raw) -> bool:
    """클래스 `__dict__` 의 값이 프로퍼티나 메서드인지입니다."""
    if isinstance(raw, (property, functools.cached_property, TimeMethodCache, CaseGroup)):
        return True
    return isinstance(raw, (staticmethod, classmethod)) or inspect.isfunction(raw)


def is_definition_member(raw) -> bool:
    """모델 클래스의 공개 이름에 쓸 수 있는 값인지입니다. 프로퍼티와 메서드, 클래스 안의 클래스, 모델 계약, `None` 이
    됩니다.

    `max_rate = 0.05` 같은 상수는 안 됩니다. 파이썬으로 계산하면 `self.max_rate` 가 값이지만, IR 은 `self.X` 를 모델
    정의로 읽기 때문입니다. 모델의 상수는 `sizes.py` 에 적습니다. `None` 은 클래스를 만든 뒤에 도구가 값을 쓰는 속성으로
    봅니다.
    """
    return _is_callable_member(raw) or isinstance(raw, (type, ModelSpec)) or raw is None


def _member_kind(raw) -> str:
    """클래스 `__dict__` 의 값을 오류 메시지에 적는 이름입니다."""
    if isinstance(raw, (property, functools.cached_property)):
        return "property"
    if isinstance(raw, TimeMethodCache):
        return "time method"
    if _is_callable_member(raw):
        return "method"
    return "class attribute"


def _framework_names(mro: Iterable[type]) -> dict[str, tuple[type, str]]:
    """프레임워크 클래스가 가진 이름마다, 그 이름을 가진 클래스와 종류를 반환합니다.

    특수 메서드와 메타클래스가 넣은 이름, 모델이 정의하는 `uju_spec` 은 뺍니다. 내부 클래스(`_TableReader`)의 이름은
    그것을 상속한 공개 클래스(`Uju`)의 이름으로 적습니다. 모델 작성자는 `Uju.table_lookup` 으로 알고 있기 때문입니다.
    """
    names: dict[str, tuple[type, str]] = {}
    face: type | None = None
    for klass in mro:
        if not is_framework_class(klass):
            continue
        if not klass.__name__.startswith("_"):
            face = klass
        shown = face or klass
        members = vars(klass)
        for name, raw in members.items():
            if _is_dunder(name) or name in _META_INJECTED_NAMES or name in _MODEL_FILLED_NAMES:
                continue
            names.setdefault(name, (shown, _member_kind(raw)))
        for name in members.get(_instance_state_attribute(klass), ()):
            names.setdefault(name, (shown, "instance state"))
    return names


class ReservedModelNames(NamedTuple):
    """모델이 가질 수 없는 이름입니다(:func:`reserved_names`)."""

    #: 정의할 수 없는 프레임워크 이름입니다. 프로퍼티, 시간 메서드, 메서드, 클래스 속성이 모두 안 됩니다.
    framework: frozenset[str]
    #: `ModelSpec` 인스턴스로만 정의할 수 있는 속성(`uju_spec`)입니다.
    model_filled: frozenset[str]


def reserved_names(framework_classes: Iterable[type]) -> ReservedModelNames:
    """`framework_classes` 를 상속한 모델이 가질 수 없는 이름을 반환합니다.

    `framework_classes` 는 `Uju` 의 MRO 순서입니다. `Uju` 로 부르는 함수는 `uju.core.reserved_model_names` 입니다.
    """
    return ReservedModelNames(
        framework=frozenset(_framework_names(framework_classes)), model_filled=_MODEL_FILLED_NAMES
    )


# =============================================================================
# 클래스를 만들 때의 검사
# =============================================================================


def _first_owner(cls: type, name: str) -> type | None:
    """MRO 에서 `name` 을 처음 정의한 클래스입니다. 이미 만든 부모 모델이면 `None` 입니다.

    부모 모델은 만들 때 이 검사를 통과했습니다. 거기 있는 프레임워크 이름은 클래스를 만든 뒤에 대입한
    것(`Model._uju_build_product = …`)이므로 검사하지 않습니다.
    """
    for klass in cls.__mro__:
        if name not in vars(klass):
            continue
        if klass is not cls and _made_by_the_metaclass(klass) and not is_framework_class(klass):
            return None
        return klass
    return None


def _model_members(cls: type, names: Iterable[str]) -> Iterator[tuple[str, type, object]]:
    """`names` 가운데 모델이 정의한 것을 이름 순서로 반환합니다.

    값은 이름, 정의한 클래스, 클래스 `__dict__` 의 값입니다.
    """
    for name in sorted(names):
        owner = _first_owner(cls, name)
        if owner is not None and owner is not object and not is_framework_class(owner):
            yield name, owner, vars(owner)[name]


class _Violation(NamedTuple):
    """모델 클래스를 만들 수 없는 까닭 하나입니다. `members` 가 비어 있으면 문제가 없습니다."""

    reason: str
    members: list[str]
    advice: str


def _shadowed_framework_names(cls: type) -> _Violation:
    """프레임워크 이름을 다시 정의했습니다."""
    framework = _framework_names(cls.__mro__)
    members = []
    for name, owner, raw in _model_members(cls, framework):
        home, home_kind = framework[name]
        members.append(
            f"{owner.__name__}.{name} [{_member_kind(raw)}] ← framework {home.__name__}.{name} [{home_kind}]"
        )
    return _Violation(
        "Framework names are defined again. The Python path can use the model's definition while the engine uses the "
        "framework's by name, so the two paths silently diverge:",
        members,
        "Use other names (underscore names too). The only attribute a model fills in is "
        f"{', '.join(sorted(_MODEL_FILLED_NAMES))}.",
    )


def _malformed_contract(cls: type) -> _Violation:
    """모델 계약이 `ModelSpec` 이 아닙니다."""
    return _Violation(
        f"The framework reads the model contract `{SPEC_ATTRIBUTE}` from the class as a value, so it must be a "
        "`ModelSpec` instance (not a property, function, time method or another value):",
        [
            f"{owner.__name__}.{name} [{_member_kind(raw)}] = {raw!r}"
            for name, owner, raw in _model_members(cls, [SPEC_ATTRIBUTE])
            if not isinstance(raw, ModelSpec)
        ],
        f"Import it with `from uju import ModelSpec` and write `{SPEC_ATTRIBUTE} = ModelSpec(calc_origin=…, "
        "products=…)`; if it is a model variable of the same name, rename the variable.",
    )


def _class_constants(cls: type) -> tuple[_Violation, _Violation]:
    """공개 클래스 속성이 정의가 아닙니다. 모델 계약의 항목과 상수를 나눠 반환합니다.

    이름이 `ModelSpec` 의 필드와 같으면(대소문자 무관) 상수가 아니라 `uju_spec` 에 적을 항목입니다. 그것을 `sizes.py` 로
    옮기면 아무도 읽지 않아 계약은 기본값이 되고, 실행은 오류 없이 다른 구간을 계산합니다.
    """
    public = {
        name
        for klass in cls.__mro__
        if klass is not object and not is_framework_class(klass)
        for name in vars(klass)
        if not name.startswith("_")
    }
    spec_fields = {field.name for field in dataclasses.fields(ModelSpec)}
    contract_items: list[str] = []
    constants: list[str] = []
    for name, owner, raw in _model_members(cls, public - _MODEL_FILLED_NAMES - _framework_names(cls.__mro__).keys()):
        if is_definition_member(raw):
            continue
        member = f"{owner.__name__}.{name} [class attribute] = {raw!r:.60}"
        if name.lower() in spec_fields:
            contract_items.append(f"{member} → `ModelSpec({name.lower()}={raw!r:.60})`")
        else:
            constants.append(member)
    return (
        _Violation(
            "Model contract entries are written as class attributes. The framework reads the contract only from "
            f"`{SPEC_ATTRIBUTE}`, so these attributes are not part of the contract:",
            contract_items,
            f"Import it with `from uju import ModelSpec`, write `{SPEC_ATTRIBUTE} = ModelSpec(calc_origin=…)` with "
            "lowercase field names, and delete the class attributes.",
        ),
        _Violation(
            "Public class attributes (constants) that are not properties, time methods or methods are not supported. "
            "The Python path reads them as `self.name`, but the engine reads `self.name` as a model definition:",
            constants,
            "Put constants in `sizes.py` as module constants and read them as `sizes.name`.",
        ),
    )


def _overridden_dunders(cls: type) -> _Violation:
    """프레임워크의 특수 메서드를 정의했습니다(:data:`FRAMEWORK_DUNDERS`)."""
    return _Violation(
        "Special methods owned by the framework are defined. Overriding `__init__` leaves the framework state "
        "(`_table_dirs` …) unset, so the run dies with `AttributeError`, and intercepting attribute access changes the "
        "path of caching and policy field reads:",
        [f"{owner.__name__}.{name}" for name, owner, _ in _model_members(cls, FRAMEWORK_DUNDERS)],
        "Delete them. Put a value prepared once per policy in a property (computed on first read), and a value the run "
        "decides in `[run.params]` (`self.run_param`). The list is `uju.frameworknames.FRAMEWORK_DUNDERS`.",
    )


def validate_framework_names(cls: type) -> None:
    """모델 클래스가 프레임워크의 규칙을 어기면 `ModelContractError` 를 냅니다. `TypeError` 의 하위 클래스입니다.

    모델이 `policy` 나 `run_param` 같은 이름을 다시 정의하면, 파이썬 경로는 모델의 정의를 쓰고 엔진은 프레임워크의
    정의를 써서 값이 달라집니다. 파이썬 경로와 보드, 빌드가 모두 모델을 import 하므로 클래스를 만들 때 검사합니다.
    """
    if is_framework_class(cls):
        return
    violations = [
        _shadowed_framework_names(cls),
        _malformed_contract(cls),
        *_class_constants(cls),
        _overridden_dunders(cls),
    ]
    found = [violation for violation in violations if violation.members]
    if not found:
        return
    lines = [f"Cannot create model class '{cls.__name__}'."]
    for violation in found:
        lines.append(violation.reason)
        lines.extend(f"  - {member}" for member in violation.members)
        lines.append(f"  {violation.advice}")
    raise ModelContractError("\n".join(lines))
