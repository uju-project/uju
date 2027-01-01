"""시간 메서드가 다른 시간 메서드를 어느 시점에서 읽는지 나눕니다."""

from __future__ import annotations

import ast
import functools
from typing import Any

from ..callforms import time_call_argument
from ..timeaxis import Direction
from .astscope import definition_node
from .info import IndexedRead
from .timeindex import TimeIndexScope


class TimeReads:
    """정의 하나가 부르는 모델 속성을 시점에 따라 나눈 결과입니다."""

    def __init__(self, name: str, tree: ast.AST, *, takes_time: bool, record: Any = None) -> None:
        """`takes_time` 은 정의가 시간 메서드인지입니다. `record` 의 뜻은 :class:`TimeIndexScope` 와 같습니다."""
        self.name = name
        self.tree = tree
        self.takes_time = takes_time
        self.record = record
        #: 같은 시점에서 읽습니다.
        self.strong: set[str] = set()
        #: 다른 시점에서 읽거나 시점을 알 수 없습니다.
        self.weak: set[str] = set()
        self.future: set[str] = set()
        self.past: set[str] = set()
        #: `t` 와 같을 수 있는 시점에서 읽습니다.
        self.same_step: list[IndexedRead] = []
        self.own_future = False
        self.own_past = False
        self.reads_time = False
        self.reads_ahead = False

    @functools.cached_property
    def _scope(self) -> TimeIndexScope:
        return TimeIndexScope(self.tree, record=self.record)

    @functools.cached_property
    def _unconditional(self) -> set[int]:
        return unconditional_calls(self.tree)

    @property
    def direction(self) -> Direction:
        if not self.reads_time:
            return Direction.NONE
        # 자기 앞 시점을 읽으면 앞 시점부터 계산해야 합니다. 그때 다른 속성의 뒤 시점은 그 속성을 먼저 계산해서
        # 읽습니다.
        return Direction.BACKWARD if self.reads_ahead and not self.own_past else Direction.FORWARD

    def add(self, target: str, call: ast.Call) -> None:
        """`self.<target>(…)` 호출 하나를 더합니다."""
        if not self.takes_time:
            # 프로퍼티가 시점을 정해 읽는 시간 메서드는 그 메서드를 모두 계산한 뒤에 읽어야 합니다.
            (self.weak if call.args or call.keywords else self.strong).add(target)
            return
        index = time_call_argument(call)
        if index is None or (isinstance(index, ast.Name) and index.id == "t"):
            self.reads_time = True
            (self.weak if index is None else self.strong).add(target)
            return
        self.weak.add(target)
        low, high = self._scope.relation(index, call)
        if self._scope.depends_on_t(index):
            self.reads_time = True
            self.reads_ahead = self.reads_ahead or _adds_to_t(index)
            if target == self.name:
                # 앞인지 뒤인지 알 수 없으면 둘 다로 봅니다. 그런 정의는 어느 방향으로도 계산할 수 없습니다.
                self.own_future = self.own_future or high >= 0
                self.own_past = self.own_past or low <= 0
                self.reads_ahead = self.reads_ahead or low >= 1
                return
            certain = True
        elif target == self.name:
            return
        else:
            # `X(1)` 과 조건 없이 실행되는 `X(self.K)` 는 `t` 가 그 시점에 이르기 전에도 읽습니다. 조건 안에 있으면 이미
            # 계산한 시점만 읽는지 알 수 없습니다. 그때는 C 엔진이 실행할 때 순서를 검사합니다.
            certain = _is_constant(index) or id(call) in self._unconditional
        if low <= 0 <= high:
            self.same_step.append(IndexedRead(target, ast.unparse(index), low, high))
        if certain and high > 0:
            self.future.add(target)
        if certain and low < 0:
            self.past.add(target)

    def add_followed(self, target: str, call: ast.Call) -> None:
        """`self` 를 받은 다른 함수 안의 `self.<target>(…)` 호출을 더합니다.

        그 함수의 인자를 모르므로 시점도 모릅니다.
        """
        if target == self.name:
            return
        self.weak.add(target)
        if self.takes_time:
            index = ast.unparse(call.args[0]) if call.args else ""
            self.same_step.append(IndexedRead(target, index, float("-inf"), float("inf")))


def _adds_to_t(index: ast.expr) -> bool:
    """`t + …` 를 적은 식인지 봅니다. `int(t + 1)` 처럼 다른 식 안에 있어도 됩니다."""
    for node in ast.walk(index):
        match node:
            case ast.BinOp(left=ast.Name(id="t"), op=ast.Add()) | ast.BinOp(op=ast.Add(), right=ast.Name(id="t")):
                return True
    return False


def _is_constant(index: ast.expr) -> bool:
    """정수 리터럴만으로 계산하는 식인지 봅니다."""
    match index:
        case ast.Constant(value=int(value)):
            return not isinstance(value, bool)
        case ast.UnaryOp(operand=operand):
            return _is_constant(operand)
        case ast.BinOp(left=left, right=right):
            return _is_constant(left) and _is_constant(right)
        case ast.Call(func=ast.Name(id="int" | "min" | "max"), args=[_, *_] as arguments, keywords=[]):
            return all(map(_is_constant, arguments))
    return False


#: 안에 든 식을 실행하지 않을 수 있는 식입니다.
_CONDITIONAL_EXPRESSIONS = (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
#: 다음 문장을 실행하지 않게 할 수 있는 문장입니다.
_EXITS = (ast.Return, ast.Raise, ast.Break, ast.Continue)


def unconditional_calls(tree: ast.Module) -> set[int]:
    """정의를 실행할 때마다 반드시 실행하는 호출의 `id` 입니다. 가지, 루프, 먼저 끝날 수 있는 문장의 뒤는 뺍니다."""
    function = definition_node(tree)
    found: set[int] = set()

    def collect(node: ast.AST) -> None:
        match node:
            case ast.IfExp(test=always):
                collect(always)
                return
            case ast.BoolOp(values=[always, *_]):
                collect(always)
                return
        if isinstance(node, _CONDITIONAL_EXPRESSIONS):
            return
        if isinstance(node, ast.Call):
            found.add(id(node))
        for child in ast.iter_child_nodes(node):
            collect(child)

    for statement in function.body if function is not None else ():
        if isinstance(statement, (ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Expr, ast.Return)):
            collect(statement)
        if any(isinstance(node, _EXITS) for node in ast.walk(statement)):
            break
    return found
