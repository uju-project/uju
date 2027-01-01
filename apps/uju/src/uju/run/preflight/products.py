"""계약 파일 이름으로 정한 상품이 빌드에 있는지 판정합니다."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from uju.spec import file_product_key


@dataclass
class ProductFileCheck:
    """계약 파일들을 상품으로 나눈 결과입니다.

    상품은 모델의 `uju_spec.product_files` 가 계약 파일 이름으로 정합니다. 빌드에 없는 상품의 파일과 목록에 없는 이름의
    파일은 실행에서 파일 전체가 실패합니다.
    """

    #: 빌드에 있는 상품 → 그 상품의 계약 파일 이름들.
    matched: dict[str, list[str]] = field(default_factory=dict)
    #: 빌드에 없는 상품 → 그 상품의 계약 파일 이름들.
    missing: dict[str, list[str]] = field(default_factory=dict)
    #: `product_files` 에 없는 계약 파일 이름들.
    unknown: list[str] = field(default_factory=list)


def check_product_files(
    files: Collection[Path], product_files: Mapping[str, str], build_products: Collection[str]
) -> ProductFileCheck:
    """계약 파일마다 상품을 찾아 빌드에 있는 상품과 비교합니다. 상품 이름은 대소문자를 가리지 않습니다."""
    built = {product.upper(): product for product in build_products}
    check = ProductFileCheck()
    for path in files:
        product = product_files.get(file_product_key(path))
        if product is None:
            check.unknown.append(path.name)
        elif product.upper() in built:
            check.matched.setdefault(built[product.upper()], []).append(path.name)
        else:
            check.missing.setdefault(product, []).append(path.name)
    return check
