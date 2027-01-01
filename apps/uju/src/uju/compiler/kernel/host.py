"""커널이 읽는 호스트의 값을 계약마다 계산합니다.

커널에서 계산할 수 없는 정의와 식은 해석기(:class:`uju.ir.interpret.Evaluator`)가 계산합니다. 해석기가 읽는 계약 상수는
준비 프로그램 (:mod:`uju.compiler.prep`)이 C 로 계산하고, C 로 옮기지 못한 정의만 해석기가 직접 계산합니다.

값을 계산하다 예외가 나면 실패 코드와 예외를 적어 두고 넘어갑니다. 커널은 그 값을 읽을 때 실패합니다. 파이썬 경로도 읽지
않는 값의 예외는 내지 않습니다.

문자는 코드로 바꿔 넘깁니다. 커널의 문자 상수(:attr:`Layout.strings`)와 같은 문자는 같은 코드이고, 상수에 없는 문자에는
계약마다 새 음수 코드를 정합니다. 커널은 문자가 같은지만 비교하므로 이것으로 충분합니다.
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, NamedTuple

import numpy as np

from ...ir import nodes as ir
from ...ir.interpret import Evaluator
from ...ir.model import ModelIR
from ...ir.pyfunction import body_function, expression_function
from ...lanes import current_lanes
from ...spec import model_spec
from ...timeaxis import Span
from ..failures import failure_of
from ..hosttrace import HostTrace, recording
from ..layout import ValueShape
from .layout import ARGS, HostValue, Layout

if TYPE_CHECKING:
    from ..prep.runner import PrepRunner

#: 시나리오마다 다른 표를 읽는 입력 메서드입니다. 표의 값을 모은 배열이 필요합니다.
_GRID_READS = frozenset({"grid_ref", "grid_cell"})


class Traced(NamedTuple):
    """레인 정의 하나의 호스트 식이 계산한 값입니다. 행은 시점이고, 프로퍼티는 한 행입니다."""

    #: 호스트 식 `k` 의 값은 `values` 의 `positions[행, k]` 부터 `positions[행, k + 1]` 앞까지입니다.
    positions: np.ndarray
    values: np.ndarray
    #: 행마다의 실패 코드입니다. 실패한 행은 그때까지 계산한 값만 있습니다.
    bad: np.ndarray


@dataclasses.dataclass
class Frame:
    """커널이 계약 하나를 계산할 때 읽는 값입니다."""

    span: Span
    #: 실행 인자입니다(:data:`~uju.compiler.kernel.layout.ARGS`).
    arguments: np.ndarray
    #: 호스트의 값을 배치대로 쓴 버퍼와, 값마다의 실패 코드입니다. 코드가 0 이면 값이 있습니다.
    host: np.ndarray
    bad: np.ndarray
    #: 시간 메서드마다 시점을 이어 쓴 버퍼와, 시점마다의 실패 코드입니다.
    series: list[np.ndarray] = dataclasses.field(default_factory=list)
    series_bad: list[np.ndarray] = dataclasses.field(default_factory=list)
    traces: list[Traced] = dataclasses.field(default_factory=list)
    #: 시나리오마다 다른 표의 값을 모은 배열입니다.
    pool: np.ndarray = dataclasses.field(default_factory=lambda: np.zeros(1))
    #: 문자의 코드입니다.
    codes: dict[str, int] = dataclasses.field(default_factory=dict)
    #: 계산하지 못한 값의 예외입니다. 값의 종류와 번호(:attr:`uju.compiler.kernel.layout.Site.source`)와 시점으로
    #: 찾습니다.
    errors: dict[tuple[str, int, int], Exception] = dataclasses.field(default_factory=dict)
    #: `host` 가 주소로 가리키는 버퍼입니다. 커널이 계산하는 동안 없어지지 않게 둡니다.
    pointed: list[np.ndarray] = dataclasses.field(default_factory=list)


class Host:
    """커널 하나의 호스트입니다. :meth:`frame` 이 계약마다 값을 계산합니다."""

    def __init__(self, model_ir: ModelIR, layout: Layout) -> None:
        self.model_ir = model_ir
        self.layout = layout
        #: 배치의 `traces` 마다, 호스트 식의 값을 적는 함수입니다.
        self._traces: dict[int, Callable[..., Any]] = {}
        #: 입력 읽기 하나를 실행하는 함수입니다.
        self._reads: dict[HostValue, Callable[[Evaluator], Any]] = {}

    @functools.cached_property
    def reads_grids(self) -> bool:
        """모델이 시나리오마다 다른 표를 읽는지입니다."""
        return any(
            isinstance(node, ir.InputRead) and node.method in _GRID_READS
            for definition in self.model_ir.definitions()
            for node in ir.walk(definition.body)
        )

    def frame(self, instance: Any, prep: PrepRunner | None = None) -> Frame:
        """모델 인스턴스가 가리키는 계약의 값입니다. 계산 구간을 구하다 난 예외는 그대로 냅니다.

        `prep` 은 이 상품의 준비 프로그램입니다. 없으면 해석기가 모두 계산합니다.
        """
        evaluator = Evaluator(self.model_ir, instance)
        with contextlib.nullcontext() if prep is None else prep.policy(evaluator):
            span = Span.measure(model_spec(type(instance)), evaluator.read, int(instance.projection_months))
            if prep is not None:
                prep.set_end(span.full_end)
            return _FrameBuilder(self, evaluator, span).build()

    def read(self, value: HostValue, evaluator: Evaluator) -> Any:
        """계약마다 한 번 넘기는 값을 계산합니다."""
        if value.read is None:
            return evaluator.read(value.name)
        run = self._reads.get(value)
        if run is None:
            definition = evaluator.view.definitions[value.name]
            node = definition.input_reads()[value.read]
            run = self._reads[value] = expression_function(definition, node, self.model_ir.returns)
        return run(evaluator)

    def trace_function(self, number: int, evaluator: Evaluator) -> Callable[..., Any]:
        """배치의 `number` 번째 `traces` 를 실행하는 함수입니다."""
        run = self._traces.get(number)
        if run is None:
            trace = self.layout.traces[number]
            definition = trace.definition(evaluator.view.definitions[trace.name])
            run = self._traces[number] = body_function(definition, self.model_ir.returns)
        return run


class _FrameBuilder:
    """계약 하나의 :class:`Frame` 을 채웁니다."""

    def __init__(self, host: Host, evaluator: Evaluator, span: Span) -> None:
        layout = host.layout
        self._host = host
        self._layout = layout
        self._evaluator = evaluator
        self._frame = Frame(
            span=span,
            arguments=_arguments(evaluator.instance, span),
            host=np.zeros(max(layout.host_size, 8), dtype=np.uint8),
            bad=np.zeros(max(len(layout.host), 1), dtype=np.uint8),
            codes=dict(layout.strings),
        )

    def build(self) -> Frame:
        layout, frame, evaluator = self._layout, self._frame, self._evaluator
        records: dict[str, Any] = {}
        for number, value in enumerate(layout.host):
            try:
                found = self._host.read(value, evaluator)
                raw = self._raw(value.shape, found)
            except Exception as error:
                self._keep_failure(frame.bad, number, ("value", number, 0), error)
                continue
            if not value.shape.scalar:
                frame.pointed.append(raw)
                if value.shape.record is not None:
                    records[value.name] = found
                raw = _bytes_of(np.array([raw.ctypes.data], dtype=np.int64))
            self._put(value.offset, raw)
        for text in layout.texts:
            # 계산하지 못한 Record 의 필드는 비워 둡니다. 커널은 Record 를 읽을 때 먼저 실패합니다.
            if text.record in records:
                values = np.asarray(records[text.record].to_numpy()[text.field])
                self._put(text.offset, _bytes_of(self._codes(values)))
        for number, series in enumerate(layout.series):
            values = np.zeros(max(frame.span.length * series.size, 8), dtype=np.uint8)
            bad = np.zeros(max(frame.span.length, 1), dtype=np.uint8)
            for t in range(frame.span.full_end):
                try:
                    raw = self._raw(series.shape, evaluator.read_at(series.name, t))
                except Exception as error:
                    self._keep_failure(bad, t, ("series", number, t), error)
                else:
                    values[t * series.size : t * series.size + raw.size] = raw
            frame.series.append(values)
            frame.series_bad.append(bad)
        frame.traces = [self._trace(number, trace) for number, trace in enumerate(layout.traces)]
        if layout.uses_grid:
            frame.pool = np.ascontiguousarray(evaluator.instance._get_grid_tables().numeric, dtype=np.float64)
        return frame

    def _keep_failure(self, bad: np.ndarray, index: int, source: tuple[str, int, int], error: Exception) -> None:
        """예외를 적습니다. 실패 코드는 `bad[index]` 에 씁니다."""
        bad[index] = failure_of(error)
        self._frame.errors[source] = error

    def _trace(self, number: int, trace: HostTrace) -> Traced:
        """레인 정의 하나의 호스트 식을 계산합니다. 시간 메서드는 시점마다 계산합니다."""
        run = self._host.trace_function(number, self._evaluator)
        rows = max(self._frame.span.full_end, 1) if trace.is_time_method else 1
        positions = np.zeros((rows, len(trace.sites) + 1), dtype=np.int64)
        bad = np.zeros(rows, dtype=np.uint8)
        words: list[int] = []
        for row in range(rows):
            with recording() as found:
                try:
                    run(self._evaluator, *((row,) if trace.is_time_method else ()))
                except Exception as error:
                    self._keep_failure(bad, row, ("trace", number, row), error)
            by_site: list[list[Any]] = [[] for _ in trace.sites]
            for site, value in found:
                by_site[site].append(value)
            for site, (values, kind) in enumerate(zip(by_site, trace.kinds, strict=True)):
                positions[row, site] = len(words)
                words += [self._word(value, kind) for value in values]
            positions[row, -1] = len(words)
        return Traced(positions, np.array(words or [0], dtype=np.int64), bad)

    # ---- 커널의 배치로 바꾸기 --------------------------------------------------------------------

    def _put(self, offset: int, raw: np.ndarray) -> None:
        self._frame.host[offset : offset + raw.size] = raw

    def _raw(self, shape: ValueShape, value: Any) -> np.ndarray:
        """값의 바이트입니다. 스칼라는 8바이트이고, Record 는 numpy 구조체의 바이트 그대로입니다."""
        if shape.record is not None:
            return _bytes_of(np.asarray(value.to_numpy()).reshape(1))
        kind = shape.item or shape.kind
        array = np.asarray(value)
        if array.size != shape.leaves:
            raise ValueError(
                "The element count of the host value differs from the return annotation "
                f"({array.size} ≠ {shape.leaves})"
            )
        if kind == "s":
            return _bytes_of(self._codes(array))
        return _bytes_of(np.ascontiguousarray(array, dtype=np.float64 if kind == "f" else np.int64).reshape(-1))

    def _word(self, value: Any, kind: str) -> int:
        """스칼라 하나의 8바이트를 정수로 나타냅니다. 실수는 비트를 그대로 옮깁니다."""
        if kind == "f":
            return int(np.float64(value).view(np.int64))
        return self._code(value) if kind == "s" else int(value)

    def _codes(self, texts: np.ndarray) -> np.ndarray:
        return np.array([self._code(text) for text in texts.ravel()], dtype=np.int64)

    def _code(self, text: Any) -> int:
        codes = self._frame.codes
        return codes.setdefault(str(text), len(self._layout.strings) - len(codes) - 1)


def _arguments(instance: Any, span: Span) -> np.ndarray:
    values = {
        "policy_id": instance.policy_id,
        "valuation_year": instance.valuation_year,
        "valuation_month": instance.valuation_month,
        "projection_months": instance.projection_months,
        "run_id": getattr(instance, "run_id", None),
        "axis": span.length,
        "origin": span.origin,
        "full_end": span.full_end,
        "loop_end": span.loop_end,
        "num_scenarios": current_lanes(),
    }
    return np.array([int(values[name] or 0) for name in ARGS], dtype=np.int64)


def _bytes_of(array: np.ndarray) -> np.ndarray:
    return array.view(np.uint8)
