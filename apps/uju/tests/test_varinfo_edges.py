"""의존 관계의 간선(`uju.analysis.varinfo`)을 확인합니다. `uju index` 와 `uju inspect var` 가 함께 씁니다.

`graph.jsonl` 은 보드가 읽는 파일이므로 간선이 달라지면 안 됩니다. 간선을 따로 계산한 결과와 비교합니다.
"""

from __future__ import annotations

import json

from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.varinfo import dependency_edges, docstring
from uju.build.index import graph_rows, to_jsonl
from uju.core import Uju
from uju.graphs import reachable


class _PythonOnly:
    """IR 로 바꿀 수 없는 도우미가 있는 믹스인입니다. 분석기는 이 믹스인의 간선도 셉니다."""

    def python_lookup(self, *args, **kwargs) -> float:
        return 0.0


class EdgeModel(Uju, _PythonOnly):
    """강한 의존과 약한 의존이 있는 모델입니다."""

    @property
    def base(self) -> int:
        """아무것도 읽지 않는 정의입니다."""
        return 1

    def leaf(self, t: int) -> float:
        return float(self.base)

    def strong(self, t: int) -> float:
        """정확히 `t` 로 읽으면 강한 의존입니다."""
        return self.leaf(t)

    def weak(self, t: int) -> float:
        """`t` 아닌 시점으로 읽으면 약한 의존입니다."""
        return self.leaf(t - 1)

    def both(self, t: int) -> float:
        return self.strong(t) + self.weak(t + 2)


def _edges_from_the_analysis(analyzer: ModelAnalyzer) -> dict[str, dict[str, list[str]]]:
    """비교의 기준입니다. `uju.analysis.varinfo` 를 쓰지 않고 분석 결과에서 간선을 직접 계산합니다."""
    strong = analyzer.dependency_graph(include_weak=False)
    full = analyzer.dependency_graph(include_weak=True)

    reverse_strong: dict[str, set[str]] = {name: set() for name in analyzer.attributes}
    reverse_weak: dict[str, set[str]] = {name: set() for name in analyzer.attributes}
    for name, deps in strong.items():
        for dep in deps:
            if dep in reverse_strong:
                reverse_strong[dep].add(name)
    for name, deps in full.items():
        weak_deps = deps - strong.get(name, set())
        for dep in weak_deps:
            if dep in reverse_weak:
                reverse_weak[dep].add(name)

    rows = {}
    for name in sorted(analyzer.attributes):
        strong_deps = sorted(strong.get(name, set()))
        rows[name] = {
            "strong_depends_on": strong_deps,
            "weak_depends_on": sorted(full.get(name, set()) - set(strong_deps)),
            "strong_used_by": sorted(reverse_strong.get(name, set())),
            "weak_used_by": sorted(reverse_weak.get(name, set())),
        }
    return rows


def test_the_edges_match_the_analysis() -> None:
    """`dependency_edges` 의 네 목록이 이름마다 분석 결과에서 계산한 것과 같습니다."""
    analyzer = ModelAnalyzer(EdgeModel)
    edges = dependency_edges(analyzer)

    for name, expected in _edges_from_the_analysis(analyzer).items():
        assert sorted(edges.strong.get(name, set())) == expected["strong_depends_on"], name
        assert sorted(edges.weak.get(name, set())) == expected["weak_depends_on"], name
        assert sorted(edges.strong_users.get(name, set())) == expected["strong_used_by"], name
        assert sorted(edges.weak_users.get(name, set())) == expected["weak_used_by"], name


def test_the_graph_jsonl_has_the_same_edges() -> None:
    """`uju index` 가 쓰는 `graph.jsonl` 의 간선이 분석 결과에서 계산한 것과 같습니다."""
    analyzer = ModelAnalyzer(EdgeModel)
    rendered = to_jsonl(graph_rows(analyzer))
    expected_edges = _edges_from_the_analysis(analyzer)

    for line in rendered.splitlines():
        row = json.loads(line)
        for key, names in expected_edges[row["name"]].items():
            # 빈 목록이면 필드가 없습니다.
            assert row.get(key, []) == names, f"{row['name']} {key}"


def test_weak_edges_are_the_weak_ones_only() -> None:
    """`weak` 에는 약한 의존만 있습니다. 강한 의존은 넣지 않습니다."""
    edges = dependency_edges(ModelAnalyzer(EdgeModel))

    assert edges.strong["both"] == {"strong"}
    assert edges.weak["both"] == {"weak"}
    assert "strong" not in edges.weak["both"]
    assert edges.strong_users["leaf"] == {"strong"}
    assert edges.weak_users["leaf"] == {"weak"}


def test_reachable_follows_the_edges_and_drops_itself() -> None:
    """간선을 따라 갈 수 있는 이름 전부입니다. 자기 자신은 뺍니다."""
    edges = dependency_edges(ModelAnalyzer(EdgeModel))

    assert reachable(edges.strong, "both") == {"strong", "leaf", "base"}
    # `weak` 은 `leaf` 를 약하게 읽으므로 강한 의존만 따라간 결과에 없습니다.
    assert reachable(edges.strong_users, "base") == {"leaf", "strong", "both"}
    assert reachable(edges.weak_users, "leaf") == {"weak", "both"}
    assert reachable(edges.strong, "base") == set()


def test_docstring_reads_the_first_definition() -> None:
    analyzer = ModelAnalyzer(EdgeModel)

    assert docstring(analyzer.attributes["base"].full_code) == "아무것도 읽지 않는 정의입니다."
    assert docstring(analyzer.attributes["leaf"].full_code) == ""
