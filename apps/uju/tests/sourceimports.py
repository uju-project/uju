"""소스에 적은 import 를 읽습니다. 앱마다의 `test_package_layers.py` 가 층의 규칙을 확인할 때 씁니다."""

from __future__ import annotations

import ast
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import NamedTuple


class Import(NamedTuple):
    """import 하나입니다. `from uju import cli` 는 `uju` 와 `uju.cli` 둘로 셉니다."""

    #: import 를 적은 모듈의 절대 이름입니다.
    module: str
    line: int
    #: import 하는 이름입니다.
    name: str
    in_function: bool


def python_files(package: Path) -> list[Path]:
    return sorted(path for path in package.rglob("*.py") if "__pycache__" not in path.parts)


def package_imports(package: Path) -> list[Import]:
    """패키지의 모든 모듈에 적은 import 입니다."""
    return [item for path in python_files(package) for item in _imports(package, path)]


def _imports(package: Path, path: Path) -> Iterator[Import]:
    parts = path.relative_to(package.parent).with_suffix("").parts
    module = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)

    def visit(node: ast.AST, in_function: bool) -> Iterator[Import]:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.Import):
                names = [alias.name for alias in child.names]
            elif isinstance(child, ast.ImportFrom):
                parents = parts[: len(parts) - child.level] if child.level else ()
                base = ".".join([*parents, *filter(None, [child.module])])
                names = [base, *(f"{base}.{alias.name}" for alias in child.names)]
            else:
                yield from visit(child, in_function or isinstance(child, ast.FunctionDef | ast.Lambda))
                continue
            for name in names:
                yield Import(module, child.lineno, name, in_function)

    return visit(ast.parse(path.read_text(encoding="utf-8")), False)


def layer_of(name: str, layers: Iterable[str]) -> str | None:
    """이름이 드는 층입니다. 층은 모듈이나 패키지의 이름입니다."""
    return next((layer for layer in layers if name == layer or name.startswith(f"{layer}.")), None)
