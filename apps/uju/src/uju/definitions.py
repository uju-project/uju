"""모델 정의가 실행되는 문맥입니다: 반환 주석 해석, 반환값 `return_value()`, 시간 메서드 캐시.

메타클래스(`uju.meta.UjuMeta`)는 클래스를 만들 때 공개 정의마다 반환 주석을 한 번만 해석합니다(:func:`return_type_of`).
프로퍼티는 :func:`with_return_type` 을 거쳐 `functools.cached_property` 가 되고, `(self, t)` 시간 메서드는
:class:`TimeMethodCache` 가 됩니다. 두 가지 모두 정의가 실행되는 동안 반환 타입을 문맥에 두므로, 본문의
`return_value()` 가 그 모양의 0 을 만듭니다.

C 엔진은 이 모듈을 쓰지 않습니다. 엔진에서 `return_value()` 는 호출이 아니라 그 정의의 반환값 위치입니다
(`uju.callforms.return_slot_call`).
"""

from __future__ import annotations

import builtins
import enum
import functools
import math
import sys
from contextvars import ContextVar
from typing import Any, get_origin, overload

import numpy as np

from . import timeaxis
from .lanes import LaneWidth, current_lanes
from .schema import TYPE_DTYPES, Record, parse_annotated_type
from .spec import model_spec


# =============================================================================
# 정의의 종류
# =============================================================================
class DefinitionKind(enum.Enum):
    """모델 정의의 종류입니다. `@property` 는 값이 하나이고 `(self, t)` 메서드는 시점마다 값이 있습니다.

    값은 `uju inspect var --json` 의 `kind` 로 출력됩니다.
    """

    PROPERTY = "property"
    TIME_METHOD = "time_method"


# =============================================================================
# 반환 주석
# =============================================================================

#: 반환 주석을 평가하지 못했을 때 이름으로 알아보는 기본 자료형입니다.
_BUILTIN_TYPES = {"int": int, "float": float, "bool": bool, "str": str, "bytes": bytes}


def return_annotation(func) -> Any | None:
    """함수의 반환 주석을 타입 객체로 반환합니다. 주석이 없으면 `None` 입니다.

    `from __future__ import annotations` 로 문자열이 된 주석은 함수의 모듈 전역에서 평가합니다. 반환 주석만 평가하므로
    매개변수의 주석이 평가할 수 없는 이름이어도 됩니다. 반환 주석을 평가하지 못하면 기본 자료형의 이름만 알아봅니다.
    """
    original = getattr(func, "__wrapped__", func)
    annotation = getattr(func, "__annotations__", {}).get("return")
    if annotation is None:
        return None
    if not isinstance(annotation, str):
        return annotation
    namespace = {**vars(builtins), **getattr(original, "__globals__", {})}
    try:
        return eval(annotation, namespace)
    except Exception:
        return _BUILTIN_TYPES.get(annotation)


class ParsedReturnType:
    """반환 주석에서 읽은 모양과 자료형입니다. 클래스를 만들 때 한 번만 읽습니다.

    시나리오 축(`lane_axis()`)인 차원의 크기는 모양을 읽을 때의 시나리오 수입니다. 빌드가 이 객체를 피클로 저장하고 다른
    시나리오 수로 읽을 수도 있어 만들 때 정하지 않습니다.

    `single` 은 값 하나로 선언한 반환 타입(`float`, `int`, `bool`, `str`, `bytes`)입니다. 모양을 적지 않은 배열
    (`Array[float]`)도 모양이 `()` 라서 모양만으로는 둘을 가르지 못합니다.
    """

    __slots__ = ("_lanes", "_shape", "dtype", "is_record", "record_cls", "single")

    def __init__(
        self, shape: tuple[int, ...], dtype, is_record: bool = False, record_cls=None, single: bool = False
    ) -> None:
        self._shape = shape
        self._lanes = any(isinstance(dim, LaneWidth) for dim in shape)
        self.dtype = dtype
        self.is_record = is_record
        self.record_cls = record_cls
        self.single = single

    @property
    def shape(self) -> tuple[int, ...]:
        if not self._lanes:
            return self._shape
        width = LaneWidth(current_lanes())
        return tuple(width if isinstance(dim, LaneWidth) else dim for dim in self._shape)


def parse_return_type(return_type) -> ParsedReturnType | None:
    """반환 타입을 읽습니다. Record, `Annotated[Array[T], Shape(…)]`, `Array[T]`, 기본 자료형이 아니면 `None` 입니다."""
    if return_type is None:
        return None
    if isinstance(return_type, type) and issubclass(return_type, Record):
        return ParsedReturnType(shape=(), dtype=None, is_record=True, record_cls=return_type)

    if get_origin(return_type) is not None:
        shape, dtype = parse_annotated_type(return_type)
        return ParsedReturnType(shape=shape, dtype=dtype)
    if return_type in TYPE_DTYPES:
        return ParsedReturnType(shape=(), dtype=TYPE_DTYPES[return_type], single=True)
    return None


def return_type_of(func) -> ParsedReturnType | None:
    """함수의 반환 주석을 읽습니다. 모양을 알 수 없는 주석이면 `None` 입니다."""
    return parse_return_type(return_annotation(func))


# =============================================================================
# 실행 중인 정의의 반환 타입
# =============================================================================

#: 지금 실행 중인 정의의 반환 타입입니다. `return_value()` 가 읽습니다. 정의 밖에서는 `None` 입니다.
_RETURN_TYPE: ContextVar[ParsedReturnType | None] = ContextVar("uju_return_type", default=None)


#: bool 과 수인 numpy 자료형의 종류(`dtype.kind`)입니다.
_NUMBER_KINDS = "biuf"


def shape_value(value: Any, parsed: ParsedReturnType | None) -> Any:
    """정의가 반환한 값을 반환 타입의 모양으로 맞춥니다. `None` 은 0 이고 스칼라는 모양 전체를 채웁니다.

    반환 타입을 모르면 값을 그대로 둡니다. 스칼라 bool 은 numpy 의 `bool_` 이 아니라 파이썬의 `bool` 입니다. `bool_` 의
    `+` 와 `~` 는 논리 연산이라 C 엔진의 정수 연산과 값이 다릅니다.

    bool 이나 수의 배열은 선언한 자료형의 배열로 바꿉니다. C 엔진이 선언한 자료형의 자리에 값을 담는 것과 같습니다.
    조건 배열에는 0 이 아닌 수가 참이고, 정수 배열에는 실수의 소수부를 버립니다. 실수 배열의 정수는 값이 같아도 바꿉니다.
    그 배열을 본떠 만든 배열(`np.copy`, `np.zeros_like`)에 쓰는 실수의 소수부가 남아야 합니다.

    0차원 배열은 값 하나입니다. numpy 의 `np.where(a, b, c)` 는 셋이 모두 값 하나여도 0차원 배열을 돌려주고, C 엔진은
    그것을 값 하나로 계산합니다.

    원소의 수가 선언한 모양과 같고 모양만 다른 배열은 선언한 모양으로 읽습니다. 호스트가 계산한 값을 C 엔진에 넘길 때
    원소를 차례로 담는 것(`uju.compiler.kernel.host`)과 같습니다. 원소의 수가 다른 배열은 그대로 둡니다. 그런 정의는
    엔진이 빌드에서 거절하고, 호스트가 계산하는 정의면 실행에서 그 계약이 실패합니다. 값 하나로 선언한 정의가 돌려준
    원소 하나인 배열은 그 원소입니다. 모양을 적지 않은 선언(`Array[float]`)에서는 배열을 그대로 둡니다.
    """
    if parsed is None:
        return value
    if parsed.is_record:
        return parsed.record_cls() if value is None else value
    if value is None:
        result = np.zeros(parsed.shape, dtype=parsed.dtype)
        if parsed.shape != ():
            return result
        return bool(result[()]) if parsed.dtype.kind == "b" else result[()]
    if isinstance(value, np.ndarray):
        shape = parsed.shape
        if (shape != () or parsed.single) and value.shape != shape and value.size == math.prod(shape):
            value = value.reshape(shape)
        if value.ndim:
            numbers = value.dtype.kind in _NUMBER_KINDS and parsed.dtype.kind in _NUMBER_KINDS
            if numbers and value.dtype != parsed.dtype and shape != ():
                return value.astype(parsed.dtype)
            return value
        value = value[()]
    if not np.isscalar(value):
        return value
    if parsed.shape == ():
        return bool(value) if parsed.dtype.kind == "b" else parsed.dtype.type(value)
    return np.full(parsed.shape, value, dtype=parsed.dtype)


def zero_value(parsed: ParsedReturnType | None) -> Any:
    """계산 구간이 끝난 뒤의 값인 0 입니다. C 엔진도 계산하지 않은 시점의 값을 0 으로 둡니다."""
    return 0 if parsed is None else shape_value(None, parsed)


def original_function(func):
    """:func:`with_return_type` 으로 감싼 정의의 원래 함수입니다. 감싸지 않은 함수는 그대로입니다."""
    return getattr(func, "__wrapped__", func)


def with_return_type(func):
    """정의가 실행되는 동안 `return_value()` 가 반환 타입을 알 수 있게 감쌉니다.

    반환값의 모양도 맞춥니다(:func:`shape_value`). 반환 타입을 모르는 함수는 그대로 반환합니다. 프로퍼티와 `@case` 로
    나눈 정의에 쓰고, 시간 메서드는 :class:`TimeMethodCache` 가 같은 일을 합니다.
    """
    parsed = return_type_of(func)
    if parsed is None:
        return func

    @functools.wraps(func)
    def wrapped(self, *time):
        token = _RETURN_TYPE.set(parsed)
        try:
            return shape_value(func(self, *time), parsed)
        finally:
            _RETURN_TYPE.reset(token)

    return wrapped


# =============================================================================
# 시간 메서드 캐시
# =============================================================================


#: 예외에 붙인 안내를 다시 찾을 수 있게 하는 첫머리입니다.
_RECURSION_NOTE_HEAD = "[uju] "
_RECURSION_NOTE = (
    _RECURSION_NOTE_HEAD
    + "The Python-path recursion of {name}({t}) reached the limit {limit}. Compute the whole axis with "
    "compute([{name!r}]). If the recursion passes through C at every time (a generator handed to a builtin, "
    "lru_cache and so on), it stops at CPython's C recursion limit even with a higher limit."
)


class TimeMethodCache:
    """`(self, t)` 메서드의 값을 시점마다 저장하는 디스크립터입니다.

    값은 인스턴스의 `_cache_<이름>` 사전에, 호출할 함수는 `_bound_<이름>` 에 둡니다. 함수가 사전을 참조하므로 캐시를
    지울 때는 사전을 새로 만들지 않고 비웁니다(`Uju._clear_user_attribute_caches`).

    시간 축의 규칙은 C 엔진과 같습니다(:mod:`uju.timeaxis`). 축 밖의 시점은 `IndexError` 이고, 계산 구간이 끝난 뒤의
    시점은 0 입니다. 재귀 한계에 닿으면 `compute()` 를 쓰라는 안내를 예외에 붙입니다. 한계는
    `uju.core.PYTHON_PATH_RECURSION_LIMIT` 입니다.
    """

    def __init__(self, func):
        self.func = func
        self.parsed = return_type_of(func)
        self.cache_attr = f"_cache_{func.__name__}"
        self.bound_attr = f"_bound_{func.__name__}"
        functools.update_wrapper(self, func)

    def __get__(self, instance, owner):
        if instance is None:
            return self

        # 접근할 때마다 함수를 새로 만들지 않습니다.
        inst_dict = instance.__dict__
        bound_method = inst_dict.get(self.bound_attr)
        if bound_method is not None:
            return bound_method

        cache = inst_dict.get(self.cache_attr)
        if cache is None:
            cache = {}
            inst_dict[self.cache_attr] = cache
        parsed = self.parsed
        func = self.func
        name = func.__name__
        # 계산 끝은 계약마다 다르므로 값은 호출할 때 읽습니다.
        spec = model_spec(owner)
        end_point = spec.end_point
        calc_end_max = spec.calc_end_max
        read = functools.partial(getattr, instance)

        def cached_method(t):
            try:
                return cache[t]
            except KeyError:
                pass

            length = timeaxis.axis_length(calc_end_max, instance._projection_months)
            if length is not None:
                if t < 0 or t >= length:
                    raise IndexError(
                        f"{name}({t}) is outside the time axis (length {length}). The axis length is "
                        "uju_spec.calc_end_max (or [run] projection_months without it)."
                    )
                if end_point is not None and t >= timeaxis.end_index(end_point, read, length):
                    # 계산 끝은 계약마다 다르므로 이 0 은 캐시에 넣지 않습니다.
                    return zero_value(parsed)

            try:
                if parsed is not None:
                    token = _RETURN_TYPE.set(parsed)
                    try:
                        result = shape_value(func(instance, t), parsed)
                    finally:
                        _RETURN_TYPE.reset(token)
                else:
                    result = func(instance, t)
            except RecursionError as error:
                # 예외는 가장 깊은 시점에서 시작해 프레임을 하나씩 거슬러 올라옵니다. 프레임마다 이전 안내를 지우고 다시
                # 붙이면 사용자가 부른 변수와 시점의 안내만 남습니다. 한계에 닿은 상태라 여기서 다른 함수를 부를 수
                # 없습니다.
                notes = getattr(error, "__notes__", None)
                if notes:
                    notes[:] = [note for note in notes if not note.startswith(_RECURSION_NOTE_HEAD)]
                error.add_note(_RECURSION_NOTE.format(name=name, t=t, limit=sys.getrecursionlimit()))
                raise
            cache[t] = result
            return result

        inst_dict[self.bound_attr] = cached_method
        return cached_method


# =============================================================================
# return_value()
# =============================================================================


@overload
def return_value() -> np.ndarray: ...
@overload
def return_value[T: Record](cls: type[T]) -> T: ...
def return_value(cls: type[Record] | None = None) -> Any:
    """Returns the return value of the definition being computed, filled with zeros.

    A definition that returns an array calls `out = return_value()`, and one that returns a Record calls
    `rec = return_value(records.X)`. Call it once in a definition, and pass the same Record class as the
    return annotation: it is the place the result is written to, not a new value.

    Raises:
        RuntimeError: If it is called outside a definition (a property or a time method).
        TypeError: If a Record is returned and no class is given, or the class is not the Record of the
            return annotation.
    """
    return new_return_value(_RETURN_TYPE.get(), cls)


def new_return_value(parsed: ParsedReturnType | None, cls: type[Record] | None) -> Any:
    """`return_value(cls)` 의 값입니다. ``parsed`` 는 실행 중인 정의의 반환 타입입니다.

    C 엔진에서 `return_value()` 는 새 값이 아니라 그 정의의 반환값을 쓰는 곳입니다. Record 클래스가 반환 주석과 다르면
    두 경로의 값이 달라지므로 오류입니다.
    """
    if parsed is None:
        raise RuntimeError("return_value() can be called only inside a Uju definition (a property or a time method).")
    record_cls = parsed.record_cls if parsed.is_record else None
    if cls is None:
        if record_cls is not None:
            raise TypeError(
                f"This definition returns a Record; pass that class as `return_value({record_cls.__name__})`."
            )
        return np.zeros(parsed.shape, dtype=parsed.dtype)
    if record_cls is None:
        raise TypeError(
            f"return_value({getattr(cls, '__name__', cls)!s}): this definition does not return a Record. "
            "For an array, call `return_value()` without an argument."
        )
    if cls is not record_cls:
        raise TypeError(
            f"return_value({getattr(cls, '__name__', cls)!s}): the Record of the return annotation is "
            f"{record_cls.__name__}. Call `return_value({record_cls.__name__})`."
        )
    return record_cls()
