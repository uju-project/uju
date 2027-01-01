"""모델 IR 의 노드입니다. IR 은 정의 하나를 실행하지 않고 파싱한 결과입니다.

파서(:mod:`uju.ir.parse`)가 정의 본문의 AST 를 이 노드로 바꿉니다. 의존 그래프(:mod:`uju.ir.graph`), 해석기
(:mod:`uju.ir.interpret`), 컴파일러(:mod:`uju.compiler`)는 모델 소스를 다시 읽지 않고 이 노드만 읽습니다. 노드는 바뀌지
않고, 소스 파일의 줄 번호를 가집니다.
"""

from __future__ import annotations

import contextlib
import dataclasses
import enum
import functools
import re
from collections.abc import Iterator
from typing import Any

from ..definitions import DefinitionKind, ParsedReturnType


class IndexForm(enum.Enum):
    """모델 읽기의 시점을 적은 방법입니다. 의존 그래프가 이것으로 강한 의존과 약한 의존, 시간 방향을 정합니다."""

    #: `self.X` 처럼 시점이 없습니다.
    NONE = "none"
    #: `self.X(t)` 입니다.
    T = "t"
    #: `self.X(t ± 정수)` 입니다. `int(t ± 정수)` 도 같습니다. 정수는 :attr:`ModelRead.offset` 입니다.
    SHIFT = "shift"
    #: t 에 따라 정해지는 그 밖의 식입니다. `max(t - 12, 0)` 이나 `nxt = t + 1` 의 `nxt` 가 그렇습니다.
    T_EXPR = "t_expr"
    #: t 와 무관한 식입니다. `self.X(0)` 과 프로퍼티 안의 읽기가 그렇습니다.
    FIXED = "fixed"


@dataclasses.dataclass(frozen=True, slots=True)
class Node:
    """모든 노드의 부모입니다."""

    #: 소스 파일의 줄 번호입니다. 1 부터 셉니다.
    line: int


# =============================================================================
# 값
# =============================================================================


@dataclasses.dataclass(frozen=True, slots=True)
class Const(Node):
    """소스에 적힌 상수입니다. 정수, 실수, 문자, bool, `None` 입니다."""

    value: Any


@dataclasses.dataclass(frozen=True, slots=True)
class Local(Node):
    """지역 이름입니다. 본문에서 대입하는 이름, `for` 변수, 시간 메서드의 `t` 입니다."""

    name: str


@dataclasses.dataclass(frozen=True, slots=True)
class Global(Node):
    """모듈 전역의 값입니다. 파싱할 때 정의가 있는 모듈에서 찾습니다."""

    #: 소스에 적힌 이름입니다(`sizes.NUM_FUNDS`, `enums.Product.UL`, `records.State`).
    name: str
    value: Any = dataclasses.field(compare=False)


@dataclasses.dataclass(frozen=True, slots=True)
class Unary(Node):
    """단항 연산 `-`, `+`, `not` 입니다."""

    op: str
    operand: Node


@dataclasses.dataclass(frozen=True, slots=True)
class Binary(Node):
    """이항 산술 `+ - * / // % **` 입니다."""

    op: str
    left: Node
    right: Node


@dataclasses.dataclass(frozen=True, slots=True)
class Compare(Node):
    """비교 `== != < <= > >=` 하나입니다. `a < b < c` 같은 연쇄 비교는 받지 않습니다."""

    op: str
    left: Node
    right: Node


@dataclasses.dataclass(frozen=True, slots=True)
class Logic(Node):
    """`and`, `or` 입니다. 값은 파이썬과 같이 마지막으로 계산한 피연산자입니다."""

    op: str
    values: tuple[Node, ...]


@dataclasses.dataclass(frozen=True, slots=True)
class Choose(Node):
    """조건식 `body if test else orelse` 입니다."""

    test: Node
    body: Node
    orelse: Node


@dataclasses.dataclass(frozen=True, slots=True)
class Slice(Node):
    """첨자 안의 `lower:upper:step` 입니다. 적지 않은 것은 `None` 입니다."""

    lower: Node | None
    upper: Node | None
    step: Node | None


@dataclasses.dataclass(frozen=True, slots=True)
class Whole(Node):
    """첨자 안의 `...` 입니다."""


@dataclasses.dataclass(frozen=True, slots=True)
class Index(Node):
    """배열의 첨자 `value[items]` 입니다."""

    value: Node
    items: tuple[Node, ...]
    #: 소스의 첨자가 튜플(`a[i, j]`)인지입니다.
    tuple_form: bool


@dataclasses.dataclass(frozen=True, slots=True)
class Field(Node):
    """Record 의 필드 `value.name` 입니다."""

    value: Node
    name: str


@dataclasses.dataclass(frozen=True, slots=True)
class Pack(Node):
    """튜플입니다. `np.zeros((a, b))` 처럼 호출의 인자에만 있습니다."""

    items: tuple[Node, ...]


@dataclasses.dataclass(frozen=True, slots=True)
class Text(Node):
    """f-string 입니다. 실패 메시지(:class:`Fail`)와 입력 읽기의 인자에만 있습니다."""

    #: 문자열이나 `(값, 변환, 서식)` 입니다. 변환은 `ast.FormattedValue.conversion` 의 값이고, 서식은 없으면 `None`
    #: 입니다.
    parts: tuple[Any, ...]


# =============================================================================
# 읽기
# =============================================================================


@dataclasses.dataclass(frozen=True, slots=True)
class ModelRead(Node):
    """모델 정의 읽기입니다. `self.X` 이거나 `self.X(index)` 입니다."""

    name: str
    #: 시점의 식입니다. 시점을 적지 않았으면 `None` 입니다.
    index: Node | None
    form: IndexForm
    #: :attr:`IndexForm.SHIFT` 의 정수입니다. `t - 1` 은 -1 입니다.
    offset: int | None = None
    #: `self.X(…)` 처럼 호출했는지입니다. `self.X` 와 `self.X()` 를 구분합니다.
    called: bool = False


@dataclasses.dataclass(frozen=True, slots=True)
class InputRead(Node):
    """입력 읽기입니다. `self.table_lookup(…)` 처럼 `Uju` 의 입력 메서드를 부릅니다."""

    method: str
    args: tuple[Node, ...]
    keywords: tuple[tuple[str, Node], ...]


@dataclasses.dataclass(frozen=True, slots=True)
class RunScalar(Node):
    """실행이 정하는 값 하나입니다. `self.scenario_id`, `self.valuation_year` 가 그렇습니다."""

    name: str


# =============================================================================
# 호출
# =============================================================================


@dataclasses.dataclass(frozen=True, slots=True)
class Call(Node):
    """함수 호출입니다. 부를 수 있는 함수는 :mod:`uju.ir.vocabulary` 에 있습니다."""

    #: 함수의 이름입니다(`uju.at`, `builtins.int`, `numpy.zeros`).
    function: str
    args: tuple[Node, ...]
    keywords: tuple[tuple[str, Node], ...]
    #: 부를 함수 객체입니다. 해석기가 씁니다.
    target: Any = dataclasses.field(compare=False)


@dataclasses.dataclass(frozen=True, slots=True)
class FunctionCall(Node):
    """모델이나 uju 가 모델의 문법으로 쓴 함수를 부르는 식입니다."""

    function: Function
    #: 매개변수마다 하나씩, 적힌 순서의 값입니다. 소스에 적지 않은 인자는 기본값입니다.
    args: tuple[Node, ...]


@dataclasses.dataclass(frozen=True, slots=True)
class Gather(Node):
    """`sum(value for var in range(start, stop, step) if test)` 처럼, 범위를 돌며 계산한 값을 하나로 모은 식입니다.

    `var` 는 `test` 와 `value` 안에서만 쓰는 이름이고, 본문이 대입하는 이름과 겹치지 않습니다.
    """

    #: 모으는 함수입니다. `builtins.sum`, `builtins.min`, `builtins.max`, `builtins.any`, `builtins.all` 이거나, 값을
    #: 차례로 담은 배열을 만드는 `numpy.array` 입니다.
    function: str
    var: str
    start: Node
    stop: Node
    step: Node
    #: 값을 모을지 정하는 조건입니다. 적지 않았으면 `None` 입니다.
    test: Node | None
    value: Node
    #: 모은 값이 없을 때의 `min` 과 `max` 입니다. 적지 않았으면 `None` 입니다.
    default: Node | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class ReturnSlot(Node):
    """`return_value()` 와 `return_value(records.X)` 입니다. 이 정의의 반환값을 쓰는 곳이고 0 으로 시작합니다."""

    record: type | None = dataclasses.field(compare=False)


# =============================================================================
# 문장
# =============================================================================


@dataclasses.dataclass(frozen=True, slots=True)
class Assign(Node):
    """대입입니다. 대상은 :class:`Local`, :class:`Index`, :class:`Field` 중 하나입니다."""

    target: Node
    value: Node


@dataclasses.dataclass(frozen=True, slots=True)
class AugAssign(Node):
    """`target op= value` 입니다."""

    target: Node
    op: str
    value: Node


@dataclasses.dataclass(frozen=True, slots=True)
class If(Node):
    """`if` 입니다. `elif` 는 `orelse` 안의 :class:`If` 하나입니다."""

    test: Node
    body: tuple[Node, ...]
    orelse: tuple[Node, ...]


@dataclasses.dataclass(frozen=True, slots=True)
class ForRange(Node):
    """`for var in range(start, stop, step)` 입니다. 소스에 적지 않은 시작은 0, 간격은 1 입니다."""

    var: str
    start: Node
    stop: Node
    step: Node
    body: tuple[Node, ...]


@dataclasses.dataclass(frozen=True, slots=True)
class While(Node):
    """`while` 입니다."""

    test: Node
    body: tuple[Node, ...]


@dataclasses.dataclass(frozen=True, slots=True)
class Break(Node):
    """`break` 입니다."""


@dataclasses.dataclass(frozen=True, slots=True)
class Return(Node):
    """`return` 입니다. 값이 없으면 `None` 이고, 그 정의의 값은 반환 타입의 0 입니다."""

    value: Node | None


@dataclasses.dataclass(frozen=True, slots=True)
class Effect(Node):
    """값을 쓰지 않는 호출입니다. 인자에 값을 적는 `put`, `carry_into`, `lane_put`, `self.grid_ref` 입니다."""

    call: Node


@dataclasses.dataclass(frozen=True, slots=True)
class Try(Node):
    """`try` 입니다. `body` 가 `catches` 의 예외로 중단되면 `handler` 를 실행합니다."""

    body: tuple[Node, ...]
    catches: tuple[type, ...] = dataclasses.field(compare=False)
    handler: tuple[Node, ...] = ()


@dataclasses.dataclass(frozen=True, slots=True)
class Fail(Node):
    """`raise error(message)` 입니다. 그 계약의 계산이 실패합니다."""

    error: type = dataclasses.field(compare=False)
    message: Node | None = None


@dataclasses.dataclass(frozen=True, slots=True)
class Guarded(Node):
    """`with np.errstate(…):` 입니다."""

    context: Call
    body: tuple[Node, ...]


# =============================================================================
# 노드 훑기
# =============================================================================


@functools.cache
def _kind_name(node_type: type) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", node_type.__name__).lower()


def kind_name(node: Node) -> str:
    """노드 종류의 snake_case 이름입니다(`ModelRead` → `model_read`). 종류마다의 메서드를 이 이름으로 찾습니다."""
    return _kind_name(type(node))


@functools.cache
def _field_names(node_type: type) -> tuple[str, ...]:
    # `dataclasses.fields` 는 부를 때마다 목록을 새로 만듭니다. 빌드 한 번이 이 함수를 수천만 번 부릅니다.
    return tuple(field.name for field in dataclasses.fields(node_type))


#: :func:`remembered_children` 안에서 :func:`children` 의 결과를 저장하는 사전입니다. 키는 노드의 id 이고 값은
#: (노드, 자식)입니다. 노드를 함께 저장하므로 그 id 를 다른 노드가 다시 쓰는 일이 없습니다.
_remembered: dict[int, tuple[Node, tuple[Node, ...]]] | None = None


@contextlib.contextmanager
def remembered_children() -> Iterator[None]:
    """이 안에서는 :func:`children` 이 노드마다 한 번만 자식을 찾습니다.

    C 소스를 만들 때는 같은 본문을 여러 번 훑으므로 빨라집니다. 저장한 결과는 나올 때 버립니다. 안에서 다시 들어가면
    바깥에서 저장한 것을 이어 씁니다.
    """
    global _remembered
    if _remembered is not None:
        yield
        return
    _remembered = {}
    try:
        yield
    finally:
        _remembered = None


def children(node: Node) -> tuple[Node, ...]:
    """노드의 자식을 필드 순서대로 반환합니다. 튜플 안의 노드도 자식입니다."""
    memo = _remembered
    if memo is not None:
        hit = memo.get(id(node))
        if hit is not None and hit[0] is node:
            return hit[1]
    found: list[Node] = []
    for name in _field_names(type(node)):
        value = getattr(node, name)
        if isinstance(value, Node):
            found.append(value)
        elif isinstance(value, tuple):
            for item in value:
                if isinstance(item, Node):
                    found.append(item)
                elif isinstance(item, tuple):
                    found.extend(part for part in item if isinstance(part, Node))
    result = tuple(found)
    if memo is not None:
        memo[id(node)] = (node, result)
    return result


def walk(roots: Node | tuple[Node, ...]) -> list[Node]:
    """노드와 그 아래의 모든 노드를 깊이 우선으로, 소스에 적힌 순서대로 반환합니다."""
    stack = list(reversed(roots)) if isinstance(roots, tuple) else [roots]
    found: list[Node] = []
    while stack:
        node = stack.pop()
        found.append(node)
        stack.extend(reversed(children(node)))
    return found


def base_of(node: Node) -> Node:
    """`x[i].F[j]` 의 `x` 처럼 인덱스와 필드를 모두 뗀 식입니다."""
    while isinstance(node, Index | Field):
        node = node.value
    return node


def selects_element(items: tuple[Node, ...]) -> bool:
    """첨자가 원소 하나를 고르는지입니다. 자르기나 `...` 이 있으면 거짓입니다."""
    return bool(items) and not any(isinstance(item, Slice | Whole) for item in items)


def assigned_names(body: tuple[Node, ...]) -> list[str]:
    """본문이 값을 대입하는 지역 이름입니다. `for` 변수도 셉니다. 여러 번 대입한 이름은 그 수만큼 있습니다."""
    found: list[str] = []
    for node in walk(body):
        match node:
            case Assign(target=Local(name=name)) | AugAssign(target=Local(name=name)) | ForRange(var=name):
                found.append(name)
    return found


def changed_names(body: tuple[Node, ...]) -> frozenset[str]:
    """본문이 `x[0] = v`, `x.F = v`, `x += v`, `put(x, 0, v)` 로 있던 값을 바꾸는 지역 이름 `x` 입니다."""
    found: set[str] = set()
    for node in walk(body):
        match node:
            case Assign(target=Local()):
                continue
            case Assign(target=target) | AugAssign(target=target) | Effect(call=Call(args=(target, *_))):
                if isinstance(base := base_of(target), Local):
                    found.add(base.name)
    return frozenset(found)


def keeps_kind(body: tuple[Node, ...], name: str, value: Node | None) -> bool:
    """`name = value` 가 배열을 대입할 때, 원소의 종류를 바꾸면 안 되는지입니다.

    본문이 원소를 바꾸는 배열이 그렇습니다. 정수 배열은 원소에 쓰는 실수의 소수점 아래를 버리는데, 실수 배열로 바꾸면
    그대로 남습니다. `value` 가 다른 이름이면 종류를 바꾼 배열은 그 이름이 가리키는 배열과 다른 배열이 됩니다.
    """
    changed = changed_names(body)
    return name in changed or (isinstance(value, Local) and value.name in changed)


def has_return(body: tuple[Node, ...]) -> bool:
    """본문에 `return` 이 있는지입니다."""
    return any(isinstance(node, Return) for node in walk(body))


def breaks_out(body: tuple[Node, ...]) -> bool:
    """본문을 감싼 루프를 끝내는 `break` 가 있는지입니다. 본문 안에 있는 루프의 `break` 는 세지 않습니다."""
    stack = list(body)
    while stack:
        node = stack.pop()
        if isinstance(node, Break):
            return True
        if not isinstance(node, ForRange | While):
            stack.extend(children(node))
    return False


# =============================================================================
# 정의
# =============================================================================


@dataclasses.dataclass(frozen=True, slots=True)
class Rejection:
    """모델 문법에 없는 코드 한 곳입니다."""

    #: 정의의 이름입니다.
    name: str
    path: str
    line: int
    #: 받지 않는 코드의 종류입니다.
    form: str
    #: 고치는 방법입니다.
    hint: str

    def describe(self) -> str:
        """`파일:줄 이름: 종류; 고치는 방법` 한 줄입니다."""
        return f"{self.path}:{self.line} {self.name}: {self.form}; {self.hint}"


@dataclasses.dataclass(frozen=True, slots=True, weakref_slot=True, eq=False, kw_only=True)
class Code:
    """본문이 있는 코드 하나의 IR 입니다. 정의이거나 함수입니다. 같은지는 객체로 비교합니다."""

    name: str
    body: tuple[Node, ...]
    #: 본문에서 대입하는 이름, 시간 메서드의 `t`, 함수의 매개변수입니다.
    locals: frozenset[str]
    path: str
    #: 데코레이터를 포함해 코드가 시작하는 줄입니다.
    start_line: int
    #: 모델 문법에 없는 코드입니다. 하나라도 있으면 계산할 수 없습니다. 부르는 함수의 것도 있습니다.
    rejections: tuple[Rejection, ...] = ()

    @property
    def is_time_method(self) -> bool:
        return False


@dataclasses.dataclass(frozen=True, slots=True, eq=False, kw_only=True)
class Definition(Code):
    """모델 정의 하나입니다."""

    kind: DefinitionKind
    #: `@case(…)` 에 적은 상품입니다. `@case.default` 는 빈 튜플이고 `@case` 가 없으면 `None` 입니다.
    products: tuple | None
    #: 반환 주석을 읽은 결과입니다. 모양을 알 수 없는 주석이면 `None` 입니다.
    returns: ParsedReturnType | None

    @property
    def is_time_method(self) -> bool:
        return self.kind is DefinitionKind.TIME_METHOD

    def input_reads(self) -> list[InputRead]:
        """본문의 입력 읽기입니다. 컴파일러는 입력 읽기를 이 목록에서의 위치로 가리킵니다."""
        return [node for node in walk(self.body) if isinstance(node, InputRead)]


#: 컴파일러가 함수의 반환값을 담는 지역 이름입니다. 예약어이므로 본문의 이름과 겹치지 않습니다.
RESULT = "return"


@dataclasses.dataclass(frozen=True, slots=True, eq=False, kw_only=True)
class Function(Code):
    """정의가 부르는 함수 하나입니다. 인자만 읽으므로 같은 인자에는 언제나 같은 값을 돌려줍니다."""

    parameters: tuple[str, ...]
    #: 파이썬 함수입니다. 해석기가 부르고, 컴파일러는 이 객체로 같은 함수인지 봅니다.
    target: Any

    @property
    def returned(self) -> list[Node]:
        """`return` 마다의 값입니다."""
        return [node.value for node in walk(self.body) if isinstance(node, Return) and node.value is not None]
