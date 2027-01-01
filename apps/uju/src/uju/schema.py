"""모델이 쓰는 타입 선언(`Array`, `Record`, `Shape`)과, 그 주석에서 모양과 자료형을 읽는 함수입니다.

`return_value()` 는 `uju.definitions` 에, 계약 필드를 읽는 함수는 `uju.policyfields` 에 있습니다.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, Any, ClassVar, get_args, get_origin, get_type_hints

import numpy as np

from uju.plural import counted

from .spec import ModelContractError

# =============================================================================
# 기본 자료형
# =============================================================================

#: 자료형을 적지 않은 선언(`Array`)의 자료형입니다.
_DEFAULT_DTYPE = np.dtype(np.float64)

#: 파이썬의 기본 타입에 맞는 numpy 자료형입니다. C 엔진의 자료형도 이 표를 따릅니다.
TYPE_DTYPES: Mapping[type, np.dtype] = MappingProxyType(
    {
        int: np.dtype(np.int64),
        float: _DEFAULT_DTYPE,
        bool: np.dtype(np.bool_),
        str: np.dtype("U64"),
        bytes: np.dtype("S64"),
    }
)

#: C 엔진이 수와 bool 을 담는 자료형입니다. numpy 자료형의 종류(`dtype.kind`)마다 하나입니다.
_ENGINE_DTYPES = {"b": TYPE_DTYPES[bool], "i": TYPE_DTYPES[int], "u": TYPE_DTYPES[int], "f": TYPE_DTYPES[float]}


# =============================================================================
# Shape
# =============================================================================


class Shape:
    """Shape metadata for an `Annotated` array type.

    Write it as `Annotated[Array[float], Shape(M, N)]`. Module constants can be used in the shape.

    Examples:
        M, N = 12, 100  # module constants

        def x(self) -> Annotated[Array[float], Shape(M, N)]:
            arr = return_value()  # shape=(12, 100), dtype=float64
            ...
    """

    __slots__ = ("dims",)

    def __init__(self, *dims: int):
        self.dims = dims

    def __repr__(self) -> str:
        return f"Shape{self.dims}"


def parse_annotated_type(return_type: Any) -> tuple[tuple[int, ...], np.dtype]:
    """주석의 `(모양, 자료형)` 을 반환합니다. `Annotated[Array[T], Shape(...)]`, `Array[T]`, 기본 타입을 받습니다."""
    if get_origin(return_type) is Annotated:
        array_type, *metadata = get_args(return_type)
        shape = next((meta.dims for meta in metadata if isinstance(meta, Shape)), ())
        return shape, _element_dtype(array_type)
    if is_array_type(return_type):
        return (), _element_dtype(return_type)
    return (), TYPE_DTYPES.get(return_type, _DEFAULT_DTYPE)


def is_array_type(t: Any) -> bool:
    """`Array` 나 `Array[T]` 주석인지 반환합니다."""
    declared = get_origin(t) or t
    return isinstance(declared, type) and issubclass(declared, Array)


def _element_dtype(array_type: Any) -> np.dtype:
    """`Array[T]` 의 `T` 를 numpy dtype 으로 바꿉니다. `T` 를 적지 않았거나 dtype 으로 바꿀 수 없으면 float64 입니다.

    수와 bool 은 C 엔진이 담는 자료형입니다. `np.float32` 처럼 좁게 적어도 float64 이고 정수는 int64 입니다. 선언한
    폭으로 두면 Python 경로만 그 폭으로 계산해 엔진과 값이 달라집니다. 폭이 없는 문자열(`np.str_`, `np.bytes_`)은
    `str`, `bytes` 와 같습니다. 그대로 두면 numpy 가 한 글자짜리 배열을 만들어 첫 글자만 담습니다.
    """
    element = next(iter(get_args(array_type)), float)
    if element in TYPE_DTYPES:
        return TYPE_DTYPES[element]
    try:
        dtype = np.dtype(element)
    except (TypeError, ValueError):
        return _DEFAULT_DTYPE
    if dtype.kind in "US" and not dtype.itemsize:
        return TYPE_DTYPES[str if dtype.kind == "U" else bytes]
    return _ENGINE_DTYPES.get(dtype.kind, dtype)


# =============================================================================
# Array
# =============================================================================


class Array[T](np.ndarray):
    """Array type for return annotations.

    Do not create it yourself. Inside a definition, get the array with `return_value()`. Give the shape as
    `Annotated` metadata with `Shape`. It subclasses `np.ndarray`, so an editor completes numpy methods.

    Examples:
        # With Shape metadata (module constants can be used)
        M, N = 12, 100
        def x(self) -> Annotated[Array[float], Shape(M, N)]: ...

    Supported types:
        - float, int, bool, str, bytes: the basic types (`TYPE_DTYPES`)
        - np.float64, np.int64, np.bool_, np.str_, np.bytes_: the same as float, int, bool, str, bytes. A
          narrower numpy type such as np.float32 or np.int16 is also computed as float64 or int64.
    """

    def __new__(cls, *args, **kwargs):
        raise TypeError(f"{cls.__name__} cannot be instantiated directly. Inside a definition, use return_value().")


# =============================================================================
# Record
# =============================================================================


def _record_hints(cls: type) -> dict[str, Any]:
    """Record 클래스의 필드와 주석입니다. 부모 클래스의 필드도 넣습니다.

    문자열인 주석은 그 클래스를 정의한 모듈의 전역에서 평가합니다. 평가하지 못하면 오류입니다. 필드를 빼고 넘어가면
    나중에 파이썬 경로와 C 엔진에서 서로 다른 오류가 납니다.
    """
    try:
        return get_type_hints(cls, include_extras=True)
    except Exception as exc:
        raise TypeError(
            f"Cannot resolve the field annotations of Record {cls.__module__}.{cls.__qualname__}: "
            f"{type(exc).__name__}: {exc}. Annotations are resolved with the names of the module that defines the "
            "class; import or define the names used for shapes and dtypes in that module."
        ) from exc


def _reject_shadowed_fields(cls: type) -> None:
    """필드와 이름이 같은 클래스 속성(기본값, 메서드, 프로퍼티)이 있으면 `ModelContractError` 입니다.

    그 이름의 `rec.A` 는 클래스 속성을 읽고 `rec["A"]` 와 `to_numpy()` 는 필드를 읽어 값이 서로 다릅니다. C 엔진은
    언제나 필드를 읽습니다.
    """
    shadowed = [
        name for name in cls._field_names if name in vars(cls) and not isinstance(vars(cls)[name], _RecordField)
    ]
    if shadowed:
        raise ModelContractError(
            f"Record {cls.__module__}.{cls.__qualname__} has a default or an attribute of the same name for field "
            f"{', '.join(shadowed)}. Record fields start at 0 on both the Python path and the C engine and cannot have "
            "defaults. Keep only the annotation (`A: float`) and, if a start value is needed, assign it in the "
            "definition body (`rec.A = 5.0`). Rename a method or property of the same name."
        )


def _reject_unsupported_fields(cls: type, unsupported: dict[str, Any]) -> None:
    """필드로 쓸 수 없는 주석이 있으면 `ModelContractError` 입니다.

    `np.int16` 같은 numpy 스칼라, `Shape` 가 없는 `Array[float]`, `float | None` 이 그렇습니다.
    """
    if not unsupported:
        return
    listed = ", ".join(f"{name}({_hint_text(hint)})" for name, hint in unsupported.items())
    raise ModelContractError(
        f"Record {cls.__module__}.{cls.__qualname__} has an unsupported field type in the annotation of field "
        f"{listed}. Field types are int, float, bool, str, bytes, `Annotated[Array[T], Shape(...)]` and Record "
        "subclasses. Write numpy scalars as Python built-in types (`np.int16` → `int`, `np.float32` → `float`), and "
        "give arrays a `Shape`."
    )


def _hint_text(hint: Any) -> str:
    """오류 메시지에 적을 주석입니다."""
    if isinstance(hint, type):
        return f"{hint.__module__}.{hint.__qualname__}" if hint.__module__ == "numpy" else hint.__qualname__
    return repr(hint)


def _is_class_var(hint: Any) -> bool:
    """`ClassVar` 주석인지 봅니다. 필드가 아니라 클래스 속성의 선언입니다."""
    return hint is ClassVar or get_origin(hint) is ClassVar


def _single(dtype: np.dtype, value: Any) -> Any:
    """Record 의 값 하나인 필드에 담을 값입니다. bool 은 bool 정의의 값처럼 Python bool 입니다.

    NumPy bool 로 두면 모델 객체를 바로 읽을 때 둘의 합이 1 이고 부호를 붙이면 `TypeError` 입니다.
    """
    return bool(value) if dtype.kind == "b" else dtype.type(value)


class _RecordField:
    """Record 의 필드 하나를 읽고 쓰는 디스크립터입니다."""

    __slots__ = ("name",)

    def __init__(self, name: str) -> None:
        self.name = name

    def __get__(self, instance, owner):
        if instance is None:
            return self
        return instance._values[self.name]

    def __set__(self, instance, value) -> None:
        instance._assign_field_value(self.name, value)


class Record:
    """A single data object with named, typed fields.

    Declare the fields with type hints. Reading a field returns the value itself.

    Examples:
        class MyRecord(Record):
            x: float
            y: int
            name: str

        rec = MyRecord()  # an empty record
        rec.x = 1.5
        rec.y = 10
        rec.x  # -> 1.5 (the value, not a 0-d array)
    """

    _dtype: ClassVar[np.dtype | None] = None
    _field_info: ClassVar[dict[str, tuple[np.dtype, tuple[int, ...]]]] = {}
    _field_names: ClassVar[tuple[str, ...]] = ()
    __slots__ = ("_values",)

    def __init_subclass__(cls, **kwargs):
        """클래스의 주석에서 필드와 자료형을 정합니다."""
        super().__init_subclass__(**kwargs)

        fields: dict[str, tuple[np.dtype, tuple[int, ...]]] = {}
        unsupported: dict[str, Any] = {}
        for name, hint in _record_hints(cls).items():
            if hint in TYPE_DTYPES or get_origin(hint) is Annotated:
                shape, dtype = parse_annotated_type(hint)
                fields[name] = (dtype, shape)
            elif isinstance(hint, type) and issubclass(hint, Record):
                fields[name] = (hint._dtype, ())
            elif not _is_class_var(hint):
                unsupported[name] = hint
        _reject_unsupported_fields(cls, unsupported)

        cls._field_info = fields
        cls._field_names = tuple(fields)
        cls._dtype = np.dtype([(name, dtype, shape) for name, (dtype, shape) in fields.items()])
        _reject_shadowed_fields(cls)
        for name in cls._field_names:
            if name not in cls.__dict__:
                setattr(cls, name, _RecordField(name))

    def __init__(self):
        """모든 필드가 0 인 레코드를 만듭니다. 문자열 필드는 빈 문자열입니다."""
        self._values: dict[str, Any] = {}
        for name, (dtype, shape) in self._field_info.items():
            value = np.zeros(shape, dtype=dtype)
            # 스칼라 필드는 0차원 배열이 아니라 값으로 둡니다. Record 필드는 구조화 배열입니다.
            self._values[name] = value if shape or dtype.names else _single(dtype, value[()])

    def _assign_field_value(self, name: str, value: Any) -> None:
        """값을 필드의 자료형과 모양으로 바꾸어 저장합니다.

        배열 필드는 C 엔진처럼 값을 복사해 담습니다. 받은 배열을 그대로 두면 한 Record 의 필드를 넣은 다른 Record 가
        그 필드를 고칠 때 원본도 바뀝니다. 값 하나는 필드 전체를 채우고, 2차원 필드에 넣은 한 줄은 줄마다 들어갑니다
        (`field[...] = value`). 원소의 수가 필드와 같은 배열은 모양이 달라도 차례로 담습니다. 엔진은 그런 배열에서
        실행을 중단하므로 값이 달라지지는 않습니다. 값 하나인 필드에 넣은
        원소 하나인 배열은 그 원소입니다. 값 하나로 선언한 정의가 돌려준 배열과 같습니다(`uju.definitions.shape_value`).
        """
        dtype, shape = type(self)._field_info[name]
        if dtype.kind == "U":
            self._check_text_width(name, dtype, value)
        if shape == ():
            if isinstance(value, np.ndarray) and not dtype.names:
                if value.size != 1:
                    raise ValueError(
                        f"{type(self).__name__}.{name}: an array of shape {value.shape} does not fit a field of one "
                        "value; assign one value"
                    )
                value = value.reshape(())[()]
            self._values[name] = _single(dtype, value)
            return
        array = np.array(value, dtype=dtype)
        if array.size == math.prod(shape):
            self._values[name] = array.reshape(shape)
            return
        held = np.empty(shape, dtype=dtype)
        try:
            held[...] = array
        except ValueError:
            raise ValueError(
                f"{type(self).__name__}.{name}: an array of shape {array.shape} does not fit the field of shape "
                f"{shape}; assign one value or an array of the shape of the field"
            ) from None
        self._values[name] = held

    def _check_text_width(self, name: str, dtype: np.dtype, value: Any) -> None:
        """문자열 필드의 길이를 넘는 값이면 `ValueError` 입니다. numpy 는 넘치는 글자를 오류 없이 자릅니다."""
        limit = dtype.itemsize // np.dtype("U1").itemsize
        longest = max(np.asarray(value).astype(str).ravel().tolist(), key=len, default="")
        if len(longest) > limit:
            raise ValueError(
                f"{type(self).__name__}.{name}: a string is longer than the field width of "
                f"{counted(limit, 'character')} ({counted(len(longest), 'character')}); a fixed-width string field "
                f"silently truncates the excess, so this stops here. Value: {longest[:40]!r}…"
            )

    def __setattr__(self, name: str, value: Any) -> None:
        if not name.startswith("_") and name not in type(self)._field_info:
            raise AttributeError(f"'{type(self).__name__}' object has no attribute '{name}'")
        object.__setattr__(self, name, value)

    def __getitem__(self, key: str) -> Any:
        if key in type(self)._field_info:
            return self._values[key]
        raise AttributeError(f"'{type(self).__name__}' object has no attribute '{key}'")

    def __setitem__(self, key: str, value: Any) -> None:
        if key in type(self)._field_info:
            self._assign_field_value(key, value)
            return
        raise AttributeError(f"'{type(self).__name__}' object has no attribute '{key}'")

    @property
    def dtype(self) -> np.dtype:
        """The numpy dtype of the record."""
        return self._dtype

    def to_numpy(self) -> np.void:
        """Returns the record as a structured numpy scalar."""
        arr = np.empty((), dtype=self._dtype)
        for name in type(self)._field_names:
            arr[name] = self._values[name]
        return arr[()]

    def __repr__(self) -> str:
        items = ", ".join(f"{k}={v!r}" for k, v in self._values.items())
        return f"{type(self).__name__}({items})"
