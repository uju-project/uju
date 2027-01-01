"""앞에서 만든 분석기의 결과를 다시 씁니다. 소스가 그대로인 정의는 다시 분석하지 않습니다.

모델을 고칠 때마다 정의를 모두 다시 분석하면 큰 모델에서는 오래 걸립니다. 정의 하나의 분석이 읽는 것은 정의의 소스, 정의
밖에 있는 코드(상수, 헬퍼 함수, Record), 모델에 있는 이름입니다. 셋이 모두 같으면 결과도 같습니다.

- 정의의 소스가 같아야 합니다. 위치만 바뀌었으면 결과의 줄 번호를 옮깁니다.
- 정의 밖의 코드가 패키지 전체에서 같아야 합니다. 하나라도 다르면 모든 정의를 다시 분석합니다.
- 새로 생기거나 없어진 이름을 정의가 쓰지 않아야 합니다.

다시 쓰는 것은 정의 하나만 보고 얻은 결과입니다. 의존하는 속성의 성질은 분석기가 언제나 다시 구합니다.
"""

from __future__ import annotations

import ast
import dataclasses
import hashlib
import linecache
import re
import sys
from collections.abc import Collection, Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple

from ..definitions import return_annotation
from .attribute import AttributeAnalysis
from .info import AttributeInfo
from .modelclasses import UserDefinition, case_products

Definitions = Mapping[str, Sequence[UserDefinition]]


class _DefinitionSource(NamedTuple):
    """정의 하나의 소스입니다. 데코레이터도 포함합니다."""

    #: 패키지 폴더를 기준으로 한 파일 경로입니다. 고친 모델을 다른 폴더에 복사해도 같습니다.
    file: str
    start: int
    text: str


class _FileFacts(NamedTuple):
    digest: str
    #: 함수 정의가 시작하는 줄마다 끝나는 줄입니다.
    ends: Mapping[int, int]
    #: 정의를 뺀 나머지 코드의 해시입니다.
    context: str


@dataclasses.dataclass(frozen=True)
class SourceFacts:
    """분석이 읽은 소스입니다."""

    #: 속성마다 정의와 그 상품입니다. 소스를 찾지 못한 속성은 없습니다.
    definitions: Mapping[str, tuple[tuple[Any, _DefinitionSource], ...]]
    files: Mapping[str, _FileFacts]
    #: 분석이 특별하게 다루는 이름입니다. 모델 속성과, `self.X` 로 읽을 수 있는 이름입니다.
    names: frozenset[str]

    @property
    def context(self) -> dict[str, str]:
        return {name: file.context for name, file in self.files.items()}


# =============================================================================
# 소스 읽기
# =============================================================================


class _SourceFile:
    """모델 패키지의 파일 하나를 읽습니다."""

    def __init__(self, path: str, name: str, known: _FileFacts | None) -> None:
        linecache.checkcache(path)
        self.name = name
        self.lines = linecache.getlines(path)
        text = "".join(self.lines)
        self.digest = _digest(text)
        #: 큰 파일을 파싱하면 오래 걸리므로 내용이 같으면 앞의 결과를 씁니다.
        self.ends = known.ends if known is not None and known.digest == self.digest else _definition_ends(text)

    def definition(self, start: int) -> _DefinitionSource | None:
        end = self.ends.get(start)
        return None if end is None else _DefinitionSource(self.name, start, "".join(self.lines[start - 1 : end]))

    def facts(self, starts: Collection[int]) -> _FileFacts:
        """`starts` 는 모델 정의가 시작하는 줄입니다."""
        inside = {line for start in starts for line in range(start, self.ends.get(start, start) + 1)}
        outside = (line.rstrip() for number, line in enumerate(self.lines, start=1) if number not in inside)
        # 빈 줄과 주석은 결과를 바꾸지 않습니다.
        code = "\n".join(line for line in outside if line and not line.lstrip().startswith("#"))
        return _FileFacts(self.digest, self.ends, _digest(code))


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _definition_ends(text: str) -> dict[int, int]:
    """함수 정의가 시작하는 줄마다 끝나는 줄입니다. 데코레이터가 있으면 첫 데코레이터가 시작하는 줄입니다."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return {}
    return {
        min([node.lineno, *(decorator.lineno for decorator in node.decorator_list)]): node.end_lineno
        for node in _function_definitions(tree.body)
    }


def _function_definitions(statements: Iterable[ast.AST]) -> Iterator[ast.FunctionDef | ast.AsyncFunctionDef]:
    """모듈과 클래스에 있는 함수 정의입니다. 함수 안은 보지 않습니다."""
    for node in statements:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node
        else:
            for block in ("body", "orelse", "finalbody", "handlers"):
                yield from _function_definitions(getattr(node, block, None) or ())


def _package_folder(package: str) -> Path | None:
    """임포트한 패키지의 폴더입니다. 모듈 하나로 된 모델이면 `None` 입니다."""
    module = sys.modules.get(package)
    return Path(module.__file__).parent if hasattr(module, "__path__") and module.__file__ else None


def source_facts(
    definitions: Definitions,
    every_definition: Definitions,
    *,
    package: str,
    names: Iterable[str],
    previous: SourceFacts | None = None,
) -> SourceFacts:
    """정의의 소스를 읽습니다.

    `every_definition` 은 모든 상품의 정의입니다. 분석하지 않는 상품의 정의도 정의 밖의 코드가 아닙니다.
    """
    folder = _package_folder(package)
    files: dict[str, _SourceFile] = {}

    def source_file(path: str) -> _SourceFile:
        if path not in files:
            inside = folder is not None and Path(path).is_relative_to(folder)
            name = Path(path).relative_to(folder).as_posix() if inside else path
            files[path] = _SourceFile(path, name, previous.files.get(name) if previous is not None else None)
        return files[path]

    def source_of(definition: UserDefinition) -> _DefinitionSource | None:
        code = definition.function.__code__
        return source_file(code.co_filename).definition(code.co_firstlineno)

    sources: dict[str, tuple[tuple[Any, _DefinitionSource], ...]] = {}
    for name, cases in definitions.items():
        found = [(case.products, source_of(case)) for case in cases]
        if all(source is not None for _, source in found):
            sources[name] = tuple(found)
    for path in folder.rglob("*.py") if folder is not None else ():
        source_file(str(path))
    starts: dict[str, set[int]] = {path: set() for path in files}
    for cases in every_definition.values():
        for case in cases:
            code = case.function.__code__
            starts.setdefault(code.co_filename, set()).add(code.co_firstlineno)
    facts = {source_file(path).name: source_file(path).facts(found) for path, found in starts.items()}
    return SourceFacts(sources, facts, frozenset(names))


# =============================================================================
# 다시 쓰기
# =============================================================================


class Reuse:
    """앞에서 만든 분석기의 결과 가운데 다시 쓸 수 있는 것을 고릅니다."""

    def __init__(
        self,
        previous: SourceFacts | None = None,
        analyses: Mapping[str, AttributeAnalysis] | None = None,
        current: SourceFacts | None = None,
    ) -> None:
        """`previous` 와 `analyses` 는 앞의 분석기가 읽은 소스와 그 결과입니다.

        셋 가운데 하나라도 없으면 다시 쓰지 않습니다.
        """
        self._previous = previous
        self._current = current
        self._analyses = analyses or {}
        #: 다시 쓴 속성과 새로 분석한 속성의 수입니다.
        self.reused = 0
        self.analyzed = 0
        if previous is None or current is None or previous.context != current.context:
            self._analyses = {}
            return
        changed = sorted(previous.names ^ current.names)
        #: 새로 생기거나 없어진 이름을 찾는 정규식입니다.
        self._changed_name = re.compile(rf"\b(?:{'|'.join(map(re.escape, changed))})\b") if changed else None

    def lookup(self, name: str, definitions: Sequence[UserDefinition]) -> AttributeAnalysis | None:
        """속성을 앞에서 분석한 결과입니다. 다시 쓸 수 없으면 `None` 입니다."""
        found = self._analyses.get(name)
        moved = self._moved_lines(name) if found is not None else None
        if moved is None:
            self.analyzed += 1
            return None
        self.reused += 1
        info = _shifted(found.info, moved)
        # 앞의 결과에 있는 클래스와 상품은 그때 임포트한 모듈의 것이므로 지금의 것으로 바꿉니다.
        info.return_type = return_annotation(definitions[0].function)
        info.products = case_products(definitions)
        return found._replace(info=info)

    def _moved_lines(self, name: str) -> int | None:
        """정의가 옮겨 간 줄의 수입니다. 소스가 달라졌으면 `None` 입니다."""
        old = self._previous.definitions.get(name, ())
        new = self._current.definitions.get(name, ())
        if not old or [_identity(item) for item in old] != [_identity(item) for item in new]:
            return None
        if self._changed_name is not None and any(self._changed_name.search(source.text) for _, source in new):
            return None
        # 정의가 여럿이면 결과에는 여러 정의의 줄 번호가 섞여 있습니다. 옮겨 간 거리가 모두 같아야 옮길 수 있습니다.
        moved = {after.start - before.start for (_, before), (_, after) in zip(old, new, strict=True)}
        return moved.pop() if len(moved) == 1 else None


def _identity(item: tuple[Any, _DefinitionSource]) -> tuple[Any, str, str]:
    products, source = item
    return products, source.file, source.text


def _shifted(info: AttributeInfo, lines: int) -> AttributeInfo:
    """줄 번호를 `lines` 만큼 옮긴 사본입니다."""
    return dataclasses.replace(
        info,
        start_line=info.start_line + lines,
        return_slot_calls=[(line + lines, form) for line, form in info.return_slot_calls],
        operated_return_slots=[(name, line + lines) for name, line in info.operated_return_slots],
        wrong_calls=[(line + lines, kind, form) for line, kind, form in info.wrong_calls],
    )
