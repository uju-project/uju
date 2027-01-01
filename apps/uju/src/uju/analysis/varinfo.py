"""의존 간선과 정의의 설명입니다. `uju index` 와 `uju inspect var` 가 함께 씁니다."""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING, NamedTuple

from ..graphs import reverse_graph
from ..sourcetree import parse_source

if TYPE_CHECKING:
    from .analyzer import ModelAnalyzer


class DependencyEdges(NamedTuple):
    """모델의 의존 그래프입니다.

    정의가 `t` 시점으로 읽는 의존이 강한 의존이고, 다른 시점으로만 읽는 의존이 약한 의존입니다.
    """

    #: 정의가 읽는 이름들입니다.
    strong: dict[str, set[str]]
    weak: dict[str, set[str]]
    #: 정의를 읽는 이름들입니다.
    strong_users: dict[str, set[str]]
    weak_users: dict[str, set[str]]


def dependency_edges(analyzer: ModelAnalyzer) -> DependencyEdges:
    """분석기의 의존 그래프를 강한 의존과 약한 의존, 정방향과 역방향으로 나눕니다."""
    strong = analyzer.dependency_graph(include_weak=False)
    every = analyzer.dependency_graph(include_weak=True)
    weak = {name: names - strong[name] for name, names in every.items()}
    return DependencyEdges(strong, weak, reverse_graph(strong), reverse_graph(weak))


def docstring(full_code: str) -> str:
    """정의 소스의 docstring 입니다. 없으면 빈 문자열입니다."""
    return ast.get_docstring(parse_source(full_code).body[0]) or ""
