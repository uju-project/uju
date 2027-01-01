"""모델이 읽는 계약 필드가 계약 파일에 있는지, 자료형이 모델의 읽기와 맞는지 판정합니다.

맞지 않아도 실행을 막지 않습니다. 없는 필드를 읽는 계약은 기본값으로 계산하고, 기본값이 없으면 그 계약만
실패합니다(`uju.policyfields.policy_value`). `if` 안에서만 읽는 필드는 조건이 거짓인 계약에는 필요하지 않습니다.
문자 컬럼과 수 컬럼이 섞인 배열 필드만은 그 파일을 읽을 때 실행이 중단되므로(`uju.policyfields.PolicyFileError`)
먼저 알립니다.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path

import pyarrow as pa
from pyarrow import compute, parquet

from uju.analysis.info import (
    DEFAULT_UNKNOWN,
    FAILS_WHEN_READ,
    USES_DEFAULT,
    PolicyFields,
    missing_field_class,
)
from uju.plural import counted, listed
from uju.policyfields import has_policy_field, record_field_names, split_array_column

#: float64 는 절댓값이 이 수 이하인 정수를 모두 정확히 표현합니다.
_FLOAT64_EXACT_INTEGER = 2**53

#: 없는 필드를 읽은 결과마다 메시지에 적을 설명입니다.
_CONSEQUENCES = {
    FAILS_WHEN_READ: (
        "a read without a default (default=float('nan') or omitted) leaves a policy that actually reads the field as "
        "failed"
    ),
    USES_DEFAULT: "a policy that reads the field is computed with the default at the place of the read",
    DEFAULT_UNKNOWN: (
        "the reads go through a shim or an expression, so the default is not known statically: a policy that reads "
        "the field is computed with the default of that read, or is left as failed when the read has none"
    ),
}


@dataclass(frozen=True)
class MissingFields:
    """계약 파일 하나에 없는 필드 가운데 읽은 결과가 같은 것들입니다."""

    #: 비교한 상품입니다. 상품을 쓰지 않는 모델이면 빈 문자열입니다.
    product: str
    #: 읽은 결과입니다(:func:`uju.analysis.info.missing_field_class`).
    outcome: str
    names: tuple[str, ...]
    message: str


@dataclass(frozen=True)
class KindMismatch:
    """컬럼의 자료형이 모델이 적은 기본값의 종류와 다른 필드입니다."""

    name: str
    #: 컬럼의 자료형입니다.
    dtype: str
    #: 기본값의 종류(`number` 또는 `text`)입니다.
    kind: str


@dataclass(frozen=True)
class MixedField:
    """문자 컬럼과 수 컬럼이 함께 있는 배열 필드입니다. 이 파일을 읽을 때 실행이 중단됩니다."""

    name: str
    #: 값이 있는 컬럼마다의 자료형입니다.
    columns: dict[str, str]
    message: str


@dataclass(frozen=True)
class NumericNote:
    """컬럼의 자료형과 상관없이 수를 float64 로 계산해서 생기는 일입니다."""

    #: 필드 이름마다 컬럼의 자료형입니다.
    fields: dict[str, str]
    message: str
    #: 정밀도를 잃는 정수이면 절댓값의 최댓값입니다. 잃지 않으면 `None` 입니다.
    max_abs: int | None = None


@dataclass(frozen=True)
class PolicyFileCheck:
    """계약 파일 하나를 모델이 읽는 필드와 비교한 결과입니다."""

    #: 필요한 필드가 모두 있는 상품들입니다. 계약 파일은 상품마다 따로 만들므로, 하나라도 있으면 맞는 파일입니다.
    fitting: tuple[str, ...]
    #: 어느 상품에도 맞지 않을 때 없는 필드입니다. 없는 필드가 가장 적은 상품을 기준으로 적습니다.
    missing: tuple[MissingFields, ...]
    #: 모델이 없을 수 있다고 선언한 필드(`uju_spec.optional_policy_fields`) 가운데 없는 것들입니다.
    absent_optional: tuple[str, ...]
    mismatches: tuple[KindMismatch, ...]
    numeric_notes: tuple[NumericNote, ...]
    mixed: tuple[MixedField, ...]


def check_policy_file(path: Path, fields: PolicyFields) -> PolicyFileCheck:
    """계약 파일의 컬럼을 상품마다 모델이 읽는 필드와 비교합니다. 이름은 계약을 읽을 때와 같은 규칙으로 찾습니다."""
    schema = parquet.read_schema(path)
    columns = record_field_names(schema.names)
    lost = {
        product: tuple(name for name in fields.required(product) if not has_policy_field(columns, name))
        for product in sorted(fields.reads)
    }
    fitting = tuple(product for product, names in lost.items() if not names)
    missing: tuple[MissingFields, ...] = ()
    if lost and not fitting:
        nearest = min(lost, key=lambda product: len(lost[product]))
        missing = tuple(_missing_fields(path.name, nearest, lost[nearest], fields, len(columns)))
    return PolicyFileCheck(
        fitting,
        missing,
        tuple(name for name in fields.optional if not has_policy_field(columns, name)),
        tuple(kind_mismatches(schema, fields.kinds)),
        tuple(numeric_notes(path, schema, fields)),
        tuple(mixed_fields(path, schema)),
    )


def _missing_fields(
    file: str, product: str, names: Collection[str], fields: PolicyFields, column_count: int
) -> Iterator[MissingFields]:
    """없는 필드를 읽은 결과(실패, 기본값, 모름)로 나눕니다."""
    basis = f" (based on the closest product {product})" if product else ""
    for outcome, consequence in _CONSEQUENCES.items():
        group = tuple(name for name in names if missing_field_class(fields.defaults.get(name, ())) == outcome)
        if not group:
            continue
        shown = []
        for name in group:
            default = f"default {', '.join(fields.defaults[name])}, " if outcome == USES_DEFAULT else ""
            shown.append(f"{name} ({default}read by: {listed(fields.reads[product][name])})")
        yield MissingFields(
            product,
            outcome,
            group,
            f"{counted(len(group), 'field is', 'fields are')} not in policy file {file}{basis}: {', '.join(shown)}; "
            f"{consequence} ({counted(column_count, 'column')} in the file).",
        )


# =============================================================================
# 자료형
# =============================================================================
def _value_type(dtype: pa.DataType) -> pa.DataType:
    """값의 자료형입니다. 사전으로 부호화한 컬럼은 사전에 든 값의 자료형을 봅니다."""
    return dtype.value_type if pa.types.is_dictionary(dtype) else dtype


def _is_text(dtype: pa.DataType) -> bool:
    return pa.types.is_string(dtype) or pa.types.is_large_string(dtype)


def _is_number(dtype: pa.DataType) -> bool:
    return pa.types.is_integer(dtype) or pa.types.is_floating(dtype) or pa.types.is_decimal(dtype)


def mixed_fields(path: Path, schema: pa.Schema) -> Iterator[MixedField]:
    """문자 컬럼과 수 컬럼을 함께 가진 배열 필드들입니다. 계약 파일을 읽는 쪽(`uju.policyfields`)이 거절하는 필드입니다.

    값이 하나도 없는 컬럼은 읽는 쪽이 자료형을 묻지 않으므로 세지 않습니다. 스키마로는 알 수 없어, 스키마에서 섞인
    필드의 컬럼만 값을 읽습니다.
    """
    columns: dict[str, dict[str, pa.DataType]] = {}
    for column in schema:
        field, index = split_array_column(column.name)
        dtype = _value_type(column.type)
        if index and (_is_text(dtype) or _is_number(dtype) or pa.types.is_boolean(dtype)):
            columns.setdefault(field, {})[column.name] = dtype
    for field, types in sorted(columns.items()):
        if len({_is_text(dtype) for dtype in types.values()}) < 2:
            continue
        held = {name: dtype for name, dtype in types.items() if _has_values(path, name)}
        if len({_is_text(dtype) for dtype in held.values()}) < 2:
            continue
        shown = ", ".join(f"{name} ({'text' if _is_text(dtype) else 'number'})" for name, dtype in held.items())
        yield MixedField(
            field,
            {name: str(dtype) for name, dtype in held.items()},
            f"Field {field} of policy file {path.name} has text columns and number columns: {shown}. The run stops "
            "when it reads this file; store the columns of one field all as numbers or all as text.",
        )


def _has_values(path: Path, column: str) -> bool:
    """컬럼에 빈 값(null 이나 NaN)이 아닌 값이 있는지입니다."""
    return bool(parquet.read_table(path, columns=[column]).column(0).to_pandas().notna().any())


def kind_mismatches(schema: pa.Schema, kinds: Mapping[str, str]) -> Iterator[KindMismatch]:
    """모델은 수로 읽는데 컬럼은 문자열이거나, 모델은 문자열로 읽는데 컬럼은 수인 필드들입니다.

    문자열 `"100.0"` 은 수로 바꿀 수 있지만 `"1,000.0"` 은 바꿀 수 없어 그 계약이 실패합니다. 배열 필드는 첫 컬럼의
    자료형으로 판정합니다.
    """
    types: dict[str, pa.DataType] = {}
    for column in schema:
        for name in (column.name, split_array_column(column.name)[0]):
            types.setdefault(name.casefold(), _value_type(column.type))
    for name, kind in sorted(kinds.items()):
        dtype = types.get(name.casefold(), types.get(split_array_column(name)[0].casefold()))
        if dtype is None:
            continue
        if kind == "number" and _is_text(dtype):
            yield KindMismatch(name, "string", kind)
        elif kind == "text" and _is_number(dtype):
            yield KindMismatch(name, str(dtype), kind)


def numeric_notes(path: Path, schema: pa.Schema, fields: PolicyFields) -> Iterator[NumericNote]:
    """모델이 읽는 수 가운데 float64 로 계산하면 값이나 뜻이 달라지는 필드들입니다.

    2^53 을 넘는 정수는 끝자리가 달라집니다. 참거짓과 폭이 좁은 정수와 실수는 자기 자료형의 연산 규칙을 따르지 않습니다.
    참 + 참은 2 이고, 좁은 정수가 넘쳐도 작은 수로 돌아가지 않습니다.
    """
    types = {column.name: _value_type(column.type) for column in schema if fields.reads_column(column.name)}
    # decimal 도 float64 로 읽습니다.
    integers = [
        name
        for name, dtype in types.items()
        if pa.types.is_int64(dtype) or pa.types.is_uint64(dtype) or pa.types.is_decimal(dtype)
    ]
    largest: dict[str, tuple[int, str]] = {}
    for name, value in _largest_magnitudes(path, integers).items():
        field = split_array_column(name)[0]
        largest[field] = max(largest.get(field, (0, "")), (value, str(types[name])))
    for field, (value, dtype) in sorted(largest.items()):
        if value > _FLOAT64_EXACT_INTEGER:
            yield NumericNote(
                {field: dtype},
                f"Field {field} ({dtype}) of policy file {path.name} has values beyond the range float64 represents "
                f"exactly (2^53) (largest |value| {value}). uju computes numeric policy fields as float64, so using "
                "this field in a computation changes the last digits. If it is an identifier such as a policy number, "
                "store it as a string field.",
                value,
            )
    narrow = {
        split_array_column(name)[0]: str(dtype)
        for name, dtype in sorted(types.items())
        if pa.types.is_boolean(dtype)
        or pa.types.is_uint64(dtype)
        or ((pa.types.is_integer(dtype) or pa.types.is_floating(dtype)) and dtype.bit_width < 64)
    }
    if narrow:
        shown = ", ".join(f"{name}({dtype})" for name, dtype in narrow.items())
        yield NumericNote(
            narrow,
            f"{len(narrow)} numeric fields of policy file {path.name} are not float64 or int64: {shown}. uju computes "
            "numeric policy fields as float64 (True + True = 2, and narrow integers do not wrap).",
        )


def _largest_magnitudes(path: Path, columns: Iterable[str]) -> dict[str, int]:
    """정수 컬럼마다 절댓값의 최댓값입니다. parquet 의 행 그룹 통계를 읽고, 통계가 없는 컬럼은 값을 읽습니다."""
    metadata = parquet.read_metadata(path)
    positions = {metadata.schema.column(index).path: index for index in range(metadata.num_columns)}
    groups = [metadata.row_group(index) for index in range(metadata.num_row_groups)]
    found: dict[str, int] = {}
    for column in columns:
        statistics = [group.column(positions[column]).statistics for group in groups]
        if all(one is not None and one.has_min_max for one in statistics):
            ends = [value for one in statistics for value in (one.min, one.max)]
        else:
            values = compute.min_max(parquet.read_table(path, columns=[column]).column(0))
            ends = [values["min"].as_py() or 0, values["max"].as_py() or 0]
        # decimal 의 끝값은 `Decimal` 입니다. 소수부는 2^53 과 견주는 데 쓰이지 않습니다.
        found[column] = max((int(abs(value)) for value in ends if value is not None), default=0)
    return found
