"""모델 패키지가 uju 의 공개 이름을 다시 정의하면 중단하는지 확인합니다.

모델이 `at` 이나 `put` 을 정의하면 파이썬 경로는 모델의 함수를 부르고, 분석기와 엔진은 uju 의 함수로 읽습니다. 두 결과가
다를 수 있으므로 `uju build`, `uju index`, `uju check` 가 그 위치를 적고 중단합니다.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from modelfolder import write_package

import uju
from uju import Uju
from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.bindings import framework_name_bindings
from uju.build import builder
from uju.build import vars as build_vars
from uju.cli.check import shape
from uju.cli.check.model import check_model
from uju.modelpackage import package_dir_of_model
from uju.nameorigin import framework_public_names

PACKAGE = "bindmodel"

MODEL_INIT = '''"""프레임워크 이름을 다시 정하는 줄은 `helpers.py` 에 있습니다. 패키지의 모든 모듈을 검사해야 찾습니다."""
from uju import Uju


class Model(Uju):
    @property
    def rate(self) -> float:
        return 0.03

    def cash(self, t: int) -> float:
        return float(t) * self.rate
'''


def _sources(helpers: str) -> dict[str, str]:
    return {"__init__.py": MODEL_INIT, "helpers.py": helpers}


@pytest.fixture()
def load(load_package):
    """`helpers.py` 의 소스를 받아 모델을 import 하는 함수입니다. ``(모듈, Model)`` 을 반환합니다."""
    return lambda helpers: load_package(PACKAGE, _sources(helpers))


# =============================================================================
# 대상 이름
# =============================================================================


def test_the_targets_are_the_public_names_of_uju() -> None:
    """`__version__` 을 뺀 `uju.__all__` 의 모든 이름이 대상입니다."""
    names = framework_public_names()

    assert names == set(uju.__all__) - {"__version__"}
    assert {"at", "put", "round_half_away", "return_value", "case"} <= names
    # 문자 함수 여섯과 `carry_into` 도 대상입니다.
    assert {"num_to_text", "text_to_num", "text_left", "text_right", "text_length", "text_mid", "carry_into"} <= names


# =============================================================================
# 막는 꼴
# =============================================================================

BLOCKED = [
    ("def at(values, index):\n    return 0.0\n", 1, "at", "function definition"),
    ("from numpy import put\n", 1, "put", "from numpy import put"),
    ("at = lambda values, index: 0.0\n", 1, "at", "assignment"),
    ("def helper(put):\n    return put\n", 1, "put", "function parameter"),
    ("def helper():\n    round_half_away = 1.0\n    return round_half_away\n", 2, "round_half_away", "assignment"),
    ("from uju import put as at\n", 1, "at", "from uju import put as at"),
    ("import numpy as return_value\n", 1, "return_value", "import numpy as return_value"),
    ("from .sizes import at\n", 1, "at", "from .sizes import at"),
    ("class Record:\n    pass\n", 1, "Record", "class definition"),
    ("class Helper:\n    def put(self, value):\n        return value\n", 2, "put", "function definition"),
    ("return_value: int = 0\n", 1, "return_value", "annotated assignment"),
    ("at += 1\n", 1, "at", "augmented assignment"),
    ("for at in range(3):\n    pass\n", 1, "at", "for target"),
    ("total = [put for put in range(3)]\n", 1, "put", "comprehension target"),
    ("if (at := 1):\n    pass\n", 1, "at", "walrus assignment"),
    ("with open('x') as put:\n    pass\n", 1, "put", "with … as"),
    ("try:\n    pass\nexcept ValueError as at:\n    pass\n", 3, "at", "except … as"),
    ("def helper():\n    global put\n    put = None\n", 3, "put", "assignment (after a global declaration)"),
    # 문자 함수와 `carry_into` 를 모델이 정의한 경우입니다.
    ("def text_left(text, n):\n    return text\n", 1, "text_left", "function definition"),
    (
        "class Helper:\n    def carry_into(self, dst, src):\n        return None\n",
        2,
        "carry_into",
        "function definition",
    ),
    ("from .strings import num_to_text\n", 1, "num_to_text", "from .strings import num_to_text"),
    # uju 밖의 `import *` 는 어떤 이름을 정의하는지 정적으로 알 수 없으므로 이름을 `*` 로 적습니다.
    ("from numpy import *\n", 1, "*", "from numpy import *"),
    ("from .helpers import *\n", 1, "*", "from .helpers import *"),
    ("from ..sizes import *\n", 1, "*", "from ..sizes import *"),
    ("def helper():\n    from math import *\n", 2, "*", "from math import *"),
    ("from ujux import *\n", 1, "*", "from ujux import *"),
]


@pytest.mark.parametrize(("source", "line", "name", "form"), BLOCKED, ids=[row[3] + ":" + row[2] for row in BLOCKED])
def test_a_binding_outside_uju_is_found(tmp_path, source: str, line: int, name: str, form: str) -> None:
    """모듈 최상위든 함수 안이든 uju 의 이름을 uju 밖에서 묶는 바인딩을 줄·이름·꼴과 함께 찾습니다."""
    package = write_package(tmp_path, PACKAGE, _sources(source))

    found = framework_name_bindings(package)

    assert [(binding.line, binding.name, binding.form) for binding in found] == [(line, name, form)]
    assert found[0].describe() == f"{PACKAGE}/helpers.py:{line} {name}: {form}"


# =============================================================================
# 허용하는 꼴
# =============================================================================

ALLOWED = [
    "from uju import at\n",
    "from uju.idioms import at\n",
    "from uju import at as at\n",
    "import uju\n",
    "import uju.idioms\n",
    "from uju import *\n",
    "from uju.idioms import *\n",
    "def helper(values):\n    from uju import put\n    return put(values, 0, 1.0)\n",
    "from uju import at\n\nRATE = 0.03\n\n\ndef helper(values, index):\n    return at(values, index)\n",
    "from uju import carry_into, text_mid\n",
]


@pytest.mark.parametrize("source", ALLOWED)
def test_names_bound_from_uju_under_the_same_name_pass(tmp_path, source: str) -> None:
    """`from uju[.<모듈>] import 이름` 이 같은 이름으로 묶는 것과 대상 밖 이름은 통과합니다."""
    package = write_package(tmp_path, PACKAGE, _sources(source))

    assert framework_name_bindings(package) == []


def test_caches_are_not_scanned(tmp_path) -> None:
    """`__pycache__` 는 읽지 않습니다. 하위 폴더의 소스는 읽습니다."""
    package = write_package(tmp_path, PACKAGE, _sources("RATE = 0.03\n"))
    for folder in ("fast_ul", "__pycache__"):
        (package / folder).mkdir()
        (package / folder / "leaf.py").write_text("def at(values, index):\n    return 0.0\n", encoding="utf-8")

    assert [binding.describe() for binding in framework_name_bindings(package)] == [
        f"{PACKAGE}/fast_ul/leaf.py:1 at: function definition"
    ]


def test_a_model_outside_a_model_package_has_nothing_to_scan() -> None:
    """테스트 모듈 안에서 만든 모델에는 모델 패키지가 없으므로 읽을 소스가 없습니다."""

    class Local(Uju):
        @property
        def rate(self) -> float:
            return 0.03

    assert package_dir_of_model(Local) is None
    assert ModelAnalyzer(Local).framework_name_bindings == []


# =============================================================================
# 중단하는 명령
# =============================================================================


def test_a_clean_model_package_is_found_and_passes(load) -> None:
    module, model_cls = load("from uju import at\n\nRATE = 0.03\n")

    assert package_dir_of_model(model_cls) == Path(module.__file__).parent
    assert ModelAnalyzer(model_cls).framework_name_bindings == []


def test_the_analyzer_stops_on_a_binding_in_any_package_module(load) -> None:
    """`Model` 이 import 하지 않는 모듈이어도 패키지의 소스이면 중단합니다."""
    _, model_cls = load("def at(values, index):\n    return 0.0\n")

    with pytest.raises(ValueError) as caught:
        ModelAnalyzer(model_cls)

    message = str(caught.value)
    assert f"{PACKAGE}/helpers.py:1 at: function definition" in message
    assert "from uju import name" in message


@pytest.mark.parametrize("source", ["from numpy import *\n", "from .enums import *\n"])
def test_the_analyzer_stops_on_a_star_import_outside_uju(load, source: str) -> None:
    """uju 밖의 `import *` 가 있으면 중단합니다. 상대 import 도 같습니다."""
    _, model_cls = load(source)

    with pytest.raises(ValueError) as caught:
        ModelAnalyzer(model_cls)

    assert f"{PACKAGE}/helpers.py:1 *: {source.strip()}" in str(caught.value)


@pytest.mark.parametrize("source", ["from uju import *\n", "from uju.idioms import *\n"])
def test_a_star_import_from_uju_passes(load, source: str) -> None:
    _, model_cls = load(source)

    assert ModelAnalyzer(model_cls).framework_name_bindings == []


def test_build_and_index_stop_before_writing_anything(load, tmp_path) -> None:
    """`uju build` 와 `uju index` 는 산출물 폴더에 쓰기 전에 중단합니다."""
    module, model_cls = load("from numpy import put\n")
    index_dir = tmp_path / "index-out"
    build_dir = tmp_path / "build-out"

    with pytest.raises(ValueError, match=r"helpers\.py:1 put: from numpy import put"):
        builder.index(model_cls, str(index_dir))
    with pytest.raises(ValueError, match=r"helpers\.py:1 put: from numpy import put"):
        builder.run(module, model_cls, str(build_dir), outputs=build_vars.configured_vars("cash"))

    assert not [path for path in index_dir.rglob("*") if path.is_file()]
    assert not build_dir.exists() or not [path for path in build_dir.rglob("*") if path.is_file()]


def test_check_reports_each_binding_and_stops_before_analysis(load, monkeypatch, capsys) -> None:
    """`uju check` 는 바인딩마다 `[error]` 줄을 적고, 분석기를 만들기 전에 0 이 아닌 코드로 중단합니다."""
    module, model_cls = load("from numpy import put\n\n\ndef helper(at):\n    return at\n")

    def refuse(*args, **kwargs):
        raise AssertionError("분석기를 세우기 전에 서야 합니다")

    monkeypatch.setattr(shape, "ModelAnalyzer", refuse)

    status = check_model(module, model_cls)

    err = capsys.readouterr().err
    assert status == 1
    assert f"[error] {PACKAGE}/helpers.py:1 put: from numpy import put" in err
    assert f"[error] {PACKAGE}/helpers.py:4 at: function parameter" in err


def test_check_says_ok_for_a_clean_package(load, capsys) -> None:
    _, model_cls = load("from uju.idioms import at\n")

    assert shape.report_framework_name_bindings(model_cls) is True
    assert (
        "[ok] no definition in the model package source binds a public uju name outside uju" in capsys.readouterr().out
    )
