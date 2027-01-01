"""색인의 그래프마다 노드의 좌표를 정해 모델 사본의 `board/` 에 씁니다.

큰 모델을 배치하는 데 수십 초가 걸릴 수 있어 사본을 만들 때 한 번만 합니다. 모델을 고쳐 사본을 새로 만들 때는 앞 사본의
좌표를 다시 씁니다. 그래야 조금 고쳤을 때 화면의 노드가 모두 움직이지 않습니다.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np

from ..artifacts import jsonl, paths
from ..artifacts.index import read_products
from . import layout

#: 새 노드의 비율이 이 값을 넘으면 앞의 좌표를 쓰지 않고 전부 다시 배치합니다.
_MAX_NEW_SHARE = 0.2


def write_positions(folder: Path, previous: Path | None = None) -> None:
    """사본 `folder` 의 그래프마다 좌표를 씁니다. `previous` 는 같은 모델의 앞 사본입니다."""
    for product in read_products(folder) or [None]:
        rows = jsonl.read(paths.graph(folder, product))
        before = jsonl.read(paths.positions(previous, product)) if previous is not None else []
        placed = {row["name"]: (row["x"], row["y"]) for row in before}
        positions = place(rows, placed).round(3).tolist()
        names = [row["name"] for row in rows]
        jsonl.write(
            paths.positions(folder, product),
            ({"name": name, "x": x, "y": y} for name, (x, y) in zip(names, positions, strict=True)),
        )


def place(rows: Sequence[Mapping[str, Any]], placed: Mapping[str, tuple[float, float]]) -> np.ndarray:
    """노드마다의 좌표입니다. `placed` 에 있는 노드는 그 좌표에 두고, 새 노드가 많으면 전부 다시 배치합니다."""
    graph = layout.Graph.of(rows)
    new = sum(name not in placed for name in graph.names)
    if new > _MAX_NEW_SHARE * len(graph.names):
        return layout.lay_out(graph)
    return layout.extend(graph, placed)
