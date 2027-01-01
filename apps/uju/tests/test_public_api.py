"""`uju` 가 공개하는 이름과, `import uju` 가 함께 import 하는 모듈입니다."""

from __future__ import annotations

import ast
import functools
import importlib
import inspect
import re
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from types import FunctionType

import pytest
from snapshotfile import assert_snapshot

import uju
from uju.ir.vocabulary import FUNCTIONS, INPUT_METHODS, LIBRARY_MODULES, RUN_SCALARS

SNAPSHOT = Path(__file__).parent / "snapshots" / "public_api.txt"
SITE = Path(__file__).resolve().parents[3] / "site"


def test_every_public_name_is_listed_in_the_same_three_places() -> None:
    """`__all__`, 이름을 정의한 모듈의 표, 타입 검사기가 읽는 `TYPE_CHECKING` 의 import 입니다."""
    assert set(uju.__all__) == {*uju._HOME, "__version__"}
    [block] = [node for node in ast.parse(Path(uju.__file__).read_text(encoding="utf-8")).body if type(node) is ast.If]
    assert {(name.name, line.module) for line in block.body for name in line.names} == set(uju._HOME.items())


def test_a_name_is_imported_when_it_is_used() -> None:
    script = (
        "import sys, uju\n"
        "print([name for name in ('pandas', 'uju.idioms') if name in sys.modules])\n"
        "uju.at\n"
        "print('uju.idioms' in sys.modules)"
    )
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True)
    assert done.stdout.splitlines() == ["[]", "True"]


def test_the_public_api_matches_the_snapshot() -> None:
    lines = [line for name in uju.__all__ for line in _describe(f"uju.{name}", getattr(uju, name))]
    lines += _members("uju.Uju", uju.Uju)
    lines += [line for name, value in _library().items() for line in _describe(name, value)]
    assert_snapshot(SNAPSHOT, "".join(f"{line}\n" for line in sorted(lines)))


@pytest.mark.parametrize("language", ["en", "ko"])
def test_the_reference_page_lists_everything_a_definition_can_call(language: str) -> None:
    page = SITE / language / "reference" / "functions.md"
    if not page.is_file():
        pytest.skip("site 가 없습니다")
    listed = set(re.findall(r"`(?:\w+\.)*(\w+)[`(]", page.read_text(encoding="utf-8")))
    callable_names = {name.rpartition(".")[2] for name in (*FUNCTIONS, *_library(), *INPUT_METHODS, *RUN_SCALARS)}
    assert callable_names <= listed


# =============================================================================
# 이름마다 한 줄
# =============================================================================
def _describe(name: str, value: object) -> Iterator[str]:
    """클래스와 함수는 서명까지, 다른 값은 자료형만 적습니다. `case` 처럼 부를 수 있는 객체는 그 멤버도 적습니다."""
    if inspect.isclass(value):
        yield f"{name} class{_signature(value)}"
    elif inspect.isfunction(inspect.unwrap(value)):
        yield f"{name} function{_signature(value)}"
    elif callable(value):
        yield f"{name} callable{_signature(value)}"
        yield from _members(name, type(value))
    else:
        yield f"{name} attribute {type(value).__name__}"


def _library() -> dict[str, FunctionType]:
    """:data:`~uju.ir.vocabulary.LIBRARY_MODULES` 의 공개 함수입니다."""
    return {
        f"{module}.{name}": value
        for module in sorted(LIBRARY_MODULES)
        for name, value in vars(importlib.import_module(module)).items()
        if inspect.isfunction(value) and value.__module__ == module and not name.startswith("_")
    }


def _members(name: str, cls: type) -> Iterator[str]:
    """밑줄로 시작하지 않는 멤버입니다. 상속한 멤버도 적습니다."""
    for member in dir(cls):
        if not member.startswith("_"):
            yield f"{name}.{member} {_member(inspect.getattr_static(cls, member))}"


def _member(value: object) -> str:
    if isinstance(value, property | functools.cached_property):
        return "property"
    if isinstance(value, staticmethod | classmethod):
        return f"{type(value).__name__}{_signature(value.__func__)}"
    # 메타클래스가 시간 메서드를 감싼 객체는 `__wrapped__` 로 원래 함수를 가리킵니다.
    function = inspect.unwrap(value) if hasattr(value, "__wrapped__") else value
    if inspect.isfunction(function):
        return f"method{_signature(function)}"
    return f"attribute {type(value).__name__}"


def _signature(value: object) -> str:
    """기본값의 메모리 주소(`<object object at 0x…>`)는 실행마다 다르므로 뺍니다.

    Python 3.13 은 `pathlib.Path` 의 모듈을 `pathlib._local` 로 적습니다. 다른 버전처럼 `pathlib` 로 적습니다.
    """
    text = re.sub(r" at 0x[0-9A-Fa-f]+", "", str(inspect.signature(value)))
    return " " + text.replace("pathlib._local.", "pathlib.")
