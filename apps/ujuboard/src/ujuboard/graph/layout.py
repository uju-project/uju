"""그래프의 노드를 화면에 배치합니다.

가장 큰 연결 성분은 힘 기반 배치(ForceAtlas2)로 원 안에 펼치고, 나머지 노드는 그 둘레의 동심원에 둡니다. 연결이 없는
노드를 힘 기반 배치에 넣으면 당기는 힘 없이 밀려나 한쪽에 몰립니다.

난수를 쓰지 않으므로 같은 그래프는 같은 좌표가 됩니다. 노드가 3천 개인 그래프를 배치하는 데 10초쯤 걸립니다.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property
from typing import Any, NamedTuple

import numpy as np

#: 연속한 점을 이 각도만큼 돌려 놓으면 나선 위의 점이 고르게 퍼집니다.
_GOLDEN_ANGLE = math.pi * (3 - math.sqrt(5))
#: 두 노드의 원 사이에 두는 여백입니다.
_PADDING = 7.0

#: 힘을 계산해 노드를 옮기는 횟수와, 겹친 노드를 떼어 놓는 횟수의 상한입니다.
_FORCE_STEPS = 300
_SEPARATION_STEPS = 120
#: 거리 행렬을 한 번에 이만큼의 행씩 계산합니다.
_BLOCK = 512

#: 새 노드를 이웃 옆에 둘 때의 거리와, 빈 곳을 찾아 보는 횟수입니다.
_NEAR = 40.0
_SPOT_TRIES = 400


class Links(NamedTuple):
    """이어진 두 노드의 번호와 당기는 세기입니다. 세 배열의 길이가 같습니다."""

    source: np.ndarray
    target: np.ndarray
    pull: np.ndarray


@dataclass(frozen=True)
class Graph:
    """배치에 쓰는 그래프입니다. 두 그래프가 같으면 좌표도 같습니다."""

    names: list[str]
    degrees: list[int]
    #: 이어진 두 노드의 번호마다 당기는 세기입니다. 번호는 작은 것이 앞입니다.
    pulls: dict[tuple[int, int], float]

    @classmethod
    def of(cls, rows: Sequence[Mapping[str, Any]]) -> Graph:
        """색인의 그래프 행으로 만듭니다. 약한 의존은 강한 의존보다 약하게 당깁니다."""
        numbers = {row["name"]: number for number, row in enumerate(rows)}
        pulls: dict[tuple[int, int], float] = {}
        for source, row in enumerate(rows):
            for column, pull in (("strong_depends_on", 1.0), ("weak_depends_on", 0.35)):
                for target in map(numbers.__getitem__, row.get(column, ())):
                    if target != source:
                        pair = (min(source, target), max(source, target))
                        pulls[pair] = pulls.get(pair, 0.0) + pull
        return cls(list(numbers), [row.get("degree", 0) for row in rows], pulls)

    @cached_property
    def radii(self) -> np.ndarray:
        """화면에 그리는 노드의 반지름입니다. 프런트엔드의 그래프 화면과 같은 식입니다."""
        return np.minimum(26.0, 3.4 + 1.12 * np.sqrt(np.maximum(self.degrees, 1)))

    @cached_property
    def neighbors(self) -> list[list[int]]:
        found: list[list[int]] = [[] for _ in self.names]
        for source, target in self.pulls:
            found[source].append(target)
            found[target].append(source)
        return found

    def components(self) -> list[list[int]]:
        """연결 성분마다의 노드입니다. 큰 성분이 먼저입니다."""
        seen: set[int] = set()
        found = []
        for start in range(len(self.names)):
            if start in seen:
                continue
            component = [start]
            seen.add(start)
            for node in component:
                new = [other for other in self.neighbors[node] if other not in seen]
                component += new
                seen.update(new)
            found.append(component)
        return sorted(found, key=len, reverse=True)

    def links_within(self, nodes: Sequence[int]) -> Links:
        """연결 성분 `nodes` 안의 연결입니다. 노드의 번호는 `nodes` 에서의 순서입니다."""
        order = {node: number for number, node in enumerate(nodes)}
        pairs = [(order[source], order[target]) for source, target in self.pulls if source in order]
        pulls = [pull for (source, _target), pull in self.pulls.items() if source in order]
        source, target = np.array(pairs, dtype=int).reshape(-1, 2).T
        return Links(source, target, np.array(pulls))


# =============================================================================
# 전체 배치
# =============================================================================
def lay_out(graph: Graph) -> np.ndarray:
    """노드마다의 좌표입니다. 모양은 `(노드 수, 2)` 입니다."""
    positions = np.zeros((len(graph.names), 2))
    if not graph.names:
        return positions
    main, *rest = graph.components()
    # 연결이 많은 노드를 가운데에 두고 시작합니다.
    main.sort(key=lambda node: (-graph.degrees[node], graph.names[node]))
    radii = graph.radii[main]
    spacing = _spacing(radii)
    positions[main] = _separate(_spread(_sunflower(len(main), spacing), graph.links_within(main), spacing), radii)
    positions[main] -= positions[main].mean(axis=0)
    others = [node for component in rest for node in component]
    if others:
        edge = np.hypot(*positions[main].T).max()
        positions[others] = np.concatenate(list(_rings(len(others), edge, _spacing(graph.radii))))
    return positions


def _spacing(radii: np.ndarray) -> float:
    """이웃한 노드 사이의 알맞은 거리입니다."""
    return max(2 * radii.mean() + _PADDING, 24.0)


def _sunflower(count: int, spacing: float) -> np.ndarray:
    """원 안에 고르게 퍼진 점들입니다. 앞의 점이 가운데에 있습니다."""
    rank = np.arange(count)
    return _polar(1.1 * spacing * np.sqrt((rank + 0.5) / math.pi), rank * _GOLDEN_ANGLE)


def _spread(positions: np.ndarray, links: Links, spacing: float) -> np.ndarray:
    """이어진 노드는 당기고 모든 노드는 서로 밀어, 함께 쓰이는 노드끼리 모이게 합니다.

    노드는 원 밖으로 나가지 않습니다.
    """
    count = len(positions)
    # 연결이 많은 노드가 더 세게 밀어, 그 노드에 딸린 무리끼리 떨어집니다.
    weights = 1.0 + np.bincount(np.concatenate([links.source, links.target]), minlength=count)
    weights /= weights.mean()
    edge = max(1.15 * spacing * math.sqrt(count / math.pi), 2 * spacing)
    # 한 번에 움직이는 거리의 상한입니다. 점점 줄여 노드가 같은 곳을 오가지 않게 합니다.
    limit = 0.12 * edge
    cooling = (0.05 * spacing / limit) ** (1 / _FORCE_STEPS)
    for _ in range(_FORCE_STEPS):
        apart = positions[links.source] - positions[links.target]
        force = spacing**2 * _repulsion(positions, weights) - _net(links, 2 * links.pull[:, None] * apart, count)
        positions = _shortened(positions + _shortened(force, limit), edge)
        limit *= cooling
    return positions


def _repulsion(positions: np.ndarray, weights: np.ndarray) -> np.ndarray:
    """노드마다 다른 모든 노드가 미는 힘의 합입니다. 힘은 두 노드의 무게에 비례하고 거리에 반비례합니다."""
    points, weights = positions.astype(np.float32), weights.astype(np.float32)
    force = np.empty_like(points)
    for block, squared in _squared_distances(points):
        shares = weights / np.maximum(squared, 0.1)
        force[block] = points[block] * shares.sum(axis=1, keepdims=True) - shares @ points
    return force * weights[:, None]


def _separate(positions: np.ndarray, radii: np.ndarray) -> np.ndarray:
    """원이 겹친 노드를 서로 밀어 떼어 놓습니다."""
    for _ in range(_SEPARATION_STEPS):
        pairs = _overlapping(positions, radii)
        if not len(pairs.source):
            break
        apart = positions[pairs.source] - positions[pairs.target]
        distance = np.maximum(np.hypot(*apart.T), 1e-3)
        push = apart / distance[:, None] * (pairs.pull - distance)[:, None] / 2
        positions = positions + _shortened(_net(pairs, push, len(positions)), 2 * radii.max() + _PADDING)
    return positions


def _overlapping(positions: np.ndarray, radii: np.ndarray) -> Links:
    """여백까지 겹친 두 노드입니다. 세기는 두 노드가 떨어져 있어야 하는 거리입니다."""
    found = []
    reach = radii.astype(np.float32) + _PADDING / 2
    for block, squared in _squared_distances(positions.astype(np.float32)):
        source, target = np.nonzero(squared < (reach[block, None] + reach) ** 2 - 0.1)
        found.append((source + block.start, target))
    source, target = np.concatenate(found, axis=1)
    source, target = source[source < target], target[source < target]
    return Links(source, target, radii[source] + radii[target] + _PADDING)


def _net(links: Links, forces: np.ndarray, count: int) -> np.ndarray:
    """연결마다 `source` 에는 힘을 더하고 `target` 에는 빼서, 노드마다 받는 힘을 모읍니다."""
    axes = [np.bincount(links.source, along, count) - np.bincount(links.target, along, count) for along in forces.T]
    return np.stack(axes, axis=1)


def _rings(count: int, edge: float, spacing: float) -> Iterator[np.ndarray]:
    """반지름이 `edge` 인 원의 둘레에 그린 동심원마다의 점들입니다. 점은 모두 `count` 개입니다."""
    gap = 1.4 * spacing
    radius = edge + 1.5 * spacing
    while count > 0:
        members = min(count, int(math.tau * radius / gap))
        yield _polar(radius, np.arange(members) * math.tau / members + radius)
        count -= members
        radius += gap


# =============================================================================
# 새 노드만 배치
# =============================================================================
def extend(graph: Graph, placed: Mapping[str, tuple[float, float]]) -> np.ndarray:
    """`placed` 에 있는 노드는 그 좌표에 두고, 새 노드는 이웃들의 가운데 가까이에 둡니다.

    이웃이 없는 새 노드는 그래프의 둘레에 둡니다. 다른 노드와 겹치면 바깥으로 가며 빈 곳을 찾습니다.
    """
    positions = np.array([placed.get(name, (np.nan, np.nan)) for name in graph.names], dtype=float).reshape(-1, 2)
    known = ~np.isnan(positions[:, 0])
    edge = np.hypot(*positions[known].T).max(initial=0.0) + _NEAR
    steps = np.arange(_SPOT_TRIES)
    for order, node in enumerate(sorted(np.flatnonzero(~known), key=graph.names.__getitem__), start=1):
        near = [other for other in graph.neighbors[node] if known[other]]
        center = positions[near].mean(axis=0) if near else np.zeros(2)
        distance = (_NEAR if near else edge) + _NEAR / 2 * np.sqrt(steps)
        spots = center + _polar(distance, (order + steps) * _GOLDEN_ANGLE)
        gaps = graph.radii[node] + graph.radii[known] + _PADDING
        to_others = np.linalg.norm(spots[:, None] - positions[known], axis=2)
        positions[node] = spots[np.argmax((to_others >= gaps).all(axis=1))]
        known[node] = True
    return positions


# =============================================================================
# 좌표 계산
# =============================================================================
def _polar(radius: np.ndarray | float, angle: np.ndarray) -> np.ndarray:
    return np.stack([radius * np.cos(angle), radius * np.sin(angle)], axis=1)


def _shortened(vectors: np.ndarray, limit: float) -> np.ndarray:
    """길이가 `limit` 을 넘는 벡터를 그 길이로 줄입니다."""
    lengths = np.maximum(np.hypot(*vectors.T), 1e-9)
    return vectors * np.minimum(1.0, limit / lengths)[:, None]


def _squared_distances(points: np.ndarray) -> Iterator[tuple[slice, np.ndarray]]:
    """모든 점 사이의 거리의 제곱입니다. 행의 범위와 그 행들을 차례로 반환합니다.

    호출하는 쪽은 float32 로 바꾼 좌표를 줍니다. 배치에는 그 정밀도로 충분하고 두 배쯤 빠릅니다.
    """
    squares = (points**2).sum(axis=1)
    for start in range(0, len(points), _BLOCK):
        block = slice(start, start + _BLOCK)
        yield block, squares[block, None] + squares - 2 * points[block] @ points.T
