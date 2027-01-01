"""모델 인스턴스 하나의 값을 IR 로 계산합니다.

본문은 :mod:`uju.ir.pyfunction` 이 만든 파이썬 함수로 실행합니다. 모델 정의의 값은 인스턴스의 캐시가 아니라
:class:`Evaluator` 의 캐시에서 읽고, 표, 계약 필드, 시나리오, 실행 스칼라는 인스턴스에서 읽습니다.

값과 예외는 모델의 메서드를 파이썬으로 실행한 것(`uju.definitions`)과 같습니다. C 커널과 값을 맞추느라 다르게 계산하는
것은 :mod:`uju.ir.pyfunction` 에 적혀 있습니다.

- 프로퍼티는 한 번 계산하고 시간 메서드는 시점마다 한 번 계산합니다. 예외가 난 계산은 저장하지 않습니다.
- 시간 축 밖의 시점은 `IndexError` 이고, 계산 구간이 끝난 뒤의 시점은 0 입니다(:mod:`uju.timeaxis`).
- 반환값은 반환 타입의 모양으로 맞춥니다(:func:`uju.definitions.shape_value`).
"""

from __future__ import annotations

import dataclasses
import functools
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator
from typing import Any, Protocol

import numpy as np

from ..definitions import shape_value, zero_value
from ..schema import Record
from ..spec import model_spec
from ..timeaxis import Direction, axis_length, end_index
from . import nodes as ir
from .graph import Dependencies, closure, model_dependencies
from .model import ModelIR, ProductView
from .pyfunction import body_function

#: 미리 계산한 값이 없다는 표시입니다. 해석기가 본문을 실행합니다.
UNPREPARED: Any = object()


class Prepared(Protocol):
    """본문을 실행하는 대신 쓰는, 미리 계산한 값입니다. 값이 없으면 :data:`UNPREPARED` 를 반환합니다."""

    def value(self, name: str) -> Any:
        """프로퍼티의 값입니다."""
        ...

    def value_at(self, name: str, t: Any) -> Any:
        """시간 메서드의 시점 `t` 의 값입니다. `t` 는 계산 구간 안의 시점입니다."""
        ...


class Evaluator:
    """계약과 시나리오가 정해진 모델 인스턴스의 정의를 계산합니다.

    계약이나 시나리오를 바꾸면 해석기를 새로 만들거나 :meth:`clear` 를 부릅니다.
    """

    def __init__(self, model: ModelIR, instance: Any, prepared: Prepared | None = None) -> None:
        self.model = model
        self.instance = instance
        self.prepared = prepared
        self.view: ProductView = model.view(instance.product if model.has_cases else None)
        self._spec = model_spec(type(instance))
        self._bodies: dict[str, Callable[..., Any]] = {}
        #: 프로퍼티의 값입니다.
        self._values: dict[str, Any] = {}
        #: 시간 메서드의 시점마다의 값입니다.
        self._series: defaultdict[str, dict[Any, Any]] = defaultdict(dict)
        #: 시간 축의 길이와 그 길이에서 계산이 끝나는 시점입니다. 읽을 때마다 다시 계산하지 않으려고 둡니다.
        self._end: tuple[int, int] | None = None

    def clear(self) -> None:
        """계산한 값을 모두 버립니다."""
        self._values.clear()
        self._series.clear()
        self._end = None

    def definition(self, name: str) -> ir.Definition:
        try:
            return self.view.definitions[name]
        except KeyError:
            if name in self.view.absent:
                raise KeyError(f"'{name}' has no definition for product {self.view.product!r}.") from None
            raise AttributeError(name) from None

    # ---- 값 --------------------------------------------------------------------------------------

    def read(self, name: str) -> Any:
        """`self.X` 입니다. 프로퍼티면 값이고 시간 메서드면 시점을 받는 함수입니다."""
        try:
            return self._values[name]
        except KeyError:
            pass
        definition = self.definition(name)
        if definition.is_time_method:
            return functools.partial(self.read_at, name)
        value = UNPREPARED if self.prepared is None else self.prepared.value(name)
        if value is UNPREPARED:
            value = self._run(definition)
        self._values[name] = value
        return value

    def holds(self, name: str) -> bool:
        """프로퍼티 `name` 을 이미 계산했는지입니다."""
        return name in self._values

    def read_at(self, name: str, t: Any) -> Any:
        """`self.X(t)` 입니다."""
        try:
            return self._series[name][t]
        except KeyError:
            pass
        definition = self.definition(name)
        if not definition.is_time_method:
            # 파이썬처럼 프로퍼티의 값을 부릅니다. 값은 대개 수라서 `TypeError` 입니다.
            return self.read(name)(t)
        length = axis_length(self._spec.calc_end_max, self.instance.projection_months)
        if length is not None:
            if t < 0 or t >= length:
                raise IndexError(
                    f"{name}({t}) is outside the time axis (length {length}). The axis length is uju_spec.calc_end_max "
                    f"(or [run] projection_months without it)."
                )
            if self._spec.end_point is not None and t >= self._end_index(length):
                return zero_value(definition.returns)
        value = UNPREPARED if self.prepared is None else self.prepared.value_at(name, t)
        if value is UNPREPARED:
            value = self._run(definition, t)
        self._series[name][t] = value
        return value

    def _run(self, definition: ir.Definition, *time: Any) -> Any:
        """본문을 실행한 값입니다."""
        body = self._bodies.get(definition.name)
        if body is None:
            body = self._bodies[definition.name] = body_function(definition, self.model.returns)
        return shape_value(body(self, *time), definition.returns)

    def _end_index(self, length: int) -> int:
        """길이가 `length` 인 시간 축에서 계산이 끝나는 시점입니다. 이 시점은 계산하지 않습니다."""
        if self._end is None or self._end[0] != length:
            self._end = (length, end_index(self._spec.end_point, self.read, length))
        return self._end[1]

    # ---- 계산 순서 -------------------------------------------------------------------------------

    def loop_stop(self) -> int:
        """시간 메서드를 `range(loop_stop())` 의 시점에서 계산합니다."""
        projection = self.instance.projection_months
        if projection is None:
            raise ValueError("projection_months must be set to compute time methods.")
        return self._end_index(axis_length(self._spec.calc_end_max, int(projection)))

    @functools.cached_property
    def _graph(self) -> dict[str, Dependencies]:
        return model_dependencies(self.view)

    def schedule(self, names: Iterable[str]) -> Schedule:
        """`names` 와 그것이 읽는 정의를 계산하는 순서입니다."""
        order = closure(self._graph, names)
        methods = [name for name in order if self._graph[name].is_time_method]
        backward = {name for name in methods if self._graph[name].direction is Direction.BACKWARD}
        return Schedule(
            properties=tuple(name for name in order if not self._graph[name].is_time_method),
            forward=tuple(name for name in methods if name not in backward),
            backward=tuple(name for name in methods if name in backward),
            stop=self.loop_stop() if methods else 0,
        )


@dataclasses.dataclass(frozen=True)
class Schedule:
    """정의를 계산하는 순서입니다. 프로퍼티를 먼저 계산하고 :meth:`steps` 의 순서로 시간 메서드를 계산합니다."""

    properties: tuple[str, ...]
    forward: tuple[str, ...]
    backward: tuple[str, ...]
    stop: int

    def steps(self) -> Iterator[tuple[str, int]]:
        """시간 메서드의 이름과 시점입니다. `forward` 는 첫 시점부터, `backward` 는 마지막 시점부터 계산합니다."""
        for t in range(self.stop):
            for name in self.forward:
                yield name, t
        for t in reversed(range(self.stop)):
            for name in self.backward:
                yield name, t


def identical(left: Any, right: Any) -> bool:
    """두 값이 바이트까지 같은지 봅니다. 타입, 자료형, 모양이 다르면 다른 값입니다. NaN 은 비트가 같으면 같습니다."""
    if type(left) is not type(right):
        return False
    if isinstance(left, Record):
        return identical(left.to_numpy(), right.to_numpy())
    if isinstance(left, np.ndarray):
        if left.dtype != right.dtype or left.shape != right.shape:
            return False
        if left.dtype.kind == "O":
            return all(identical(a, b) for a, b in zip(left.ravel(), right.ravel(), strict=True))
        return left.tobytes() == right.tobytes()
    if isinstance(left, np.generic):
        return left.tobytes() == right.tobytes()
    if isinstance(left, float):
        return np.float64(left).tobytes() == np.float64(right).tobytes()
    return bool(left == right)
