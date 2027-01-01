"""분석기를 만들지 않고 모델 클래스의 정의를 읽습니다.

분석기가 거부하는 정의(예: 반환 타입 주석이 없는 정의)도 목록에 들어 있으므로, 분석기를 만들기 전에 하는 점검
(`uju.analysis.staticgates`)이 이 목록을 씁니다.
"""

from __future__ import annotations

import ast
import dataclasses
import functools
import inspect
import weakref
from typing import Any

from ..cases import case_functions
from ..definitions import DefinitionKind, TimeMethodCache
from ..frameworknames import model_classes
from ..sourcetree import parse_source
from .astscope import definition_node


@dataclasses.dataclass(frozen=True)
class ModelDefinition:
    """모델 클래스의 정의 하나입니다. `@case` 로 상품마다 정의하면 이름이 같은 정의가 여럿입니다."""

    name: str
    kind: DefinitionKind
    #: 데코레이터를 벗긴 함수입니다.
    func: Any
    #: 데코레이터부터의 소스입니다. 소스를 읽지 못하면 빈 문자열입니다.
    source: str
    #: 소스 파일에서 정의가 시작하는 줄입니다. 소스를 읽지 못하면 0 입니다.
    start_line: int

    def node(self) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
        """소스를 파싱한 함수입니다. 소스가 없거나 파싱하지 못하면 `None` 입니다."""
        try:
            return definition_node(parse_source(self.source))
        except SyntaxError:
            return None

    def file_line(self, line: int) -> int:
        """정의 소스 안의 줄 번호를 소스 파일의 줄 번호로 바꿉니다."""
        return line + max(self.start_line, 1) - 1


#: 클래스마다 읽은 정의입니다. 점검마다 소스를 다시 읽으면 큰 모델에서 몇 초씩 걸립니다.
_DEFINITIONS: weakref.WeakKeyDictionary[type, tuple[ModelDefinition, ...]] = weakref.WeakKeyDictionary()


def model_definitions(model_cls: type) -> tuple[ModelDefinition, ...]:
    """모델 클래스의 공개 프로퍼티와 시간 메서드 전부입니다. 상속한 이름은 MRO 에서 앞선 클래스의 정의입니다."""
    if model_cls not in _DEFINITIONS:
        _DEFINITIONS[model_cls] = tuple(_read_definitions(model_cls))
    return _DEFINITIONS[model_cls]


def _read_definitions(model_cls: type) -> list[ModelDefinition]:
    kinds = {functools.cached_property: DefinitionKind.PROPERTY, TimeMethodCache: DefinitionKind.TIME_METHOD}
    found: list[ModelDefinition] = []
    seen: set[str] = set()
    for cls in model_classes(model_cls):
        for name, member in vars(cls).items():
            kind = next((kind for member_type, kind in kinds.items() if isinstance(member, member_type)), None)
            if name.startswith("_") or name in seen or kind is None:
                continue
            seen.add(name)
            for _, func in case_functions(member.func):
                try:
                    lines, start_line = inspect.getsourcelines(func)
                except (TypeError, OSError):
                    lines, start_line = [], 0
                found.append(ModelDefinition(name, kind, func, "".join(lines), start_line))
    return found
