"""분석 결과를 담는 자료형입니다.

이 모듈은 다른 분석 모듈을 임포트하지 않습니다. 실행 전 점검처럼 결과만 읽는 쪽이 분석기 전체를 불러오지 않게 합니다.
"""

from __future__ import annotations

import ast
import dataclasses
import functools
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from enum import Enum
from typing import Annotated, Any, NamedTuple, get_args, get_origin

from ..definitions import DefinitionKind
from ..policyfields import split_array_column
from ..schema import Record, is_array_type
from ..sourcetree import parse_source
from ..timeaxis import Direction

#: 기본값이 `float('nan')` 인 읽기입니다. 필드가 없으면 이 읽기를 한 계약은 실패합니다.
NAN_DEFAULT = "float('nan')"
#: 기본값을 주지 않은 읽기입니다. `self.policy['X']` 도 여기에 듭니다. 필드가 없으면 계약이 실패합니다.
NO_DEFAULT = ""

#: :func:`missing_field_class` 의 결과입니다.
FAILS_WHEN_READ = "fails"
USES_DEFAULT = "default"
DEFAULT_UNKNOWN = "unknown"


class ReturnKind(Enum):
    """정의가 반환하는 값의 종류입니다."""

    UNKNOWN = 0
    SCALAR = 1
    NDARRAY = 2
    RECORD = 3


# =============================================================================
# 속성 하나의 분석 결과
# =============================================================================


@dataclasses.dataclass(frozen=True)
class FieldReads:
    """소스 하나가 읽는 계약 필드입니다."""

    #: 문자열 리터럴로 적은 필드 이름입니다.
    names: frozenset[str] = frozenset()
    #: 실행 중에 만드는 이름의 리터럴 앞부분입니다. `f"FUND_{i}"` 는 `FUND_` 입니다.
    prefixes: frozenset[str] = frozenset()
    #: 이름을 전혀 알 수 없는 읽기가 있는지입니다.
    opaque: bool = False
    #: 필드 이름을 함수의 인자로 받는 읽기가 있는지입니다. 이름은 그 함수를 호출하는 곳에 있습니다.
    parameterized: bool = False
    #: 필드마다 기본값의 종류(`text` 나 `number`)입니다. 두 종류로 읽는 필드는 넣지 않습니다.
    kinds: Mapping[str, str] = dataclasses.field(default_factory=dict)
    #: 필드마다 기본값의 표기입니다. 리터럴이면 `repr`, 다른 식이면 소스이고, :data:`NAN_DEFAULT` 와 :data:`NO_DEFAULT`
    #: 도 있습니다.
    defaults: Mapping[str, tuple[str, ...]] = dataclasses.field(default_factory=dict)

    @classmethod
    def union(cls, reads: Collection[FieldReads]) -> FieldReads:
        return cls(
            names=frozenset().union(*(item.names for item in reads)),
            prefixes=frozenset().union(*(item.prefixes for item in reads)),
            opaque=any(item.opaque for item in reads),
            parameterized=any(item.parameterized for item in reads),
            kinds=merge_kinds(item.kinds for item in reads),
            defaults=merge_defaults(item.defaults for item in reads),
        )


class TableRead(NamedTuple):
    """`self.table_lookup("이름", …)` 처럼 리터럴 이름으로 표를 읽는 호출 하나입니다."""

    method: str
    #: 소스에 적은 표 이름입니다. 파일을 찾을 때는 대소문자를 구별하지 않습니다.
    table: str
    #: 표 이름 뒤에 준 키의 수입니다. 키로 찾는 메서드가 아니거나 `*keys` 로 넘기면 `None` 입니다.
    keys: int | None = None
    #: 리터럴로 적은 컬럼 이름입니다.
    column: str | None = None
    #: 조건에 따라 실행되지 않을 수 있는 호출인지입니다. 거짓이면 표가 없을 때 모든 계약이 실패합니다.
    guarded: bool = False


class IndexedRead(NamedTuple):
    """시간 메서드를 `t` 가 아닌 시점에서 읽는 호출입니다."""

    target: str
    #: 시점 식의 소스입니다.
    index: str
    #: `시점 - t` 의 최솟값과 최댓값입니다. 모르면 무한대입니다.
    low: float
    high: float


@dataclasses.dataclass
class AttributeInfo:
    """모델 속성 하나의 분석 결과입니다."""

    name: str
    kind: DefinitionKind
    return_kind: ReturnKind
    full_code: str
    module: str
    class_name: str
    start_line: int
    return_type: Any
    #: 정의가 속한 상품들입니다. 모든 상품의 정의이면 `None` 입니다.
    products: tuple | None = None

    #: 같은 시점에서 읽는 속성입니다. 프로퍼티와 `self.X(t)` 가 여기에 듭니다.
    dependencies: list[str] = dataclasses.field(default_factory=list)
    #: 다른 시점에서 읽거나 시점을 알 수 없는 속성입니다.
    weak_dependencies: list[str] = dataclasses.field(default_factory=list)
    #: `t` 보다 뒤일 수 있는 시점에서 읽는 속성입니다.
    future_dependencies: list[str] = dataclasses.field(default_factory=list)
    #: `t` 보다 앞일 수 있는 시점에서 읽는 속성입니다.
    past_dependencies: list[str] = dataclasses.field(default_factory=list)
    #: `X(int(self.K))` 처럼 `t` 와 같을 수도 있는 시점에서 읽는 호출입니다. 같은 시점 안에서 속성을 계산하는 순서를
    #: 정할 때 씁니다.
    same_step_reads: list[IndexedRead] = dataclasses.field(default_factory=list)
    #: 자기 자신의 앞 시점을 읽습니다. 앞 시점부터만 계산할 수 있습니다.
    requires_forward: bool = False
    #: 자기 자신의 앞 시점과 뒤 시점을 모두 읽습니다. 계산할 수 없습니다.
    time_ref_conflict: bool = False
    #: 계산하는 방향입니다. 거꾸로 계산하는 속성을 같은 시점에서 읽으면 함께 거꾸로 계산합니다.
    time_direction: Direction = Direction.NONE

    #: `self.X(…)` 로 부르는 프레임워크 메서드입니다.
    uju_method_calls: list[str] = dataclasses.field(default_factory=list)
    #: `self.X` 로 읽는 프레임워크 프로퍼티입니다.
    uju_property_reads: list[str] = dataclasses.field(default_factory=list)
    #: 실행 중에 프레임워크가 바꾸는 상태 가운데 이 정의가 읽는 것입니다(`modelclasses.STATE_ATTRIBUTES`).
    state_reads: frozenset[str] = frozenset()
    policy_fields: FieldReads = FieldReads()
    table_reads: tuple[TableRead, ...] = ()
    #: 계약을 직접 읽거나, 계약을 읽는 속성에 의존합니다.
    is_policy_dependent: bool = False
    #: 시나리오 번호를 직접 읽거나, 그런 속성에 의존합니다.
    is_scenario_dependent: bool = False

    #: 반환값을 만드는 호출의 문제입니다(`returnslots.return_slot_calls`). 줄 번호는 소스 파일의 것입니다.
    return_slot_calls: list[tuple[int, str]] = dataclasses.field(default_factory=list)
    #: `return` 문의 식에 쓴 Record 변수와 줄입니다(`returnslots.operated_return_slots`).
    operated_return_slots: list[tuple[str, int]] = dataclasses.field(default_factory=list)
    #: 부를 수 없는 이름을 부른 줄, 종류, 이름입니다(`uju.analysis.wrongcalls`).
    wrong_calls: list[tuple[int, str, str]] = dataclasses.field(default_factory=list)

    def tree(self) -> ast.Module:
        """정의의 소스를 파싱합니다. 상품을 고르지 않은 분석에서는 상품마다의 정의가 차례로 들어 있습니다."""
        return parse_source(self.full_code)


# =============================================================================
# 여러 속성이 읽는 계약 필드
# =============================================================================


def _sorted_readers(readers: Mapping[str, set[str]]) -> dict[str, tuple[str, ...]]:
    return {name: tuple(sorted(found)) for name, found in sorted(readers.items())}


def merge_defaults(items: Iterable[Mapping[str, Collection[str]]]) -> dict[str, tuple[str, ...]]:
    """필드마다 기본값의 표기를 모두 모읍니다."""
    merged: defaultdict[str, set[str]] = defaultdict(set)
    for defaults in items:
        for field, labels in defaults.items():
            merged[field].update(labels)
    return _sorted_readers(merged)


def merge_kinds(items: Iterable[Mapping[str, str]]) -> dict[str, str]:
    """필드마다 기본값의 종류를 합칩니다. 서로 다른 종류로 읽는 필드는 뺍니다."""
    merged: defaultdict[str, set[str]] = defaultdict(set)
    for kinds in items:
        for field, kind in kinds.items():
            merged[field].add(kind)
    return {field: min(kinds) for field, kinds in sorted(merged.items()) if len(kinds) == 1}


def missing_field_class(labels: Collection[str]) -> str:
    """필드가 계약 파일에 없을 때 그 필드를 읽으면 어떻게 되는지 기본값의 표기로 정합니다.

    기본값이 없는 읽기가 하나라도 있으면 실패합니다. 표기가 없는 필드는 다른 함수를 거쳐 읽어 기본값을 모르는
    필드입니다.
    """
    if not labels:
        return DEFAULT_UNKNOWN
    return USES_DEFAULT if {NAN_DEFAULT, NO_DEFAULT}.isdisjoint(labels) else FAILS_WHEN_READ


@dataclasses.dataclass(frozen=True)
class PolicyFieldReads:
    """기록할 변수를 계산하는 동안 읽는 계약 필드와, 그 필드를 읽는 속성입니다."""

    fields: dict[str, tuple[str, ...]]
    #: 이름의 앞부분만 아는 읽기입니다.
    prefixes: dict[str, tuple[str, ...]]
    #: 이름을 전혀 모르는 읽기가 있는 속성입니다.
    opaque: tuple[str, ...]
    kinds: dict[str, str] = dataclasses.field(default_factory=dict)
    defaults: dict[str, tuple[str, ...]] = dataclasses.field(default_factory=dict)

    @property
    def unknown(self) -> tuple[str, ...]:
        """필드 이름을 다 알 수 없는 속성입니다. 앞부분만 아는 속성도 포함합니다."""
        return tuple(sorted({*self.opaque, *(name for readers in self.prefixes.values() for name in readers)}))

    @classmethod
    def merge(cls, reads: Collection[PolicyFieldReads]) -> PolicyFieldReads:
        fields: defaultdict[str, set[str]] = defaultdict(set)
        prefixes: defaultdict[str, set[str]] = defaultdict(set)
        for item in reads:
            for merged, found in ((fields, item.fields), (prefixes, item.prefixes)):
                for name, readers in found.items():
                    merged[name].update(readers)
        return cls(
            _sorted_readers(fields),
            _sorted_readers(prefixes),
            tuple(sorted({name for item in reads for name in item.opaque})),
            merge_kinds(item.kinds for item in reads),
            merge_defaults(item.defaults for item in reads),
        )


@dataclasses.dataclass(frozen=True)
class PolicyFields:
    """빌드가 읽는 계약 필드입니다. 빌드가 만든 `main.py` 에 적어 두고, 실행하기 전에 계약 파일과 비교합니다."""

    #: 상품마다 필드와 그 필드를 읽는 속성입니다. 상품이 없는 모델에서는 상품이 빈 문자열입니다.
    reads: dict[str, dict[str, tuple[str, ...]]]
    #: 없어도 된다고 모델이 선언한 필드입니다(`uju_spec.optional_policy_fields`).
    optional: tuple[str, ...] = ()
    prefixes: dict[str, tuple[str, ...]] = dataclasses.field(default_factory=dict)
    #: 필드 이름을 다 알 수 없는 속성입니다.
    unknown: tuple[str, ...] = ()
    kinds: dict[str, str] = dataclasses.field(default_factory=dict)
    defaults: dict[str, tuple[str, ...]] = dataclasses.field(default_factory=dict)

    @classmethod
    def of(cls, reads: Mapping[str, PolicyFieldReads], optional: Iterable[str]) -> PolicyFields:
        """상품마다의 읽기를 합칩니다."""
        merged = PolicyFieldReads.merge(reads.values())
        return cls(
            {product: item.fields for product, item in reads.items()},
            tuple(optional),
            merged.prefixes,
            merged.unknown,
            merged.kinds,
            merged.defaults,
        )

    def required(self, product: str) -> tuple[str, ...]:
        """상품 하나를 계산하는 데 꼭 있어야 하는 필드입니다."""
        return tuple(name for name in self.reads[product] if name not in self.optional)

    def readers_of(self, field: str) -> tuple[str, ...]:
        """필드를 읽는 속성입니다. 배열 필드이면 원소를 읽는 속성도 포함합니다."""
        wanted = field.casefold()
        found = {
            reader
            for fields in self.reads.values()
            for name, readers in fields.items()
            if wanted in (name.casefold(), split_array_column(name)[0].casefold())
            for reader in readers
        }
        return tuple(sorted(found))

    def reads_column(self, column: str) -> bool:
        """모델이 계약 파일의 컬럼을 읽는지 봅니다."""
        names = {column.casefold(), split_array_column(column)[0].casefold()}
        return not names.isdisjoint(self._read_names) or column.casefold().startswith(self._read_prefixes)

    @functools.cached_property
    def _read_names(self) -> frozenset[str]:
        names = [*self.optional, *(name for fields in self.reads.values() for name in fields)]
        return frozenset(part.casefold() for name in names for part in (name, split_array_column(name)[0]))

    @functools.cached_property
    def _read_prefixes(self) -> tuple[str, ...]:
        return tuple(prefix.casefold() for prefix in self.prefixes if prefix)


# =============================================================================
# 여러 속성이 읽는 표
# =============================================================================


class TableReadSite(NamedTuple):
    """속성 하나가 표를 읽는 방식입니다. 필드의 뜻은 :class:`TableRead` 와 같습니다."""

    reader: str
    method: str
    keys: int | None = None
    column: str | None = None
    guarded: bool = False


@dataclasses.dataclass(frozen=True)
class TableReads:
    """기록할 변수를 계산하는 동안 리터럴 이름으로 읽는 표입니다.

    빌드가 만든 `main.py` 에 적어 두고, 실행하기 전에 표 파일과 비교합니다.
    """

    tables: dict[str, tuple[TableReadSite, ...]]

    @classmethod
    def of(cls, reads: Iterable[tuple[str, TableReadSite]]) -> TableReads:
        """`(표 이름, 읽는 방식)` 을 표마다 모으고 같은 것은 하나만 남깁니다."""
        tables: defaultdict[str, set[TableReadSite]] = defaultdict(set)
        for table, site in reads:
            tables[table].add(site)
        return cls({table: tuple(sorted(sites, key=_site_order)) for table, sites in sorted(tables.items())})

    @classmethod
    def merge(cls, reads: Collection[TableReads]) -> TableReads:
        return cls.of((table, site) for item in reads for table, sites in item.tables.items() for site in sites)

    def as_literal(self) -> dict[str, list[tuple]]:
        """`main.py` 에 적을 리터럴입니다. :meth:`from_literal` 로 다시 읽습니다."""
        return {table: [tuple(site) for site in sites] for table, sites in self.tables.items()}

    @classmethod
    def from_literal(cls, literal: Mapping[str, Collection[tuple]]) -> TableReads:
        return cls.of((table, TableReadSite(*site)) for table, sites in literal.items() for site in sites)


def _site_order(site: TableReadSite) -> tuple:
    return site.reader, site.method, -1 if site.keys is None else site.keys, site.column or "", site.guarded


# =============================================================================
# 시점과 계산 순서
# =============================================================================


class SameStepRead(NamedTuple):
    """시간 메서드가 `t` 와 같을 수 있는 시점에서 다른 시간 메서드를 읽는 호출입니다.

    필드의 뜻은 :class:`IndexedRead` 와 같습니다.
    """

    reader: str
    target: str
    index: str
    low: float
    high: float
    #: `target` 을 먼저 계산하도록 순서를 정했는지입니다. 거짓이면 두 메서드가 서로를 기다려 순서를 정할 수 없습니다.
    ordered: bool


def classify_return_kind(return_type: Any) -> ReturnKind:
    """반환 타입 주석의 종류입니다. 지원하지 않는 타입이면 `UNKNOWN` 입니다."""
    if return_type in (int, float, bool, str, bytes):
        return ReturnKind.SCALAR
    if get_origin(return_type) is Annotated and is_array_type(get_args(return_type)[0]):
        return ReturnKind.NDARRAY
    if isinstance(return_type, type) and issubclass(return_type, Record):
        return ReturnKind.RECORD
    return ReturnKind.UNKNOWN
