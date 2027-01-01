"""준비 프로그램을 실행해 해석기에 값을 넘깁니다.

해석기가 정의를 읽으면 :class:`PrepRunner` 가 C 로 계산하고 파이썬의 값으로 바꿉니다. C 가 계산하지 못했거나 계산하다
실패했으면 :data:`~uju.ir.interpret.UNPREPARED` 입니다. 그러면 해석기가 그 정의를 다시 계산하므로 값과 예외가 해석기와
같습니다.
"""

from __future__ import annotations

import contextlib
import ctypes
import dataclasses
import functools
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import numpy as np

from ... import timeaxis
from ...ir import nodes as ir
from ...ir.interpret import UNPREPARED, Evaluator
from ...ir.model import ProductView
from ...ir.pyfunction import expression_function
from ...lanes import current_lanes
from ...spec import model_spec
from ..failures import Failure, failure_of
from .layout import RUN_SCALARS, InputSite, PrepLayout
from .library import ReadInput, load_library, math_functions, vector_power
from .tableview import TableView
from .words import Buffer, value_decoder, write_scalar


class PrepRunner:
    """상품 하나의 준비 프로그램입니다. 해석기가 값을 읽는 :class:`uju.ir.interpret.Prepared` 입니다."""

    def __init__(self, library: Path, layout: PrepLayout, view: ProductView) -> None:
        self.layout = layout
        self._library = load_library(library.resolve())
        self._read_input = ReadInput(self._on_read_input)
        self._input_functions = [_input_function(view, site) for site in layout.inputs]
        self._numbers = {entry.name: number for number, entry in enumerate(layout.entries)}
        self._decoders = [
            value_decoder(entry.shape, view.definitions[entry.name].returns, entry.unbounded, self._text)
            for entry in layout.entries
        ]
        self._status = np.zeros(layout.properties + 1, dtype=np.int8)
        self._values = Buffer(layout.values_size)
        self._input_status = np.zeros(len(layout.inputs) + 1, dtype=np.int8)
        self._input_values = Buffer(8 * len(layout.inputs))
        self._run_values = Buffer(8 * len(RUN_SCALARS))
        self._grow(0)
        self._tables: TableView | None = None
        self._evaluator: Evaluator | None = None
        #: C 가 계산하는 동안 난 예외 가운데, 정의의 실패가 아닌 것입니다. 사용자가 실행을 멈춘 `KeyboardInterrupt` 가
        #: 그렇습니다.
        self._interrupt: BaseException | None = None

    # ---- 계약 ------------------------------------------------------------------------------------

    @contextlib.contextmanager
    def policy(self, evaluator: Evaluator) -> Iterator[None]:
        """`evaluator` 의 인스턴스가 가리키는 계약을 시작합니다. 안에서 `evaluator` 는 C 의 값을 읽습니다."""
        self._evaluator = evaluator
        self._begin(evaluator.instance)
        evaluator.prepared = self
        try:
            yield
        finally:
            evaluator.prepared = self._evaluator = None
            self._report_tables(evaluator.instance)

    def set_end(self, full_end: int) -> None:
        """계산이 끝나는 시점을 알게 된 뒤에 부릅니다. 그 전에는 시간 메서드를 해석기가 계산합니다."""
        self._library.uju_prep_set_end(full_end)

    def _begin(self, instance: Any) -> None:
        self._initialize(instance)
        spec, projection = model_spec(type(instance)), instance.projection_months
        length = timeaxis.axis_length(spec.calc_end_max, None if projection is None else int(projection)) or 0
        if length > self._length:
            self._grow(length)
        for status in (self._status, self._time_status, self._input_status):
            status.fill(0)
        self._library.uju_prep_buffers(
            self._status.ctypes.data,
            self._values.address,
            self._time_status.ctypes.data,
            self._time_values.address,
            self._input_status.ctypes.data,
            self._input_values.address,
        )
        full_end = length if length and spec.end_point is None else -1
        self._library.uju_prep_begin(length, full_end, current_lanes())
        for number, name in enumerate(RUN_SCALARS):
            kind = "s" if name == "policy_file_stem" else "i"
            failure = self._fetch(functools.partial(getattr, instance, name), kind, self._run_values, number)
            self._library.uju_prep_set_run(number, self._run_values.integers[number], failure)

    def _initialize(self, instance: Any) -> None:
        """라이브러리가 이 실행기와, 인스턴스의 표를 쓰게 합니다."""
        tables = self._tables
        if self.layout.uses_tables:
            flat = instance._get_flat_tables()
            if tables is None or tables.tables is not flat:
                tables = TableView(flat, instance._get_table_pool().strings)
        if self._library.owner is self and tables is self._tables:
            return
        address = None if tables is None else ctypes.addressof(tables.struct)
        if not self._library.uju_prep_init(address, math_functions(), vector_power, self._read_input):
            raise MemoryError("not enough memory for the prep program")
        self._library.owner, self._tables = self, tables

    def _grow(self, length: int) -> None:
        """시간 메서드의 버퍼를 길이가 `length` 인 시간 축에 맞게 만듭니다."""
        self._length = length
        self._time_status = np.zeros(length * self.layout.time_methods + 1, dtype=np.int8)
        self._time_values = Buffer(length * self.layout.step_size)

    def _report_tables(self, instance: Any) -> None:
        """C 가 처음 읽은 표를 표 풀에 알립니다."""
        if self._tables is None:
            return
        numbers = ctypes.POINTER(ctypes.c_int64)()
        count = self._library.uju_prep_reads(ctypes.byref(numbers))
        for number in numbers[:count]:
            instance._get_table_pool().mark_read(self._tables.names[number])

    def fallbacks(self) -> dict[str, int]:
        """정의마다, C 가 계산하다 해석기에 넘긴 횟수입니다. 라이브러리를 불러온 뒤로 더한 것입니다."""
        entries = self.layout.entries
        counts = self._library.uju_prep_fallbacks()[: len(entries)]
        return {entry.name: count for entry, count in zip(entries, counts, strict=True) if count}

    # ---- 값 --------------------------------------------------------------------------------------

    def value(self, name: str) -> Any:
        return self._value(name, 0)

    def value_at(self, name: str, t: Any) -> Any:
        whole = isinstance(t, int | np.integer) and not isinstance(t, bool)
        return self._value(name, int(t)) if whole else UNPREPARED

    def _value(self, name: str, t: int) -> Any:
        number = self._numbers.get(name)
        if number is None:
            return UNPREPARED
        computed = self._library.uju_prep_get(number, t)
        if self._interrupt is not None:
            interrupt, self._interrupt = self._interrupt, None
            raise interrupt
        if not computed:
            return UNPREPARED
        entry, buffer, start = self.layout.entries[number], self._values, 0
        if entry.is_time_method:
            buffer, start = self._time_values, t * self.layout.step_size
        return self._decoders[number](buffer, (start + entry.offset) // 8)

    # ---- 호스트가 읽는 값 ------------------------------------------------------------------------

    def _on_read_input(self, number: int, name: int) -> int:
        """C 가 호스트의 입력이 필요할 때 부릅니다(`uju_read_input`). `name` 은 C 가 만든 필드 이름의 코드입니다."""
        site, function = self.layout.inputs[number], self._input_functions[number]
        try:
            read = functools.partial(function, self._evaluator, *([self._text(name)] if site.named else []))
            return self._fetch(read, site.kind, self._input_values, number)
        except BaseException as error:  # C 를 거쳐서는 예외를 낼 수 없습니다. `_value` 가 다시 냅니다.
            self._interrupt = error
            return Failure.FALLBACK

    def _fetch(self, read: Callable[[], Any], kind: str, buffer: Buffer, at: int) -> int:
        """값을 읽어 버퍼에 쓰고 0 을 반환합니다. 실패하면 실패 코드입니다."""
        try:
            value = read()
        except Exception as error:
            return failure_of(error)
        return 0 if write_scalar(buffer, at, kind, value, self._intern) else Failure.FALLBACK

    # ---- 문자 ------------------------------------------------------------------------------------

    def _text(self, code: int) -> str:
        """코드가 가리키는 문자입니다."""
        if code >= 0:
            return self.layout.strings[code]
        size = ctypes.c_int64()
        address = self._library.uju_prep_text(code, ctypes.byref(size))
        return ctypes.string_at(address, size.value).decode("utf-8", "surrogatepass")

    def _intern(self, text: str) -> int | None:
        """이 계약에서 쓰는 문자의 코드입니다. UTF-8 로 적을 수 없으면 `None` 입니다."""
        try:
            data = text.encode("utf-8")
        except UnicodeEncodeError:
            return None
        code = ctypes.c_int64()
        return code.value if self._library.uju_prep_intern(data, len(data), ctypes.byref(code)) else None


def _input_function(view: ProductView, site: InputSite) -> Callable[..., Any]:
    """입력 읽기 하나를 해석기로 실행하는 함수입니다. 필드의 이름을 C 가 만들면 그 이름을 인자로 받습니다."""
    definition = view.definitions[site.definition]
    node = definition.input_reads()[site.position]
    if not site.named:
        return expression_function(definition, node, view.returns)
    named = dataclasses.replace(node, args=(ir.Local(node.line, "label"), *node.args[1:]))
    return expression_function(definition, named, view.returns, "label")
