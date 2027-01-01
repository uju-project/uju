"""상품마다 다른 정의를 한 이름에 두는 `@case(Product.X, …)` 와 `@case.default` 입니다.

메타클래스는 모델 클래스의 본문을 :class:`CaseNamespace` 로 실행해 같은 이름의 `@case` 정의를 :class:`CaseGroup` 에
모으고, 상품에 따라 정의를 고르는 함수(:func:`case_dispatcher`)로 바꿉니다. 분석기는 그 함수의 `_case_group` 에서 정의를
읽습니다. 고르는 규칙은 :func:`select_case` 하나입니다.
"""

from __future__ import annotations

import functools
from collections.abc import Collection, Iterable
from typing import Any, NamedTuple

from .definitions import original_function, with_return_type
from .spec import ModelContractError


def select_case[T](defs: Iterable[tuple[Collection[Any] | None, T]], product: Any) -> T | None:
    """`(상품들, 정의)` 의 목록에서 `product` 가 쓰는 정의를 고릅니다. 없으면 `None` 입니다.

    상품이 없는 항목은 기본 정의이고, `product` 를 적은 정의가 없을 때 씁니다. 여럿이면 상품을 적은 정의는 앞의 것을,
    기본 정의는 뒤의 것을 씁니다.
    """
    fallback = None
    for products, definition in defs:
        if not products:
            fallback = definition
        elif product in products:
            return definition
    return fallback


def case_functions(func: Any) -> list[tuple[tuple[Any, ...] | None, Any]]:
    """메타클래스가 바꾼 함수에서 원래의 정의를 `(상품들, 함수)` 의 목록으로 되돌립니다.

    `@case` 가 아니면 상품은 `None` 입니다.
    """
    group = getattr(func, "_case_group", None)
    if group is not None:
        return [(definition.products, definition.function) for definition in group.defs]
    return [(None, original_function(func))]


class CaseDef(NamedTuple):
    """`@case` 가 감싼 정의 하나입니다."""

    #: 이 정의를 쓰는 상품입니다. `@case.default` 면 비어 있습니다.
    products: tuple[Any, ...]
    #: 데코레이터가 감싼 함수나 프로퍼티입니다.
    obj: Any

    @property
    def function(self) -> Any:
        """본문이 있는 함수입니다. 프로퍼티면 getter 입니다."""
        return self.obj.fget if isinstance(self.obj, property) else self.obj


class CaseGroup:
    """같은 이름의 `@case` 정의들입니다."""

    __slots__ = ("_by_product", "defs", "name")

    def __init__(self, name: str) -> None:
        self.name = name
        self.defs: list[CaseDef] = []
        #: 상품마다 실행할 함수입니다. 부를 때마다 다시 고르지 않으려고 저장합니다.
        self._by_product: dict[Any, Any] = {}

    @property
    def is_property(self) -> bool:
        return isinstance(self.defs[0].obj, property)

    def runnable(self, product):
        """이 상품이 실행할 함수입니다. 상품마다 반환 타입의 모양이 다를 수 있어 고른 정의의 반환 타입을 씁니다."""
        func = self._by_product.get(product)
        if func is None:
            func = self._by_product[product] = with_return_type(self.select(product))
        return func

    def select(self, product):
        """이 상품이 쓰는 정의의 함수입니다. 없으면 `KeyError` 입니다."""
        chosen = select_case(((definition.products, definition.function) for definition in self.defs), product)
        if chosen is None and product is None:
            raise KeyError(
                f"'{self.name}' has a different definition per product, but the product of this instance is not set. "
                "Pass a policy file (uju_spec.product_files decides it) or assign a product to model.product."
            )
        if chosen is None:
            raise KeyError(
                f"'{self.name}' has no definition for product {product!r}. "
                f"Products: {sorted({v for d in self.defs for v in d.products})}"
            )
        return chosen


class _Case:
    """Marks which product a definition belongs to: `@case(Product.X, …)` and `@case.default`.

    It marks membership and is not a condition. The products are the names the model declared with
    `ModelSpec(products=…)`; any hashable value is accepted, and an enum is recommended.

    A name can be defined more than once only with this decorator. A redefinition without it is an error.

    ```python
    @case(Product.TERM)
    def death_benefit(self, t: int) -> float: ...

    @case(Product.UNIVERSAL, Product.VARIABLE)
    def death_benefit(self, t: int) -> float: ...

    @case.default
    def death_benefit(self, t: int) -> float: ...
    ```
    """

    #  함수에 붙인 속성은 타입 검사기가 알지 못합니다. `case.default` 를 알 수 있게 부를 수 있는 객체로 만듭니다.

    __slots__ = ()

    def __call__(self, *products):
        """`@case(Product.X, …)`: the definition for the listed products. Without any product it is an error."""
        if not products:
            raise ModelContractError(
                "@case has no product. Write at least one product, or write the default definition for all products "
                "with `@case.default`"
            )
        for product in products:
            try:
                hash(product)
            except TypeError:
                raise ModelContractError(f"A product name in @case must be hashable: {product!r}") from None

        def decorate(obj):
            return CaseDef(tuple(products), obj)

        return decorate

    @staticmethod
    def default(obj):
        """`@case.default`: the definition for every product. A product with its own definition uses that one."""
        return CaseDef((), obj)

    def __repr__(self) -> str:
        return "uju.case"


#: 상품별 정의를 적는 데코레이터입니다.
case = _Case()


class CaseNamespace(dict):
    """클래스 본문의 네임스페이스입니다. 같은 이름의 `@case` 정의를 덮어쓰지 않고 :class:`CaseGroup` 에 모읍니다."""

    def __setitem__(self, key, value):
        if isinstance(value, CaseDef):
            group = self.get(key)
            if not isinstance(group, CaseGroup):
                group = CaseGroup(key)
            group.defs.append(value)
            super().__setitem__(key, group)
            return
        super().__setitem__(key, value)


def case_dispatcher(group: CaseGroup):
    """실행할 때 `Uju.product` 를 보고 정의를 고르는 함수나 프로퍼티를 만듭니다.

    빌드는 상품을 정해 놓고 정의를 고르지만, 파이썬으로 계산할 때는 계약 파일마다 상품이 다를 수 있습니다.
    """
    if group.is_property:

        def dispatch(self):
            return group.runnable(self.product)(self)
    else:

        def dispatch(self, t):
            return group.runnable(self.product)(self, t)

    functools.update_wrapper(dispatch, group.defs[0].function)
    #  반환 주석은 옮기지 않습니다. 옮기면 메타클래스가 첫 정의의 반환 타입을 모든 상품에 씁니다.
    dispatch.__annotations__ = {key: value for key, value in dispatch.__annotations__.items() if key != "return"}
    dispatch._case_group = group
    return property(dispatch) if group.is_property else dispatch
