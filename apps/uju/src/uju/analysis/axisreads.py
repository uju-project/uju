"""시간 배열이나 투영 지평선을 벗어날 수 있는 시점에서 시간 메서드를 읽는 곳을 찾습니다."""

from __future__ import annotations

import ast
import builtins
import copy
import enum
import math
import sys
from collections.abc import Iterable, Iterator, Mapping
from typing import Any, NamedTuple

from ..callforms import time_call_argument
from ..definitions import DefinitionKind
from ..timeaxis import AxisPoint
from .info import AttributeInfo
from .selfreads import SelfReads
from .timeindex import TimeIndexScope


class TimeRead(NamedTuple):
    """`reader` 가 시간 메서드 `target` 을 시점 식 `index` 에서 읽습니다."""

    reader: str
    target: str
    index: str


def always_overflowing(
    attributes: Mapping[str, AttributeInfo], names: Iterable[str], axis_length: int
) -> list[TimeRead]:
    """`names` 의 정의에서 시점이 시간 배열의 길이를 언제나 넘는 읽기를 이름 순서로 모읍니다.

    시점의 가장 작은 값이 길이 이상이면 넘습니다. `self.X(t + 1200)` 은 `t` 가 0 일 때도 1200 입니다. 가장 작은 값을
    모르는 읽기는 넣지 않습니다.
    """
    found = set()
    for name in names:
        info = attributes[name]
        tree = info.tree()
        scope = TimeIndexScope(tree, record=info.return_type)
        for target, index, _ in _time_reads(tree, attributes):
            if scope.least(index) >= axis_length:
                found.add(TimeRead(name, target, ast.unparse(index)))
    return sorted(found)


class TimeForm(enum.Enum):
    """엔진이 시점을 적은 꼴로 가르는 세 갈래입니다(`uju.compiler.schedule`).

    엔진은 `t` 로 적은 시점과 `FIXED` 를 투영 지평선 안으로 봅니다. `FREE` 를 읽는 뒤의 층이 있을 때만 읽히는 층을
    만기까지 계산합니다.
    """

    #: `t` 를 적은 시점입니다.
    BY_T = enum.auto()
    #: 정수, 평가 시점의 프로퍼티, 이 둘에서 정수를 뺀 시점입니다.
    FIXED = enum.auto()
    #: 그 밖의 시점입니다. `self.term_months - 1` 이 그렇습니다.
    FREE = enum.auto()


class HorizonRead(NamedTuple):
    """시간 메서드 `target` 을 읽는 곳 하나를 투영 지평선에서 본 것입니다."""

    target: str
    form: TimeForm
    #: `BY_T`: `시점 - t` 의 최댓값입니다. 읽는 곳을 감싼 조건을 보고 구한 값과 보지 않고 구한 값입니다.
    ahead: float = 0
    ahead_unguarded: float = 0
    #: `FIXED`: 평가 시점에서 센 달 수의 상한입니다. 정수 시점은 평가 시점을 0 으로 보고 셉니다. 값을 모르면 무한대입니다.
    offset: float = 0
    #: `FIXED`: 평가 시점의 프로퍼티로 적었는지입니다.
    from_origin: bool = False

    @property
    def can_be_ahead(self) -> bool:
        """시간 메서드가 읽을 때, 엔진이 `t` 보다 뒤일 수 있다고 보는 시점인지입니다.

        엔진은 그런 시점에서 읽히는 메서드를 앞의 층에서 먼저 계산합니다. 감싼 조건은 `t` 를 정수와 견주는 것만 알고,
        0 이하인 정수는 언제나 `t` 이하로 봅니다.
        """
        if self.form is TimeForm.BY_T:
            return self.ahead_unguarded > 0
        return self.form is TimeForm.FREE or self.from_origin or self.offset > 0


def horizon_reads(
    info: AttributeInfo, attributes: Mapping[str, AttributeInfo], *, origin: AxisPoint | None = None
) -> list[HorizonRead]:
    """정의가 시점을 적어 시간 메서드를 읽는 곳을 엔진이 보는 꼴로 나눕니다. `origin` 은 모델이 선언한 평가 시점입니다.

    상품마다 정의가 다르면 정의마다 따로 보고 모읍니다.
    """
    module = sys.modules.get(info.module)
    names = {} if module is None else vars(module)
    found = []
    for definition in info.tree().body:
        tree = ast.Module([definition], type_ignores=[])
        forms = _TimeForms(tree, info.return_type, names, origin)
        found += [forms.read(target, index, call) for target, index, call in _time_reads(tree, attributes)]
    return found


#: 엔진이 빌드할 때 값을 아는 식이 아닙니다.
_NOT_STATIC = object()
#: 엔진은 값을 알지만 여기서는 찾지 못한 이름입니다. 함수 안에서 만든 모델 클래스가 바깥 함수의 변수를 읽을 때입니다.
_UNSEEN = object()


class _TimeForms:
    """정의 하나에서 시점 식의 꼴을 엔진처럼 정합니다(`uju.compiler.schedule` 의 `_within_horizon`).

    엔진이 `FREE` 로 보지 않는 시점을 `FREE` 로 적으면 읽히는 층을 만기까지 계산한다고 잘못 믿게 됩니다. 그래서 엔진처럼
    모듈의 정수 상수(`N`, `sizes.N`, `Step.TEN`)를 정수로 보고, `int(10)` 이나 `2 * 5` 는 `FREE` 로 봅니다.
    """

    def __init__(self, tree: ast.Module, record: Any, names: Mapping[str, Any], origin: AxisPoint | None) -> None:
        self._guarded = TimeIndexScope(tree, record=record)
        #: 엔진처럼 감싼 조건과 Record 필드의 값을 보지 않습니다.
        self._plain = TimeIndexScope(tree)
        self._local = {
            node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store)
        }
        self._local |= {node.arg for node in ast.walk(tree) if isinstance(node, ast.arg)}
        self._names = names
        self._origin = origin

    def read(self, target: str, index: ast.expr, call: ast.Call) -> HorizonRead:
        if _mentions_t(index):
            # 엔진은 `t - LAG` 의 모듈 상수 `LAG` 를 압니다.
            known = _StaticNumbers(self._static).visit(copy.deepcopy(index))
            ahead = min(self._guarded.relation(index, call)[1], self._guarded.relation(known, call)[1])
            return HorizonRead(target, TimeForm.BY_T, ahead=ahead, ahead_unguarded=self._plain.relation(known)[1])
        fixed = self._fixed_time(index)
        if fixed is None:
            return HorizonRead(target, TimeForm.FREE)
        return HorizonRead(target, TimeForm.FIXED, offset=fixed[0], from_origin=fixed[1])

    def _fixed_time(self, index: ast.expr) -> tuple[float, bool] | None:
        """엔진이 지평선 안으로 보는 시점이면 평가 시점에서 센 달 수와, 평가 시점으로 적었는지입니다. 아니면 `None` 입니다.

        `calc_origin = "start - 12"` 이면 `self.start` 는 평가 시점보다 12 달 뒤입니다.
        """
        match index:
            case ast.Attribute(value=ast.Name(id="self"), attr=name) if (
                self._origin is not None and name == self._origin.name
            ):
                return -self._origin.offset, True
            case ast.BinOp(left=left, op=ast.Sub(), right=right):
                start, step = self._fixed_time(left), self._integer(right)
                return None if start is None or step is None else (_minus(start[0], step), start[1])
        time = self._integer(index)
        return None if time is None else (time, False)

    def _integer(self, index: ast.expr) -> float | None:
        """정수나 정수의 뺄셈으로 적은 시점의 값입니다. 다른 꼴이면 `None`, 값을 모르는 정수이면 무한대입니다."""
        if isinstance(index, ast.BinOp) and isinstance(index.op, ast.Sub):
            start, step = self._integer(index.left), self._integer(index.right)
            return None if start is None or step is None else _minus(start, step)
        value = self._static(index)
        if value is _UNSEEN:
            return math.inf
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    def _static(self, node: ast.expr) -> Any:
        """엔진이 빌드할 때 아는 값입니다(`uju.ir.parse`). 상수, 모듈의 이름 `N`, 그 이름의 속성 `sizes.N` 입니다."""
        match node:
            case ast.Constant(value=value):
                return value
            case ast.Name(id=name):
                if name in self._local:
                    return _NOT_STATIC
                return self._names[name] if name in self._names else getattr(builtins, name, _UNSEEN)
            case ast.Attribute(value=owner, attr=name):
                holder = self._static(owner)
                return holder if holder is _NOT_STATIC or holder is _UNSEEN else getattr(holder, name, _NOT_STATIC)
        return _NOT_STATIC


def _minus(start: float, step: float) -> float:
    """`start - step` 입니다. 하나라도 모르는 값이면 무한대입니다."""
    return math.inf if math.isinf(start) or math.isinf(step) else start - step


class _StaticNumbers(ast.NodeTransformer):
    """식에서 값을 아는 이름을 수로 바꿉니다."""

    def __init__(self, static: Any) -> None:
        self._static = static

    def visit_Name(self, node: ast.Name) -> ast.expr:
        return self._number(node)

    def visit_Attribute(self, node: ast.Attribute) -> ast.expr:
        return self._number(node)

    def _number(self, node: ast.expr) -> ast.expr:
        value = self._static(node)
        if isinstance(value, bool) or not isinstance(value, int | float):
            return node
        return ast.copy_location(ast.Constant(int(value) if isinstance(value, int) else float(value)), node)


def _time_reads(tree: ast.AST, attributes: Mapping[str, AttributeInfo]) -> Iterator[tuple[str, ast.expr, ast.Call]]:
    """정의의 소스 `tree` 가 부르는 시간 메서드의 이름과 시점 식과 그 호출입니다."""
    for target, call in SelfReads(tree).calls:
        index = time_call_argument(call)
        if index is not None and target in attributes and attributes[target].kind is DefinitionKind.TIME_METHOD:
            yield target, index, call


def _mentions_t(index: ast.expr) -> bool:
    return any(isinstance(node, ast.Name) and node.id == "t" for node in ast.walk(index))
