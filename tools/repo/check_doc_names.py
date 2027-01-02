"""문서에 적힌 모듈, 클래스, 함수의 이름이 지금 코드에 있는지 검사합니다.

코드를 옮기거나 지우면 문서에는 예전 이름이 남습니다. 이 도구는 문서에서 점으로 이은 이름을 찾아 세 앱의 소스와
비교하고, 없는 이름을 파일과 줄 번호와 함께 출력합니다. 앱을 import 하지 않고 소스를 AST 로만 읽습니다.

찾는 이름은 백틱 안의 `a.b` 와, 백틱이 없어도 `uju.` 로 시작하는 이름입니다. 앞부분이 세 앱의 모듈이나 클래스일 때만
검사합니다. 그래서 `sizes.NUM_FUNDS` 나 `dict.get` 처럼 다른 것을 가리키는 표기는 지나갑니다.

    uv run python tools/repo/check_doc_names.py            # 지금 코드를 설명하는 문서 전부
    uv run python tools/repo/check_doc_names.py README.md  # 이 문서만
"""

from __future__ import annotations

import argparse
import ast
import re
import sys
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path

from repofiles import ROOT, rule_documents, shown

#: 규칙 문서(`repofiles.rule_documents`)와 함께 검사할 문서.
DOCUMENTS = ("apps/*/PYPI.md", "apps/*/README.md")

#: 마지막 부분이 이것이면 파일 이름입니다(`uju.toml`, `core.py`, `index.css`).
FILE_SUFFIXES = frozenset({"css", "html", "json", "jsonl", "log", "md", "parquet", "py", "toml", "ts", "tsx", "txt"})

#: 앞부분이 앱의 모듈 이름과 같지만 다른 것을 가리키는 표기.
OTHER_NAMES = frozenset(
    {
        "model.compute",  # 예시 코드의 변수 `model`
        "run.axes",  # `uju.toml` 의 절
        "run.params",
        "run.vars",
        "core.fscache",  # git 설정
    }
)

CODE_SPAN = re.compile(r"`([^`\n]+)`")
DOTTED_NAME = re.compile(r"\b[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)+", re.ASCII)
UJU_NAME = re.compile(r"\buju(?:\.[A-Za-z_]\w*)+", re.ASCII)


# =============================================================================
# 코드에 있는 이름
# =============================================================================
class CodeNames:
    """세 앱의 모듈과 클래스마다, 그 안에 있는 이름입니다."""

    def __init__(self, packages: list[Path]) -> None:
        #: 모듈 경로의 뒷부분마다 그 모듈의 이름. `analyzer` 와 `analysis.analyzer` 로도 찾을 수 있게 합니다.
        self.modules: dict[str, set[str]] = defaultdict(set)
        self.classes: dict[str, set[str]] = defaultdict(set)
        self._bases: dict[str, set[str]] = defaultdict(set)
        for package in packages:
            for path in sorted(package.rglob("*.py")):
                self._read(path, package)

    def _read(self, path: Path, package: Path) -> None:
        names: set[str] = set()
        for node in _statements(ast.parse(path.read_text(encoding="utf-8")).body):
            names |= _defined_names(node)
            if isinstance(node, ast.ClassDef):
                members = _members(node)
                self.classes[node.name] |= members
                self._bases[node.name] |= {ast.unparse(base).rpartition(".")[2] for base in node.bases}
                # 문서는 `analyzer.missing` 처럼 모듈 이름에 메서드를 바로 붙여 적기도 합니다.
                names |= members
        parts = path.relative_to(package.parent).with_suffix("").parts
        if parts[-1] == "__init__":
            parts = parts[:-1]
        for start in range(len(parts)):
            self.modules[".".join(parts[start:])] |= names

    def members(self, name: str) -> set[str]:
        """클래스의 멤버입니다. 기반 클래스의 멤버도 넣습니다."""
        found, waiting = set(), [name]
        seen = set()
        while waiting:
            current = waiting.pop()
            if current not in seen and current in self.classes:
                seen.add(current)
                found |= self.classes[current]
                waiting.extend(self._bases[current])
        return found

    def missing(self, name: str) -> str | None:
        """점으로 이은 이름 가운데 코드에 없는 부분을 적은 문장입니다. 모두 있거나 코드의 이름이 아니면 None 입니다."""
        parts = name.split(".")
        if name in OTHER_NAMES or parts[-1] in FILE_SUFFIXES or any(part.startswith("__") for part in parts):
            return None
        for length in range(len(parts), 0, -1):
            module, rest = ".".join(parts[:length]), parts[length:]
            if module not in self.modules:
                continue
            if rest and rest[0] not in self.modules[module]:
                return f"모듈 {module} 에 {rest[0]} 이(가) 없습니다"
            return self._missing_member(rest)
        if parts[0] == "uju":
            return "없는 모듈입니다"
        return self._missing_member(parts)

    def _missing_member(self, parts: list[str]) -> str | None:
        if len(parts) > 1 and parts[0] in self.classes and parts[1] not in self.members(parts[0]):
            return f"클래스 {parts[0]} 에 {parts[1]} 이(가) 없습니다"
        return None


def _statements(body: list[ast.stmt]) -> Iterator[ast.stmt]:
    """`if` 와 `try` 안에 있는 것까지, 모듈이나 클래스 바로 아래의 문장입니다."""
    for node in body:
        yield node
        if isinstance(node, ast.If | ast.Try):
            handlers = node.handlers if isinstance(node, ast.Try) else []
            for inner in (node.body, node.orelse, *(handler.body for handler in handlers)):
                yield from _statements(inner)


def _defined_names(node: ast.stmt) -> set[str]:
    match node:
        case ast.FunctionDef() | ast.AsyncFunctionDef() | ast.ClassDef() | ast.TypeAlias(name=ast.Name()):
            return {node.name.id if isinstance(node, ast.TypeAlias) else node.name}
        case ast.Import() | ast.ImportFrom():
            return {alias.asname or alias.name.partition(".")[0] for alias in node.names}
        case ast.Assign():
            return {target.id for target in node.targets if isinstance(target, ast.Name)}
        case ast.AnnAssign(target=ast.Name(id=name)):
            return {name}
    return set()


def _members(node: ast.ClassDef) -> set[str]:
    """클래스 안의 이름과, 메서드가 `self.x = …` 로 만드는 속성입니다."""
    names = {name for statement in _statements(node.body) for name in _defined_names(statement)}
    return names | {
        inner.attr
        for inner in ast.walk(node)
        if isinstance(inner, ast.Attribute)
        and isinstance(inner.ctx, ast.Store)
        and isinstance(inner.value, ast.Name)
        and inner.value.id == "self"
    }


# =============================================================================
# 문서에 적힌 이름
# =============================================================================
def documented_names(text: str) -> Iterator[tuple[int, str]]:
    """문서에 적힌 점으로 이은 이름과 그 줄 번호입니다. 코드 블록 안은 셸 명령과 설정이라 읽지 않습니다."""
    in_block = False
    for number, line in enumerate(text.splitlines(), start=1):
        if line.lstrip().startswith("```"):
            in_block = not in_block
        elif not in_block:
            names = [name for span in CODE_SPAN.findall(line) for name in DOTTED_NAME.findall(span)]
            names += UJU_NAME.findall(CODE_SPAN.sub(" ", line))
            yield from ((number, name) for name in dict.fromkeys(names))


def current_documents() -> list[Path]:
    """지금 코드를 설명하는 문서입니다."""
    listed = {path for pattern in DOCUMENTS for path in ROOT.glob(pattern)}
    return [*rule_documents(), *sorted(listed)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        allow_abbrev=False, description="문서에 적힌 모듈, 클래스, 함수의 이름이 지금 코드에 있는지 검사합니다."
    )
    parser.add_argument(
        "paths", nargs="*", metavar="FILE", type=Path, help="검사할 문서 (기본: 지금 코드를 설명하는 문서)"
    )
    paths = parser.parse_args(argv).paths or current_documents()

    code = CodeNames(sorted(ROOT.glob("apps/*/src/*/")))
    problems = [
        f"{shown(path)}:{line} {name}: {problem}"
        for path in paths
        for line, name in documented_names(path.read_text(encoding="utf-8"))
        if (problem := code.missing(name))
    ]
    for problem in problems:
        print(f"[오류] {problem}", file=sys.stderr)
    if problems:
        return 1
    print(f"[완료] 문서 {len(paths)}개에 적힌 이름이 모두 코드에 있습니다")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
