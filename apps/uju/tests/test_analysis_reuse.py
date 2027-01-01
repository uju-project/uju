"""앞선 분석의 결과를 다시 쓰는 분석(`uju.analysis.reuse`)은 처음부터 분석한 결과와 같습니다.

모델을 고친 뒤 다시 분석할 때(ujuboard 의 「계산」) 소스가 그대로인 정의만 다시 씁니다. 고친 정의, 바뀐 이름을 쓰는
정의, 정의 밖의 줄이 바뀐 경우는 다시 분석합니다. 고친 모델은 ujuboard 처럼 다른 폴더의 사본으로 import 합니다.
"""

from __future__ import annotations

import dataclasses

import pytest

from uju.analysis.analyzer import ModelAnalyzer
from uju.build.index import graph_rows, variable_rows

PACKAGE = "reusemodel"

MODEL = """\
from uju import Uju

LIMIT = 3


class Model(Uju):
    @property
    def rate(self) -> float:
        return 0.5

    def a(self, t: int) -> float:
        return 1.0 if t < LIMIT else 2.0

    def b(self, t: int) -> float:
        return self.a(t) * self.rate

    def d(self, t: int) -> float:
        if t == 0:
            return 0.0
        return self.d(t - 1) + self.b(t)
"""


@pytest.fixture()
def load(load_package):
    """`MODEL` 을 고친 소스를 받아 `Model` 을 새로 import 하는 함수입니다."""
    return lambda source: load_package(PACKAGE, source)[1]


def _same_as_scratch(reused: ModelAnalyzer, model_cls: type) -> None:
    scratch = ModelAnalyzer(model_cls, gates=False)
    assert graph_rows(reused) == graph_rows(scratch)
    assert variable_rows(reused) == variable_rows(scratch)
    assert {name: dataclasses.asdict(info) for name, info in reused.attributes.items()} == {
        name: dataclasses.asdict(info) for name, info in scratch.attributes.items()
    }
    assert reused.topological_sort(include_weak=True) == scratch.topological_sort(include_weak=True)


def test_unchanged_code_reuses_every_definition(load) -> None:
    before = ModelAnalyzer(load(MODEL), gates=False)
    model_cls = load(MODEL)

    after = ModelAnalyzer(model_cls, gates=False, reuse=before)

    assert (after.reuse.reused, after.reuse.analyzed) == (4, 0)
    _same_as_scratch(after, model_cls)


def test_an_edit_reanalyzes_only_the_edited_definition(load) -> None:
    """위에 주석 한 줄을 더하면, 고치지 않은 정의는 줄 번호만 바꿔 다시 씁니다."""
    before = ModelAnalyzer(load(MODEL), gates=False)
    model_cls = load("# 고친 판\n" + MODEL.replace("return self.a(t) * self.rate", "return self.a(t) + self.rate"))

    after = ModelAnalyzer(model_cls, gates=False, reuse=before)

    assert (after.reuse.reused, after.reuse.analyzed) == (3, 1)
    assert after.attributes["d"].start_line == before.attributes["d"].start_line + 1
    _same_as_scratch(after, model_cls)


def test_a_new_definition_reanalyzes_what_mentions_its_name(load) -> None:
    """이름 `c` 가 새로 생기면 `c` 를 언급한 정의도 다시 분석합니다."""
    before = ModelAnalyzer(load(MODEL), gates=False)
    source = MODEL.replace("return self.a(t) * self.rate", "return self.a(t) * self.rate + self.c(t)")
    source += "\n    def c(self, t: int) -> float:\n        return 5.0\n"
    model_cls = load(source)

    after = ModelAnalyzer(model_cls, gates=False, reuse=before)

    assert "c" in after.attributes["b"].dependencies
    assert (after.reuse.reused, after.reuse.analyzed) == (3, 2)
    _same_as_scratch(after, model_cls)


def test_a_changed_module_line_reanalyzes_everything(load) -> None:
    """정의 밖의 줄(모듈 상수)이 바뀌면 모든 정의를 다시 분석합니다. 어느 정의든 그 값을 읽을 수 있습니다."""
    before = ModelAnalyzer(load(MODEL), gates=False)
    model_cls = load(MODEL.replace("LIMIT = 3", "LIMIT = 4"))

    after = ModelAnalyzer(model_cls, gates=False, reuse=before)

    assert (after.reuse.reused, after.reuse.analyzed) == (0, 4)
    _same_as_scratch(after, model_cls)
