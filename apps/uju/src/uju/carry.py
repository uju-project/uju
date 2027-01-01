"""계약 사이의 나르기입니다. 앞 계약과 키가 같으면 프로퍼티를 다시 계산하지 않고 앞 계약의 값을 씁니다.

요율표를 읽는 프로퍼티는 상품, 성별, 가입 나이처럼 계약 필드 몇 개에만 의존하는 일이 많습니다. 그 필드의 값이 같으면
프로퍼티의 값도 같습니다. 모델은 값을 나를 프로퍼티의 이름만 `ModelSpec.carry_across_policies` 에 적습니다. 키가 되는
필드는 분석기가 의존 관계에서 찾습니다(`uju.analysis.facts.runtime_facts` 의 `carry_columns`).

이 모듈은 분석기가 찾은 이름을 실제 계약 표의 컬럼과 맞추고(:func:`key_columns`), 모델 인스턴스마다 앞 계약의 키를
기억합니다(:class:`PolicyCarry`).
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from collections.abc import Set as AbstractSet
from typing import Any


def key_columns(static: tuple | None, columns: Collection[str]) -> tuple[str, ...]:
    """키가 되는 계약 표의 컬럼을 정렬해 반환합니다. 필드를 다 알 수 없으면 빈 튜플이고, 그런 프로퍼티의 값은 나르지
    않습니다.

    `static` 은 분석기가 찾은 `(의존하는 정의의 이름, 읽는 필드의 이름, 실행 중에 만드는 필드 이름의 앞부분)` 입니다.
    정의의 이름도 키에 넣습니다. 계약 필드와 이름이 같은 정의가 많기 때문입니다. 그래서 실제보다 많은 필드가 키가 될 수
    있지만, 나르는 횟수가 줄 뿐 값은 틀리지 않습니다.

    실행 중에 만드는 이름의 앞부분을 모르거나(`static` 이 `None`), 그 앞부분으로 시작하는 컬럼이 없으면 필드를 알 수
    없습니다.
    """
    if static is None:
        return ()
    member_names, literals, prefixes = static
    columns = set(columns)
    key = set(member_names) & columns
    for literal in literals:
        key |= _columns_named(literal, columns)
    for prefix in prefixes:
        matched = _columns_under(prefix, columns)
        if not matched:
            return ()
        key |= matched
    return tuple(sorted(key))


def _columns_named(literal: str, columns: AbstractSet[str]) -> set[str]:
    """필드 이름이 가리키는 컬럼입니다. 계약 표에 없으면 비어 있습니다.

    배열 필드는 `fund_share(3)` 처럼 읽지만 계약 표의 컬럼은 `fund_share` 하나입니다(`uju.policyfields`). 계약 표에 없는
    필드는 다른 상품만 읽거나 읽으면 예외가 나므로 값에 영향을 주지 않습니다.
    """
    if literal in columns:
        return {literal}
    base, sep, index = literal.rpartition("(")
    if sep and index.endswith(")") and index[:-1].lstrip("-").isdigit() and base in columns:
        return {base}
    return set()


def _columns_under(prefix: str, columns: AbstractSet[str]) -> set[str]:
    """`'fund_code('` 처럼 실행 중에 만드는 이름의 앞부분이 가리킬 수 있는 모든 컬럼입니다."""
    base = prefix.rstrip("([-. _")
    if not base:
        return set()
    return {column for column in columns if column.startswith(base)}


class PolicyCarry:
    """모델 인스턴스 하나가 기억하는 앞 계약의 키입니다.

    바로 앞 계약의 키만 기억하므로, 키가 같은 계약이 이어져 있지 않으면 나르는 횟수가 줄어듭니다.
    """

    def __init__(self) -> None:
        #: 프로퍼티마다 앞 계약의 키입니다.
        self._keys: dict[str, tuple] = {}
        #: 프로퍼티마다 키가 되는 컬럼입니다. 아래의 계약 표나 분석 결과가 바뀌면 비웁니다.
        self._columns: dict[str, tuple[str, ...]] = {}
        self._policies: Any = None
        self._facts: Mapping[str, tuple | None] | None = None

    def forget_keys(self) -> None:
        """앞 계약의 키를 지웁니다. 다음 계약은 모두 새로 계산합니다."""
        self._keys.clear()

    def columns(self, model, name: str) -> tuple[str, ...]:
        """`name` 의 키가 되는 컬럼입니다. 나르지 않는 프로퍼티이거나 계약 표가 없으면 비어 있습니다.

        계약 파일마다 컬럼이 다르고 상품마다 분석 결과가 다를 수 있어, 둘 중 하나가 바뀌면 다시 구합니다.
        """
        policies = model._get_policies()
        if policies is None:
            return ()
        facts = model._runtime_facts().carry_columns
        if policies is not self._policies or facts is not self._facts:
            self._policies, self._facts = policies, facts
            self._columns.clear()
        columns = self._columns.get(name)
        if columns is None:
            columns = self._columns[name] = key_columns(facts.get(name), policies.dtype.names or ())
        return columns

    def carried_names(self, model, names: AbstractSet[str]) -> set[str]:
        """`names` 가운데 키가 앞 계약과 같아 값을 그대로 쓸 프로퍼티입니다. 이번 계약의 키를 기억합니다."""
        carry_names = [name for name in model.uju_spec.carry_across_policies if name in names]
        if not carry_names:
            return set()
        try:
            policy = model.policy
        except Exception:  # 계약 표가 없거나 `policy_id` 가 표를 벗어났습니다. 오류는 계약을 읽는 속성이 냅니다.
            self.forget_keys()
            return set()
        carried = set()
        for name in carry_names:
            columns = self.columns(model, name)
            if not columns:
                self._keys.pop(name, None)
                continue
            key = tuple(_comparable(policy[column]) for column in columns)
            if name in model.__dict__ and self._keys.get(name) == key:
                carried.add(name)
            self._keys[name] = key
        return carried


def _comparable(value: Any) -> Any:
    """계약 필드의 값을 `==` 로 비교할 수 있게 바꿉니다. 배열은 바이트로 바꿉니다."""
    if getattr(value, "shape", ()):
        return value.tobytes()
    return value.item() if hasattr(value, "item") else value
