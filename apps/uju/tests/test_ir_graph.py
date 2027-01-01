"""IR 의 의존 그래프입니다. 분석기(`ModelAnalyzer`)가 찾은 의존과 시간 방향이 상품마다 같은지 비교합니다.

이 폴더의 테스트 모델과 정기보험 모델(`termmodel.py`)에서 비교합니다. 테스트 모델에는 모델 문법에 없는 코드를 일부러 쓴
것이 있습니다. 거절한 정의와 그 정의를 읽는 정의는 비교하지 않습니다.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import termmodel
from irmodels import model_files, models_in, term_contracts

from uju.analysis.analyzer import ModelAnalyzer
from uju.graphs import collect_closure, reverse_graph
from uju.ir.graph import model_dependencies
from uju.ir.model import ModelIR, build_model_ir
from uju.spec import model_spec


def assert_same_graph(model_ir: ModelIR, analyzer: ModelAnalyzer) -> None:
    view = model_ir.view(analyzer.product)
    graph = model_dependencies(view)
    readers = reverse_graph({name: found.reads for name, found in graph.items()})
    rejected = [name for name, definition in view.definitions.items() if definition.rejections]
    skipped = collect_closure(readers, rejected)
    from_ir = {
        name: (found.strong, found.weak, found.direction, found.policy_dependent, found.scenario_dependent)
        for name, found in graph.items()
        if name not in skipped
    }
    from_analyzer = {
        name: (
            set(info.dependencies),
            set(info.weak_dependencies),
            info.time_direction,
            info.is_policy_dependent,
            info.is_scenario_dependent,
        )
        for name, info in analyzer.attributes.items()
        if name not in skipped
    }
    assert from_ir == from_analyzer


@pytest.mark.parametrize("path", model_files(), ids=lambda path: path.stem)
def test_test_models_match_the_analyzer(path: Path) -> None:
    for model_cls in models_in(path):
        model_ir = build_model_ir(model_cls)
        for product in model_spec(model_cls).products or (None,):
            try:
                analyzer = ModelAnalyzer(model_cls, product, gates=False)
            except ValueError:
                # 분석기가 거절하는 모델입니다. 비교할 그래프가 없습니다.
                continue
            assert_same_graph(model_ir, analyzer)


@pytest.mark.parametrize("source", termmodel.VARIANTS.values(), ids=termmodel.VARIANTS)
def test_the_term_model_matches_the_analyzer(source: str, tmp_path: Path) -> None:
    model_cls, _contracts = term_contracts(tmp_path / "term", source)
    assert_same_graph(build_model_ir(model_cls), ModelAnalyzer(model_cls, gates=False))
