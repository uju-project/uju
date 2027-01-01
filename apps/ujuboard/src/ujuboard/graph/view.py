"""상품 하나의 색인에서 화면이 쓰는 문서를 만듭니다. 모델을 import 하지 않습니다."""

from __future__ import annotations

from functools import cached_property

from ..artifacts.index import ProductIndex
from .dtypes import dtype_label
from .highlight import Highlighter


class ProductView:
    """상품 하나의 그래프, 변수 목록, 의존 관계, 소스입니다."""

    def __init__(self, index: ProductIndex) -> None:
        self.index = index

    def __contains__(self, name: object) -> bool:
        return name in self.index.graph

    @cached_property
    def graph(self) -> dict:
        """그래프 화면이 그리는 노드와 간선입니다. 간선은 사용하는 변수에서 사용되는 변수로 갑니다."""
        rows = self.index.graph.values()
        return {
            "nodes": [
                {"id": row["name"], "degree": row.get("degree", 0), "x": row["x"], "y": row["y"]} for row in rows
            ],
            "edges": [
                {"source": row["name"], "target": target, "kind": kind}
                for kind in ("strong", "weak")
                for row in rows
                for target in row.get(f"{kind}_depends_on", ())
            ],
        }

    @cached_property
    def variables(self) -> list[dict]:
        """변수 목록입니다. 이름 순입니다."""
        fields = {record["name"]: record.get("fields", []) for record in self.index.records}
        return [_variable(row, fields.get(row.get("record"), [])) for row in self.index.graph.values()]

    def dependencies(self, name: str) -> dict[str, dict[str, list[str]]]:
        """변수가 사용하는 변수(`uses`)와 이 변수를 사용하는 변수(`used_by`)입니다.

        모르는 이름이면 `KeyError` 입니다.
        """
        row = self.index.graph[name]
        return {
            direction: {kind: row.get(f"{kind}_{column}", []) for kind in ("strong", "weak")}
            for direction, column in (("uses", "depends_on"), ("used_by", "used_by"))
        }

    def definition(self, name: str) -> dict:
        """변수의 소스와 그 위치, 소스에서 색을 나눌 곳입니다. 모르는 이름이면 `KeyError` 입니다."""
        row = self.index.graph[name]
        details = self.index.definitions.get(name, {})
        source = details.get("source", "")
        return {
            "name": name,
            "module": row.get("module", ""),
            "class_name": details.get("class_name", ""),
            "start_line": row.get("start_line", 0),
            "source": source,
            "marks": self._highlighter.marks(source),
        }

    @cached_property
    def _highlighter(self) -> Highlighter:
        return Highlighter(self.index)


def _variable(row: dict, fields: list[dict]) -> dict:
    """변수 목록의 한 항목입니다. `fields` 는 Record 를 반환하는 변수일 때 그 Record 의 필드들입니다."""
    kinds = [field["data_kind"] for field in fields]
    return {
        "name": row["name"],
        "time_dependent": row.get("time_dependent", False),
        "data_kind": row.get("data_kind", "scalar"),
        "dtype": dtype_label(row["dtype"]) if row.get("dtype") else None,
        "shape": row.get("shape"),
        "scalar_fields": kinds.count("scalar"),
        "array_fields": len(kinds) - kinds.count("scalar"),
        "description": row.get("description"),
    }
