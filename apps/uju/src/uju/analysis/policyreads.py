"""정의가 계약의 어느 필드를 읽는지 소스에서 찾습니다.

이웃한 계약의 값을 다시 쓸 수 있는지 정할 때와, 실행하기 전에 계약 파일에 빠진 필드가 있는지 볼 때 씁니다.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping

from .astscope import parameter_names
from .info import NAN_DEFAULT, NO_DEFAULT, AttributeInfo, FieldReads, PolicyFieldReads

#: 이름을 받아 계약 필드 하나를 읽는 프레임워크 메서드입니다.
POLICY_FIELD_METHODS = frozenset({"policy_field"})


def string_prefix(node: ast.AST) -> str | None:
    """문자열 식의 리터럴 앞부분입니다. `"fund_" + str(i)` 와 `f"fund_{i}"` 는 `fund_` 입니다."""
    match node:
        case ast.Constant(value=str(text)) | ast.JoinedStr(values=[ast.Constant(value=str(text)), *_]):
            return text
        case ast.BinOp(left=left, op=ast.Add()):
            return string_prefix(left)
    return None


def _is_policy(node: ast.AST) -> bool:
    match node:
        case ast.Attribute(value=ast.Name(id="self"), attr="policy"):
            return True
    return False


def _names_in(node: ast.AST) -> set[str]:
    return {name.id for name in ast.walk(node) if isinstance(name, ast.Name)}


def _default_kind(default: ast.expr | None) -> str | None:
    """기본값이 문자열이면 `text`, 수이면 `number` 입니다. 알 수 없으면 `None` 입니다."""
    match default:
        case ast.Constant(value=str()):
            return "text"
        case ast.Constant(value=bool()):
            return None
        case ast.Constant(value=int() | float()) | ast.Call(func=ast.Name(id="float"), args=[ast.Constant()]):
            return "number"
    return None


def _default_label(default: ast.expr | None) -> str:
    """기본값의 표기입니다(`info.FieldReads.defaults`)."""
    match default:
        case None:
            return NO_DEFAULT
        case ast.Call(func=ast.Name(id="float"), args=[ast.Constant(value=str(text))]) if text.strip().lower() == "nan":
            return NAN_DEFAULT
        case ast.Attribute(value=ast.Name(), attr="nan" | "NaN"):
            return NAN_DEFAULT
        case ast.Constant(value=value):
            return repr(value)
    return ast.unparse(default)


class _PolicyReadScanner(ast.NodeVisitor):
    def __init__(self, arguments: Collection[str], name_taking_helpers: Collection[str], aliases: Collection[str]):
        #: 함수의 인자와, 인자로 계산한 지역 변수입니다.
        self.arguments = arguments
        self.name_taking_helpers = name_taking_helpers
        #: `row = self.policy` 로 계약을 받은 지역 변수입니다.
        self.aliases = aliases
        self.names: set[str] = set()
        self.prefixes: set[str] = set()
        self.parameterized = False
        self.opaque = False
        self.kinds: defaultdict[str, set[str]] = defaultdict(set)
        self.defaults: defaultdict[str, set[str]] = defaultdict(set)

    def result(self) -> FieldReads:
        return FieldReads(
            names=frozenset(self.names),
            prefixes=frozenset(self.prefixes),
            opaque=self.opaque,
            parameterized=self.parameterized,
            kinds={field: min(kinds) for field, kinds in self.kinds.items() if len(kinds) == 1},
            defaults={field: tuple(sorted(labels)) for field, labels in self.defaults.items()},
        )

    def _resolves(self, selector: ast.expr) -> bool:
        """필드 이름으로 쓴 식이 리터럴이거나 리터럴로 시작하면 기록하고 참을 반환합니다."""
        if isinstance(selector, ast.Constant) and isinstance(selector.value, str):
            self.names.add(selector.value)
            return True
        prefix = string_prefix(selector)
        if prefix:
            self.prefixes.add(prefix)
        return bool(prefix)

    def _comes_from_argument(self, selector: ast.expr) -> bool:
        return not _names_in(selector).isdisjoint(self.arguments)

    def _read(self, selector: ast.expr, default: ast.expr | None) -> None:
        """필드 하나를 읽는 식을 기록합니다."""
        if not self._resolves(selector):
            if self._comes_from_argument(selector):
                self.parameterized = True
            else:
                self.opaque = True
        if isinstance(selector, ast.Constant) and isinstance(selector.value, str):
            self.defaults[selector.value].add(_default_label(default))
            kind = _default_kind(default)
            if kind is not None:
                self.kinds[selector.value].add(kind)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        if _is_policy(node.value) or (isinstance(node.value, ast.Name) and node.value.id in self.aliases):
            self._read(node.slice, None)
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        match node:
            case ast.Call(func=ast.Attribute(value=ast.Name(id="self"), attr=method)) if method in POLICY_FIELD_METHODS:
                if node.args and not isinstance(node.args[0], ast.Starred):
                    defaults = (keyword.value for keyword in node.keywords if keyword.arg == "default")
                    self._read(node.args[0], next(defaults, None))
                else:
                    self.opaque = True
            case ast.Call(func=ast.Attribute(attr=called) | ast.Name(id=called)) if called in self.name_taking_helpers:
                # 어느 인자가 필드 이름인지는 모릅니다. 하나라도 이름으로 읽히면 그것이 필드 이름이라고 봅니다.
                resolved = [self._resolves(argument) for argument in node.args]
                if not any(resolved):
                    if any(self._comes_from_argument(argument) for argument in node.args):
                        self.parameterized = True
                    else:
                        self.opaque = True
        self.generic_visit(node)


def _derived_names(tree: ast.AST, start: set[str]) -> set[str]:
    """`start` 의 이름으로 계산한 지역 변수를 대입을 따라 모두 모읍니다. `start` 도 포함합니다."""
    assignments: list[tuple[set[str], set[str]]] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            assignments.append((_names_in(node.value), set().union(*map(_names_in, targets))))
    derived = set(start)
    while True:
        found = set().union(*(targets for used, targets in assignments if used & derived)) - derived
        if not found:
            return derived
        derived |= found


def scan_policy_reads(tree: ast.AST, name_taking_helpers: Collection[str] = ()) -> FieldReads:
    """소스에서 `self.policy_field(…)` 와 `self.policy[…]` 를 찾습니다.

    `name_taking_helpers` 는 필드 이름을 인자로 받는 메서드입니다. 그 메서드를 부르는 곳에서 필드 이름을 읽습니다.
    """
    arguments: set[str] = set()
    aliases: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            arguments |= parameter_names(node.args)
        elif isinstance(node, ast.Assign) and _is_policy(node.value):
            aliases.update(target.id for target in node.targets if isinstance(target, ast.Name))
    scanner = _PolicyReadScanner(_derived_names(tree, arguments - {"self"}), name_taking_helpers, aliases)
    scanner.visit(tree)
    return scanner.result()


def policy_field_readers(attributes: Mapping[str, AttributeInfo], names: Iterable[str]) -> PolicyFieldReads:
    """속성마다 읽는 필드를 필드마다 읽는 속성으로 바꿉니다."""
    return PolicyFieldReads.merge(
        [
            PolicyFieldReads(
                {field: (name,) for field in reads.names},
                {prefix: (name,) for prefix in reads.prefixes},
                (name,) if reads.opaque else (),
                dict(reads.kinds),
                dict(reads.defaults),
            )
            for name in names
            if name in attributes
            for reads in [attributes[name].policy_fields]
        ]
    )
