"""모델 패키지의 소스가 uju 의 공개 이름을 다른 것으로 정의하는 곳을 찾습니다.

모델이 `at` 이나 `put` 을 새로 정의하면 파이썬 경로는 모델의 함수를 부르고, C 엔진은 uju 의 함수로 읽습니다. 값이 조용히
달라지므로 분석하기 전에 막습니다. 모델을 임포트하지 않고 소스만 봅니다.
"""

from __future__ import annotations

import ast
import functools
from pathlib import Path
from typing import NamedTuple

from ..modelpackage import model_python_files, package_dir_of_model
from ..nameorigin import framework_public_names
from ..sourcetree import file_tree

FRAMEWORK_NAME_BINDING_HINT = (
    "Bind uju names only with `from uju import name` (or `from uju.<module> import name`), to the same name, "
    "and use other names for the model's own things. When names collide, the Python path and the engine read "
    "that call as different functions."
)


#: 문장이 이름을 정의하는 방법입니다. 대입 대상과 인자는 가장 가까운 바깥 노드의 것을 씁니다.
_FORMS = {
    ast.FunctionDef: "function parameter",
    ast.AsyncFunctionDef: "function parameter",
    ast.Lambda: "lambda parameter",
    ast.Assign: "assignment",
    ast.AugAssign: "augmented assignment",
    ast.AnnAssign: "annotated assignment",
    ast.NamedExpr: "walrus assignment",
    ast.For: "for target",
    ast.AsyncFor: "for target",
    ast.comprehension: "comprehension target",
    ast.withitem: "with … as",
    ast.TypeAlias: "type alias",
}
#: 자신의 이름 범위를 만드는 노드입니다. `global` 선언은 그 범위 안에서만 유효합니다.
_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


class FrameworkNameBinding(NamedTuple):
    """uju 의 공개 이름을 다른 것으로 정의하는 곳입니다."""

    #: 모델 패키지의 이름으로 시작하는 상대 경로입니다. 구분자는 `/` 입니다.
    path: str
    line: int
    #: 정의한 이름입니다. 무엇을 가져오는지 알 수 없는 별표 임포트는 `*` 입니다.
    name: str
    #: `function definition` 이나 `from numpy import put` 처럼 정의한 방법입니다.
    form: str

    def describe(self) -> str:
        return f"{self.path}:{self.line} {self.name}: {self.form}"


def model_framework_name_bindings(model_cls: type) -> list[FrameworkNameBinding]:
    """모델 클래스가 속한 패키지를 봅니다. 모델 패키지 밖에서 정의한 클래스이면 비어 있습니다."""
    package_dir = package_dir_of_model(model_cls)
    return framework_name_bindings(package_dir) if package_dir is not None else []


def framework_name_bindings(package_dir: Path) -> list[FrameworkNameBinding]:
    """모델 패키지의 파이썬 파일 전부에서 uju 의 공개 이름을 다른 것으로 정의하는 곳입니다."""
    return sorted(
        FrameworkNameBinding(path.relative_to(package_dir.parent).as_posix(), line, name, form)
        for path in model_python_files(package_dir)
        for line, name, form in _file_bindings(path, path.stat().st_mtime_ns)
    )


@functools.lru_cache(maxsize=256)
def _file_bindings(path: Path, mtime_ns: int) -> tuple[tuple[int, str, str], ...]:
    """파일 하나의 `(줄, 이름, 정의한 방법)` 입니다.

    분석기를 상품마다 만들므로 바뀌지 않은 파일의 결과를 다시 씁니다.
    """
    if (tree := file_tree(path)) is None:
        return ()
    names = framework_public_names()
    return tuple(found for found in _Bindings(tree).found if found[1] in names or found[1] == "*")


class _Bindings(ast.NodeVisitor):
    """소스에서 이름을 정의하는 곳을 모두 모읍니다. uju 에서 같은 이름으로 가져오는 임포트는 넣지 않습니다."""

    def __init__(self, tree: ast.Module) -> None:
        #: 줄, 이름, 정의한 방법입니다.
        self.found: list[tuple[int, str, str]] = []
        self._form = ""
        #: 이 범위에서 `global` 이나 `nonlocal` 로 선언한 이름과 그 선언입니다.
        self._declared: dict[str, str] = {}
        self.visit(tree)

    def visit(self, node: ast.AST) -> None:
        form, declared = self._form, self._declared
        self._form = _FORMS.get(type(node), form)
        if isinstance(node, _SCOPES):
            self._declared = {}
        super().visit(node)
        self._form, self._declared = form, declared

    def _add(self, node: ast.stmt | ast.expr | ast.arg | ast.pattern, name: str | None, form: str) -> None:
        if name is not None:
            self.found.append((node.lineno, name, form))
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if isinstance(node.ctx, ast.Store):
            keyword = self._declared.get(node.id)
            self._add(node, node.id, f"{self._form} (after a {keyword} declaration)" if keyword else self._form)

    def visit_arg(self, node: ast.arg) -> None:
        self._add(node, node.arg, self._form)

    def visit_FunctionDef(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        self._add(node, node.name, "function definition")

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._add(node, node.name, "class definition")

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        self._add(node, node.name, "except … as")

    def visit_MatchAs(self, node: ast.MatchAs | ast.MatchStar) -> None:
        self._add(node, node.name, "match pattern")

    visit_MatchStar = visit_MatchAs

    def visit_MatchMapping(self, node: ast.MatchMapping) -> None:
        self._add(node, node.rest, "match pattern")

    def visit_Global(self, node: ast.Global) -> None:
        self._declared.update(dict.fromkeys(node.names, "global"))

    def visit_Nonlocal(self, node: ast.Nonlocal) -> None:
        self._declared.update(dict.fromkeys(node.names, "nonlocal"))

    # ---- 임포트 ----------------------------------------------------------------------------------

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            name = alias.asname or alias.name.partition(".")[0]
            self.found.append((node.lineno, name, f"import {_as_written(alias)}"))

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = "." * node.level + (node.module or "")
        from_uju = module.partition(".")[0] == "uju"
        for alias in node.names:
            name = alias.asname or alias.name
            if not (from_uju and name == alias.name):
                self.found.append((node.lineno, name, f"from {module} import {_as_written(alias)}"))


def _as_written(alias: ast.alias) -> str:
    return f"{alias.name} as {alias.asname}" if alias.asname else alias.name
