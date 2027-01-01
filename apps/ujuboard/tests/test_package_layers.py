"""ujuboard 의 모듈이 자기보다 아래인 층만 import 하는지 확인합니다."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from sourceimports import Import, layer_of, package_imports, python_files

import ujuboard

PACKAGE = Path(ujuboard.__file__).resolve().parent
IMPORTS = package_imports(PACKAGE)

#: 아래에서 위로 적은 층입니다. 같은 줄의 모듈은 같은 층입니다.
LAYERS = (
    ("ujuboard.settings", "ujuboard.errors"),
    ("ujuboard.artifacts",),
    ("ujuboard.graph",),
    ("ujuboard.runtime",),
    ("ujuboard.server",),
    ("ujuboard.cli",),
)

#: 함수 안에서 import 하는 자기 모듈입니다. FastAPI, numpy, 분석기를 import 하므로 명령을 실행할 때 import 합니다.
IMPORTED_ON_USE = {
    ("ujuboard.cli.serve_cmd", "ujuboard.server.app"),
    ("ujuboard.cli.serve_cmd", "ujuboard.server.sockets"),
    ("ujuboard.cli.export_cmd", "ujuboard.graph.export"),
    ("ujuboard.cli.export_cmd", "ujuboard.runtime.board"),
    ("ujuboard.runtime.snapshot", "ujuboard.graph.placement"),
    ("ujuboard.runtime.snapshot", "ujuboard.runtime.modelload"),
}


def _height(name: str) -> int | None:
    return next((height for height, layer in enumerate(LAYERS) if layer_of(name, layer)), None)


def _lines(imports: list[Import]) -> str:
    return "\n".join(f"{item.module}:{item.line} {item.name}" for item in imports)


def test_a_module_imports_only_its_own_layer_and_the_ones_below() -> None:
    upward = [
        item
        for item in IMPORTS
        if (own := _height(item.module)) is not None and (other := _height(item.name)) is not None and other > own
    ]
    assert not upward, _lines(upward)


def test_only_the_cli_prints_and_exits() -> None:
    """CLI 밖의 모듈은 실패를 `BoardError` 로 알립니다. 서버는 응답으로, CLI 는 종료 코드로 바꿉니다."""
    outside = [item for item in IMPORTS if not item.module.startswith("ujuboard.cli")]
    imports = [item for item in outside if layer_of(item.name, ["uju.cli"])]
    assert not imports, _lines(imports)
    exits = [
        f"{path}:{node.lineno}"
        for path in python_files(PACKAGE)
        if "cli" not in path.relative_to(PACKAGE).parts
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Name) and node.id == "SystemExit"
    ]
    assert not exits


def test_private_names_are_not_imported() -> None:
    private = [item for item in IMPORTS if re.search(r"(^|\.)_[^_]", item.name)]
    assert not private, _lines(private)


def test_own_modules_are_imported_at_the_top() -> None:
    """함수 안의 import 는 모듈이 서로 import 하는 문제를 숨길 수 있습니다. 허용한 것만 있어야 합니다."""
    modules = {item.module for item in IMPORTS}
    on_use = {(item.module, item.name) for item in IMPORTS if item.in_function and item.name in modules}
    assert on_use == IMPORTED_ON_USE


def test_a_package_init_holds_only_a_docstring() -> None:
    """다시 내보내는 이름을 두면 가벼운 모듈 하나를 import 해도 패키지 전체를 import 합니다."""
    for path in python_files(PACKAGE):
        if path.name == "__init__.py" and path.parent != PACKAGE:
            [docstring] = ast.parse(path.read_text(encoding="utf-8")).body
            assert isinstance(docstring, ast.Expr), path
