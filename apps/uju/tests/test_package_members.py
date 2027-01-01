"""분석기는 모델이 사용하는 모듈의 Record 만 봅니다.

`sys.modules` 를 패키지 이름으로 모두 찾으면, 모델과 관계없는 테스트 모듈에 있는 같은 이름의 Record 가 섞입니다.
"""

from __future__ import annotations

import sys
import textwrap
import types

import pytest

from uju.analysis.modelclasses import package_modules, record_classes

PACKAGE = "fakepkg_members"

OTHER_SOURCE = """
from uju import Record

class Pair(Record):
    A: int
"""

MODEL_SOURCE = """
from uju import Record, Uju

class Pair(Record):
    A: float

class Model(Uju):
    pass
"""


def _module(monkeypatch: pytest.MonkeyPatch, name: str, source: str) -> types.ModuleType:
    module = types.ModuleType(name)
    monkeypatch.setitem(sys.modules, name, module)
    exec(compile(textwrap.dedent(source), f"<{name}>", "exec"), vars(module))
    return module


def test_a_record_of_a_module_the_model_does_not_use_is_not_seen(monkeypatch: pytest.MonkeyPatch) -> None:
    _module(monkeypatch, f"{PACKAGE}.tests.test_a", OTHER_SOURCE)
    model_module = _module(monkeypatch, f"{PACKAGE}.tests.test_b", MODEL_SOURCE)

    assert record_classes(package_modules(model_module.Model)) == {"Pair": model_module.Pair}


def test_a_record_of_a_module_the_model_imports_is_seen(monkeypatch: pytest.MonkeyPatch) -> None:
    records = _module(
        monkeypatch, f"{PACKAGE}_pkg.records", "from uju import Record\n\nclass Pair(Record):\n    A: float\n"
    )
    model_module = types.ModuleType(f"{PACKAGE}_pkg")
    monkeypatch.setitem(sys.modules, f"{PACKAGE}_pkg", model_module)
    model_module.records = records
    exec(compile("from uju import Uju\n\nclass Model(Uju):\n    pass\n", "<pkg>", "exec"), vars(model_module))

    assert record_classes(package_modules(model_module.Model)) == {"Pair": records.Pair}
