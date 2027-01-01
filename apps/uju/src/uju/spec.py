"""모델이 프레임워크에 알리는 선언인 `uju_spec = ModelSpec(…)` 입니다.

    from uju import Uju, ModelSpec

    class Model(Uju):
        uju_spec = ModelSpec(
            calc_origin="months_since_issue",
            calc_end="term_months",
            calc_end_max=12 * sizes.MAX_TERM_YEARS,
            products=Product,
            optional_policy_fields=("bonus_rate",),
            carry_across_policies=("mortality_row",),
        )

선언을 클래스 속성 여러 개가 아니라 객체 하나에 모읍니다. 그래야 모델이 같은 이름의 변수를 만들어도 프레임워크의
선언으로 읽히지 않고, 틀린 선언은 모델을 임포트할 때 오류가 됩니다. 계산 구간과 상품은 모델 안의 이름이므로 `uju.toml`
이 아니라 모델에 적습니다.
"""

from __future__ import annotations

import dataclasses
import functools
import re
import types
from collections.abc import Hashable, Iterable, Mapping
from pathlib import Path
from typing import Any

from .timeaxis import AxisPoint, parse_axis_point, validate_axis_span
from .valueforms import is_positive_int


class ModelContractError(TypeError):
    """모델 클래스가 프레임워크의 규칙을 어겼을 때의 오류입니다.

    프레임워크의 이름을 다시 정의하거나, `ModelSpec` 의 자료형이 틀리거나, `@case` 에 상품이 없을 때처럼 모델을 임포트할
    때 냅니다. 프로그램의 버그인 `TypeError` 와 구별해 CLI 가 한 줄로 출력합니다(`uju.cli.output.EXPECTED_ERRORS`).
    """


#: 모델이 선언을 적는 클래스 속성입니다. 프레임워크의 이름 가운데 모델이 채우는 유일한 속성입니다.
SPEC_ATTRIBUTE = "uju_spec"


def _axis_text(value: object, field: str) -> str:
    """계산 구간의 시작이나 끝을 적은 문자열입니다. 문법은 `uju.timeaxis` 가 정합니다."""
    if not isinstance(value, str):
        raise ModelContractError(
            f"ModelSpec.{field} must be a string: {value!r}\n"
            f'  Write the **name** of a model attribute, not a value (for example {field}="months_since_issue").'
        )
    parse_axis_point(value, context=f"ModelSpec.{field}")
    return value.strip()


def _names(value: object, field: str) -> tuple[str, ...]:
    """이름들을 적은 순서대로, 중복 없이 반환합니다. 문자열 하나를 주면 글자마다 이름이 되므로 받지 않습니다."""
    if isinstance(value, (str, bytes)) or not isinstance(value, Iterable):
        raise ModelContractError(
            f"ModelSpec.{field} must be a tuple of names (strings): {value!r}\n"
            f'  Write even a single name as a tuple (for example {field}=("X",)).'
        )
    names: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item:
            raise ModelContractError(f"Items of ModelSpec.{field} must be non-empty names: {item!r}")
        if item not in names:
            names.append(item)
    return tuple(names)


def _products(value: object) -> tuple[Any, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Iterable):
        raise ModelContractError(
            f"ModelSpec.products must be a collection of product values: {value!r}\n"
            "  Write the enum class itself (products=Product) or a tuple of values."
        )
    products = tuple(value)
    for product in products:
        if not isinstance(product, Hashable):
            raise ModelContractError(
                f"Products in ModelSpec.products must be hashable (`@case` uses them as keys): {product!r}"
            )
    if len(set(products)) != len(products):
        raise ValueError(f"ModelSpec.products lists the same product twice: {list(products)}")
    return products


def _product_files(value: object, products: tuple[Any, ...]) -> dict[str, Any]:
    """계약 파일 이름(확장자를 뺀 대문자)에서 상품을 찾는 사전입니다. 파일 이름은 대소문자를 구별하지 않습니다."""
    if not isinstance(value, Mapping):
        raise ModelContractError(
            f"ModelSpec.product_files must be a dict of file name → product: {value!r}\n"
            '  Use the stem of the policy file as the key (for example product_files={"policies_ul": Product.UL}).'
        )
    if value and not products:
        raise ModelContractError(
            "ModelSpec.product_files requires products as well; the dict values are those products."
        )
    files: dict[str, Any] = {}
    for name, product in value.items():
        if not isinstance(name, str) or not name.strip():
            raise ModelContractError(f"Keys of ModelSpec.product_files must be non-empty file names: {name!r}")
        if product not in products:
            raise ValueError(
                f"Product {product!r} given for {name!r} in ModelSpec.product_files is not in products.\n"
                f"  Available products: {[str(v) for v in products]}"
            )
        key = name.strip().upper()
        if key in files:
            raise ValueError(f"ModelSpec.product_files has two file names that are the same in upper case: {key!r}")
        files[key] = product
    return files


#: `run_column` 에서 run_id 로 바꾸는 부분입니다(`uju.tables.reader.run_column`).
RUN_ID_FIELD = "{id}"


def _run_column(value: object) -> str:
    """전역 표에서 이번 실행의 열 이름을 만드는 문자열입니다. `{id}` 가 한 번 들어 있어야 합니다."""
    if not isinstance(value, str):
        raise ModelContractError(
            f"ModelSpec.run_column must be a string: {value!r}\n"
            f'  Write the column name with {RUN_ID_FIELD} where the run_id goes (for example run_column="run_{{id}}").'
        )
    text = value.strip()
    if text.count(RUN_ID_FIELD) != 1:
        raise ValueError(
            f"ModelSpec.run_column must contain {RUN_ID_FIELD} exactly once: {value!r}\n"
            f'  {RUN_ID_FIELD} is replaced by the run_id; run_column="run_{{id}}" reads the column run_7 for run_id 7.'
        )
    rest = text.replace(RUN_ID_FIELD, "")
    if "{" in rest or "}" in rest or not rest.isprintable():
        raise ValueError(
            f"ModelSpec.run_column must be a plain column name around {RUN_ID_FIELD}: {value!r}\n"
            f"  Braces other than {RUN_ID_FIELD} and control characters cannot be part of the column name."
        )
    return text


def _calc_end_max(value: object) -> int | None:
    if value is None:
        return None
    if not is_positive_int(value):
        raise ModelContractError(
            f"ModelSpec.calc_end_max must be an integer of 1 or above: {value!r}\n"
            "  It is a time axis length no policy exceeds (for example calc_end_max=12 * sizes.MAX_TERM_YEARS)."
        )
    return int(value)


@dataclasses.dataclass(frozen=True, kw_only=True)
class ModelSpec:
    """What a model declares to the framework. Assign it to `uju_spec` in the model class.

    It is immutable and takes keyword arguments only. The types are checked when it is created, and
    collections are stored as tuples. A wrong declaration stops with `TypeError` (type) or `ValueError`
    (syntax, duplicates) when the model is imported. A field you leave out means the model has no such
    declaration.

    Attributes:
        calc_origin: Where the computation starts on the time axis of this model, as the name of a model
            property: `<name>`, `<name> + <int>`, `<name> - <int>` or `<int>`. Default: `""`, the axis starts
            at the valuation date (0).
        calc_end: Where the computation ends (exclusive), in the same syntax. Default: `""`, the end of the
            time array.
        calc_end_max: Upper bound of the computation end for every policy, which is the length of the time
            array. Default: `None`, the length is `[run] projection_months`.
        products: Product names. `@case` selects definitions by them and `[build] products` chooses among
            them. An enum class or a collection of hashable values. Default: `()`, a model without products.
        product_files: Policy file name (stem) to the product of that file. Keys are case-insensitive.
            Default: `{}`, the product is the one the runner built for.
        optional_policy_fields: Names of policy fields the data may not have, read with
            `self.policy_field(…, default=)`. A missing field listed here is reported as `[info]` only.
        carry_across_policies: Names of attributes whose value the Python calculation keeps across policies
            while its key stays the same. The engine computes every policy again and gives the same values.
            Default: `()`, every policy is computed again.
        outputs: Names of the time methods a run can record. One engine artifact computes all of them, so
            choosing recorded variables among them does not compile again. Default: `()`, the build
            computes only the chosen names.
        run_column: The name of the column of this run in the table `global_value` reads, with `{id}` where
            the run_id goes. It must contain `{id}` exactly once. Column names are case-insensitive, so the
            default also reads an upper-case header. Default: `"run_{id}"`, the column `run_7` for run_id 7.
    """

    calc_origin: str = ""
    calc_end: str = ""
    calc_end_max: int | None = None
    products: Iterable[Any] = ()
    product_files: Mapping[str, Any] = dataclasses.field(default_factory=dict, hash=False)
    optional_policy_fields: Iterable[str] = ()
    carry_across_policies: Iterable[str] = ()
    #: 목록에 없는 이름을 기록하면 그 이름을 더한 빌드를 새로 만듭니다(`uju.cli.target.find_build`).
    outputs: Iterable[str] = ()
    run_column: str = "run_{id}"

    def __post_init__(self) -> None:
        products = _products(self.products)
        checked = {
            "calc_origin": _axis_text(self.calc_origin, "calc_origin"),
            "calc_end": _axis_text(self.calc_end, "calc_end"),
            "calc_end_max": _calc_end_max(self.calc_end_max),
            "products": products,
            "product_files": types.MappingProxyType(_product_files(self.product_files, products)),
            "optional_policy_fields": _names(self.optional_policy_fields, "optional_policy_fields"),
            "carry_across_policies": _names(self.carry_across_policies, "carry_across_policies"),
            "outputs": _names(self.outputs, "outputs"),
            "run_column": _run_column(self.run_column),
        }
        for name, value in checked.items():
            object.__setattr__(self, name, value)
        validate_axis_span(self.origin_point, self.end_point)

    @functools.cached_property
    def origin_point(self) -> AxisPoint | None:
        """The point parsed from `calc_origin`, or `None` when it is not set."""
        return parse_axis_point(self.calc_origin, context="ModelSpec.calc_origin")

    @functools.cached_property
    def end_point(self) -> AxisPoint | None:
        """The point parsed from `calc_end`, or `None` when it is not set."""
        return parse_axis_point(self.calc_end, context="ModelSpec.calc_end")


_EMPTY = ModelSpec()


def model_spec(model_cls: type) -> ModelSpec:
    """모델 클래스의 선언입니다. 적지 않았으면 빈 `ModelSpec()` 입니다."""
    spec = getattr(model_cls, SPEC_ATTRIBUTE, _EMPTY)
    if not isinstance(spec, ModelSpec):
        raise ModelContractError(
            f"{getattr(model_cls, '__name__', model_cls)}.{SPEC_ATTRIBUTE} must be a ModelSpec instance: {spec!r}"
        )
    return spec


def product_stem(name: str) -> str:
    """상품 이름을 파일, 폴더, 식별자에 쓸 이름으로 바꿉니다.

    소문자로 바꾸고 식별자에 쓸 수 없는 글자는 `_` 로 바꿉니다. 그래서 `--products UL` 과 `--products ul` 은 같은 빌드를
    씁니다. 모델이 정한 상품 값은 대문자일 수 있어 파일 이름에 그대로 쓰지 않습니다.
    """
    stem = re.sub(r"[^0-9A-Za-z_]+", "_", str(name).strip()).strip("_").lower()
    if not stem:
        raise ValueError(f"Cannot make a usable ID from the product name: {name!r}")
    return stem


def resolve_product(model_cls: type, name: str) -> Any:
    """사용자가 적은 이름에 맞는 모델의 상품 값을 찾습니다. 대소문자는 구별하지 않습니다."""
    products = model_spec(model_cls).products
    if not products:
        raise ValueError(f"'{model_cls.__name__}' declares no products (uju_spec = ModelSpec(products=…)).")
    wanted = str(name).strip().upper()
    for product in products:
        if wanted in (str(product).upper(), str(getattr(product, "name", "")).upper()):
            return product
    raise ValueError(
        f"'{name}' is not a product of '{model_cls.__name__}'.\n  Available products: {[str(v) for v in products]}"
    )


def file_product_key(path: str | Path) -> str:
    """계약 파일의 경로를 `ModelSpec.product_files` 의 키로 바꿉니다."""
    return Path(path).stem.strip().upper()


def product_of_file(model_cls: type, path: str | Path) -> Any:
    """계약 파일의 상품입니다. `product_files` 를 적지 않은 모델이면 `None` 입니다.

    `product_files` 에 없는 파일은 `ValueError` 입니다. 다른 상품의 프로그램으로 계산하지 않기 위해서입니다.
    """
    files = model_spec(model_cls).product_files
    if not files:
        return None
    key = file_product_key(path)
    try:
        return files[key]
    except KeyError:
        raise ValueError(
            f"The product of policy file {Path(path).name} is unknown; uju_spec.product_files of "
            f"'{model_cls.__name__}' has no {key!r}.\n"
            "  Add the product of that file to the model's product_files dict."
        ) from None
