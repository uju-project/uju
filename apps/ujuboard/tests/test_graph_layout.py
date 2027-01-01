"""그래프의 노드를 배치하고, 모델을 고친 뒤에는 있던 노드의 좌표를 그대로 씁니다."""

from __future__ import annotations

import json
import math

import numpy as np
import pytest
from boards import WorkFolder

from ujuboard.artifacts import jsonl, paths
from ujuboard.graph import layout
from ujuboard.graph.placement import place, write_positions


def _row(name: str, *uses: str, degree: int = 1) -> dict:
    return {"name": name, "degree": degree, "strong_depends_on": list(uses)}


def _wheel(count: int, group: str = "") -> list[dict]:
    """노드 `HUB` 와, `HUB` 가 사용하는 노드 `count` 개입니다. `group` 은 모든 이름의 앞에 붙입니다."""
    names = [f"{group}R{index:02d}" for index in range(count)]
    return [_row(f"{group}HUB", *names, degree=count), *map(_row, names)]


def _gaps(graph: layout.Graph, positions: np.ndarray) -> np.ndarray:
    """두 노드의 원 사이의 거리마다입니다."""
    first, second = np.triu_indices(len(positions), k=1)
    distance = np.hypot(*(positions[first] - positions[second]).T)
    return distance - graph.radii[first] - graph.radii[second]


def test_the_same_graph_gets_the_same_places() -> None:
    first, second = (layout.lay_out(layout.Graph.of(_wheel(40))) for _ in range(2))
    assert first.tobytes() == second.tobytes()


def test_nodes_do_not_overlap() -> None:
    graph = layout.Graph.of([*_wheel(60), _row("ALONE", degree=0), _row("P", "Q"), _row("Q")])
    assert _gaps(graph, layout.lay_out(graph)).min() > 0


def test_connected_nodes_are_closer_than_others() -> None:
    """두 무리를 연결 하나로 이으면 같은 무리의 노드가 다른 무리의 노드보다 가깝습니다."""
    graph = layout.Graph.of([*_wheel(20, "A"), *_wheel(20, "B"), _row("LINK", "AHUB", "BHUB")])
    positions = layout.lay_out(graph)

    from_hub = np.hypot(*(positions - positions[0]).T)
    assert from_hub[1:21].mean() < from_hub[21:42].mean()


def test_other_components_surround_the_largest() -> None:
    graph = layout.Graph.of([_row("ALONE", degree=0), *_wheel(30)])
    positions = layout.lay_out(graph)
    distances = np.hypot(*positions.T)
    assert distances[0] > distances[1:].max()


def test_an_empty_graph_has_no_places() -> None:
    assert layout.lay_out(layout.Graph.of([])).shape == (0, 2)
    assert place([], {}).shape == (0, 2)


def test_a_few_new_nodes_leave_the_others_in_place() -> None:
    rows = [_row("V0"), *(_row(f"V{index}", f"V{index - 1}") for index in range(1, 10))]
    placed = {f"V{index}": (index * 100.0, 0.0) for index in range(10)}

    positions = place([*rows, _row("NEW", "V9")], placed)

    assert [tuple(position) for position in positions[:10]] == list(placed.values())
    assert math.dist(positions[10], placed["V9"]) < 100


def test_many_new_nodes_lay_the_graph_out_again() -> None:
    rows = [_row("V0", degree=0), _row("V1", degree=0)]
    assert place(rows, {"V0": (500.0, 0.0)}).tolist() == layout.lay_out(layout.Graph.of(rows)).tolist()


def test_a_new_node_avoids_the_nodes_around_its_neighbour() -> None:
    """이웃 `HUB` 의 둘레에 노드가 가득해도 겹치지 않는 곳에 둡니다."""
    rows = [*_wheel(24), _row("NEW", "HUB")]
    placed = {"HUB": (0.0, 0.0)} | {
        f"R{index:02d}": (40 * math.cos(index * math.tau / 24), 40 * math.sin(index * math.tau / 24))
        for index in range(24)
    }
    graph = layout.Graph.of(rows)

    positions = layout.extend(graph, placed)

    to_new = np.hypot(*(positions[:-1] - positions[-1]).T)
    assert (to_new >= graph.radii[:-1] + graph.radii[-1] + 7).all()


@pytest.mark.parametrize("products", [["ul", "wl"], []])
def test_positions_are_written_for_every_product(tmp_path, products) -> None:
    """좌표는 `board/` 에만 쓰고 uju 의 색인은 바꾸지 않습니다."""
    paths.manifest(tmp_path).parent.mkdir()
    paths.manifest(tmp_path).write_text(json.dumps({"products": products}), encoding="utf-8")
    for product in products or [None]:
        jsonl.write(paths.graph(tmp_path, product), _wheel(5))
    indexed = {path: path.read_bytes() for path in paths.manifest(tmp_path).parent.iterdir()}

    write_positions(tmp_path)

    for product in products or [None]:
        written = jsonl.read(paths.positions(tmp_path, product))
        assert [row["name"] for row in written] == [row["name"] for row in _wheel(5)]
        assert all(row["x"] == round(row["x"], 3) for row in written)
    assert {path: path.read_bytes() for path in indexed} == indexed


def test_edited_code_keeps_the_places(work: WorkFolder) -> None:
    """모델 코드를 고치고 다시 계산해도 의존이 그대로이면 노드가 움직이지 않습니다."""
    board = work.open()
    before = board.get("/api/graph").json()["nodes"]
    work.write_model(a="2.0")
    board.compute()
    assert board.get("/api/graph").json()["nodes"] == before
