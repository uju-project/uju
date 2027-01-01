"""모델 사본의 색인과 좌표를 읽습니다. 모델을 import 하지 않습니다."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from ..errors import BoardError
from . import jsonl, paths


@dataclass(frozen=True)
class ProductIndex:
    """상품 하나의 색인입니다. 상품이 없는 모델은 `product` 가 `None` 이고 그래프가 하나입니다."""

    folder: Path
    #: 이 색인에 있는 상품들입니다. 상품이 없는 모델이면 비어 있습니다.
    products: list[str]
    product: str | None
    #: 변수 이름마다 `graph.jsonl` 의 행입니다. 타입과 의존이 있고, 좌표 `x`, `y` 를 더했습니다.
    graph: dict[str, dict]
    #: 변수 이름마다 `variables.jsonl` 의 행입니다. 소스가 있습니다.
    definitions: dict[str, dict]
    records: list[dict]
    enums: list[dict]


def read_products(folder: Path) -> list[str]:
    """색인을 만든 상품들입니다. 상품이 없는 모델이면 비어 있습니다. 색인을 읽지 못하면 `BoardError` 입니다."""
    path = paths.manifest(folder)
    try:
        return json.loads(path.read_text(encoding="utf-8"))["products"]
    except (OSError, ValueError, LookupError, TypeError) as error:
        raise BoardError(f"Cannot read the build index: {path}: {error!r}") from error


def read_index(folder: Path, product: str | None = None) -> ProductIndex:
    """상품의 색인을 읽습니다. `product` 를 생략하면 첫 상품입니다. 색인에 없는 상품이면 `BoardError` 입니다."""
    products = read_products(folder)
    if product is None:
        product = next(iter(products), None)
    elif product not in products:
        raise BoardError(
            f"Product {product} is not on this board (products on this board: {', '.join(products) or 'none'}). Add it "
            "to [build] products in uju.toml and start the board again."
        )
    graph = _by_name(paths.graph(folder, product))
    for name, position in _by_name(paths.positions(folder, product)).items():
        graph[name] |= {"x": position["x"], "y": position["y"]}
    return ProductIndex(
        folder=folder,
        products=products,
        product=product,
        graph=graph,
        definitions=_by_name(paths.definitions(folder, product)),
        records=jsonl.read(paths.records(folder)),
        enums=jsonl.read(paths.enums(folder)),
    )


def index_names(folder: Path) -> set[str]:
    """모든 상품의 변수 이름입니다. 여기에 없는 이름은 모델에 없는 이름입니다."""
    return {
        row["name"] for product in read_products(folder) or [None] for row in jsonl.read(paths.graph(folder, product))
    }


def _by_name(path: Path) -> dict[str, dict]:
    return {row["name"]: row for row in jsonl.read(path)}
