"""의존 그래프를 다루는 알고리즘입니다. 그래프는 이름마다 그것이 읽는 이름을 담은 사전입니다."""

from __future__ import annotations

import heapq
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from typing import Any

Graph = Mapping[str, Collection[str]]


def collect_closure(graph: Graph, start: Iterable[str]) -> set[str]:
    """`start` 에서 간선을 따라 닿는 이름 전부입니다. `start` 도 포함합니다."""
    closure: set[str] = set()
    pending = list(start)
    while pending:
        name = pending.pop()
        if name not in closure:
            closure.add(name)
            pending.extend(graph.get(name, ()))
    return closure


def reachable(graph: Graph, start: str) -> set[str]:
    """`start` 에서 간선을 따라 닿는 다른 이름들입니다."""
    return collect_closure(graph, graph.get(start, ())) - {start}


def reaches(graph: Graph, start: str, target: str) -> bool:
    """`start` 에서 간선을 하나 이상 따라 `target` 에 닿는지 봅니다."""
    return target in collect_closure(graph, graph.get(start, ()))


def reverse_graph(graph: Graph) -> dict[str, set[str]]:
    """간선의 방향을 뒤집습니다. `graph` 에 없는 이름을 가리키는 간선은 뺍니다."""
    readers: dict[str, set[str]] = {name: set() for name in graph}
    for name, targets in graph.items():
        for target in targets:
            if target in readers:
                readers[target].add(name)
    return readers


def dependencies_first(graph: Graph, names: Iterable[str]) -> list[str]:
    """`names` 와, 그것에서 간선을 따라 닿는 이름을 읽히는 것이 앞에 오도록 늘어놓습니다.

    `graph` 에 없는 이름은 뺍니다. 순환은 오류가 아닙니다. 순환에 든 이름끼리는 나중에 만난 것이 앞에 옵니다.
    """
    order: list[str] = []
    seen: set[str] = set()

    def unseen(targets: Iterable[str]) -> Iterator[str]:
        """아직 보지 않은 이름을 하나씩 냅니다. 내는 이름은 본 것으로 표시합니다."""
        for name in targets:
            if name in graph and name not in seen:
                seen.add(name)
                yield name

    for start in unseen(names):
        path = [(start, unseen(sorted(graph[start])))]
        while path:
            name, targets = path[-1]
            target = next(targets, None)
            if target is not None:
                path.append((target, unseen(sorted(graph[target]))))
            else:
                order.append(name)
                path.pop()
    return order


def topological_order(
    graph: Graph,
    priority: Callable[[str], Any],
    *,
    constraints: Iterable[tuple[str, str]] = (),
    hints: Graph | None = None,
) -> list[str]:
    """읽는 이름이 읽히는 이름보다 뒤에 오도록 늘어놓습니다. 순환이 있으면 `ValueError` 입니다.

    순서가 정해지지 않은 이름끼리는 `priority` 가 작은 것이 먼저이고, 그것도 같으면 `hints` 로 읽는 이름이 모두 앞에
    나온 것이 먼저입니다. `constraints` 는 `(먼저, 나중)` 으로 주는 추가 순서입니다.
    """
    followers = reverse_graph(graph)
    for first, second in constraints:
        if first in followers and second in followers:
            followers[first].add(second)
    waiting = {name: 0 for name in graph}
    for names in followers.values():
        for name in names:
            waiting[name] += 1
    hinted_by = reverse_graph(hints or {})
    hints_left = {name: len({hint for hint in (hints or {}).get(name, ()) if hint in waiting}) for name in graph}

    ready: list[tuple] = []

    def push(name: str) -> None:
        heapq.heappush(ready, (priority(name), hints_left[name] > 0, name.lower(), name))

    for name, count in waiting.items():
        if not count:
            push(name)
    order: list[str] = []
    placed: set[str] = set()
    while ready:
        name = heapq.heappop(ready)[-1]
        if name in placed:
            continue
        order.append(name)
        placed.add(name)
        for reader in hinted_by.get(name, ()):
            hints_left[reader] -= 1
            # 기다리던 힌트가 모두 나왔으면 앞당겨진 순위로 다시 넣습니다. 먼저 넣은 것은 꺼낼 때 건너뜁니다.
            if not hints_left[reader] and not waiting[reader] and reader not in placed:
                push(reader)
        for reader in followers[name]:
            waiting[reader] -= 1
            if not waiting[reader]:
                push(reader)
    if remaining := graph.keys() - placed:
        raise ValueError(_cycle_message(reverse_graph(followers), remaining))
    return order


def layer_numbers(waits: Mapping[str, Iterable[tuple[str, int]]]) -> dict[str, int] | None:
    """이름마다 층의 번호를 정합니다. 번호는 0 부터이고, 조건을 지키는 가장 작은 번호입니다.

    `waits` 는 이름마다 `(읽는 이름, 간격)` 입니다. 이름의 번호는 읽는 이름의 번호에 간격을 더한 것 이상입니다. 간격이
    있는 읽기가 순환에 들어 번호를 정할 수 없으면 `None` 입니다.
    """
    layers = dict.fromkeys(waits, 0)
    # 번호를 정할 수 있으면 이름의 수보다 많이 반복하지 않습니다.
    for _ in range(len(layers) + 1):
        before = dict(layers)
        for name, targets in waits.items():
            layers[name] = max((layers[target] + step for target, step in targets), default=0)
        if layers == before:
            return layers
    return None


def _cycle_message(blockers: Graph, remaining: set[str]) -> str:
    # 남은 이름은 모두 다른 남은 이름을 기다립니다. 기다리는 이름을 따라가면 반드시 순환에 이릅니다.
    path = [min(remaining)]
    while (blocker := min(remaining.intersection(blockers[path[-1]]))) not in path:
        path.append(blocker)
    cycle = [*path[path.index(blocker) :], blocker]
    shown = sorted(remaining)[:10]
    return (
        f"There is a circular dependency.\n  Core cycle: {' → '.join(cycle)}\n"
        f"  Related nodes ({len(remaining)}): {shown}{'...' if len(remaining) > len(shown) else ''}"
    )
