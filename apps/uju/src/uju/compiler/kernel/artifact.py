"""컴파일한 커널로 계약을 계산합니다."""

from __future__ import annotations

import ctypes
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path

import numpy as np

from ..failures import Failure, error_type
from ..schedule import LANE
from .host import Frame
from .layout import Layout, Site


class KernelError(Exception):
    """커널이 계약을 계산하다 실패했습니다."""

    def __init__(
        self,
        code: int,
        site: Site,
        *,
        t: int,
        scenario: int = -1,
        ints: tuple[int, int] = (0, 0),
        cause: Exception | None = None,
    ) -> None:
        self.code = code
        self.definition = site.definition
        self.line = site.line
        self.detail = site.detail
        #: 계산하던 시점과 시나리오입니다. 프로퍼티의 시점과 계약 상수의 시나리오는 -1 입니다.
        self.t = t
        self.scenario = scenario
        #: 커널이 남긴 정수입니다. 표 읽기가 실패하면 표 이름의 코드 같은 것입니다(`runtime/uju_rt.h`).
        self.ints = ints
        #: 호스트가 계산하지 못한 값을 읽었으면 호스트의 예외입니다.
        self.cause = cause
        #: 파이썬 경로가 같은 곳에서 내는 예외의 종류입니다.
        self.error_type = error_type(code) if cause is None else type(cause)
        super().__init__(str(self))

    def __str__(self) -> str:
        text = (
            f"{self.error_type.__name__}: {self.detail} at {self.definition} "
            f"(line {self.line}, t={self.t}, scenario {self.scenario})"
        )
        return text if self.cause is None else f"{text} ← {type(self.cause).__name__}: {self.cause}"


class _Fail(ctypes.Structure):
    """`uju_fail` 입니다."""

    _fields_ = [
        ("code", ctypes.c_int64),
        ("site", ctypes.c_int64),
        ("t", ctypes.c_int64),
        ("scenario", ctypes.c_int64),
        ("ints", ctypes.c_int64 * 2),
    ]


def _state_type(lanes: int) -> type[ctypes.Structure]:
    """`uju_st` 입니다(:mod:`uju.compiler.kernel.program`)."""
    pointers = ("a", "H", "bad", "HT", "HTbad", "C", "L", "F", "X", "Z", "pool", "TRp", "TRv", "TRbad")
    fields = [(name, ctypes.c_void_p) for name in pointers]
    fields += [(name, ctypes.c_int64 * lanes) for name in ("live", "scen")]
    return type("uju_st", (ctypes.Structure,), {"_fields_": fields})


class Artifact:
    """불러온 커널입니다.

    정의의 값을 저장하는 버퍼는 한 번 만들어 모든 계약이 다시 씁니다. 커널이 루프가 도는 시점의 값을 모두 새로 쓰므로
    계약마다 비우지 않아도 됩니다.
    """

    def __init__(self, library: Path, layout: Layout) -> None:
        self.library = ctypes.CDLL(str(library))
        self.layout = layout
        self.library.uju_lane_width.restype = ctypes.c_int64
        width = self.library.uju_lane_width()
        if width != layout.lanes:
            raise ValueError(f"The lane width of the artifact ({width}) differs from the layout ({layout.lanes})")
        for function in (self.library.uju_const, self.library.uju_lanes):
            function.restype = ctypes.c_int64
            function.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        self._state_type = _state_type(layout.lanes)
        self._const = _buffer(layout.const_size)
        self._lane = _buffer(layout.lane_size)
        self._scratch = _buffer(layout.scratch_size)
        self._zero = _buffer(layout.zero_size)
        #: 시간 축 전체를 저장하는 정의의 버퍼와, 그 버퍼를 만든 시간 축의 길이입니다.
        self._full: list[np.ndarray] = []
        self._length = -1

    def run(self, frame: Frame, scenarios: Sequence[int]) -> Iterator[Sequence[int]]:
        """계약 하나를 계산합니다. 시나리오를 묶음마다 계산하고, 계산한 묶음을 냅니다.

        묶음의 값은 다음 묶음을 계산하기 전에 :meth:`values` 로 읽습니다. 실패하면 :class:`KernelError` 입니다.
        """
        length, limit, lanes = frame.span.length, self.layout.unreachable_t, self.layout.lanes
        if limit is not None and length > limit:
            raise ValueError(
                f"Time axis length {length} exceeds what the artifact assumes (t < {limit}); a projection length "
                "at which branches guarded by a large constant time could run is not supported"
            )
        if length != self._length:
            self._full = [_buffer(length * self.layout.slots[name].size) for name in self.layout.full]
            self._length = length
        tables = [
            _addresses(arrays)
            for arrays in (
                frame.series,
                frame.series_bad,
                self._full,
                [trace.positions for trace in frame.traces],
                [trace.values for trace in frame.traces],
                [trace.bad for trace in frame.traces],
            )
        ]
        state = self._state_type()
        state.a, state.H, state.bad = _address(frame.arguments), _address(frame.host), _address(frame.bad)
        state.C, state.L = _address(self._const), _address(self._lane)
        state.X, state.Z, state.pool = _address(self._scratch), _address(self._zero), _address(frame.pool)
        state.HT, state.HTbad, state.F, state.TRp, state.TRv, state.TRbad = map(ctypes.addressof, tables)
        self._call(self.library.uju_const, state, frame)
        for start in range(0, len(scenarios), lanes):
            batch = scenarios[start : start + lanes]
            for lane in range(lanes):
                in_use = lane < len(batch)
                state.live[lane] = -1 if in_use else 0
                state.scen[lane] = batch[lane] if in_use else batch[0]
            self._call(self.library.uju_lanes, state, frame)
            yield batch

    def _call(self, function: ctypes._CFuncPtr, state: ctypes.Structure, frame: Frame) -> None:
        fail = _Fail()
        if not function(ctypes.byref(state), ctypes.byref(fail)):
            return
        site, ints = self.layout.sites[fail.site], (fail.ints[0], fail.ints[1])
        cause = None
        if fail.code == Failure.HOST and site.source is not None:
            cause = frame.errors.get((*site.source, fail.ints[1]))
        raise KernelError(fail.code, site, t=fail.t, scenario=fail.scenario, ints=ints, cause=cause)

    def values(self, name: str, stop: int = 1) -> np.ndarray:
        """마지막으로 계산한 정의의 값입니다. 축은 시점, 값 안의 스칼라, 레인입니다.

        시간 메서드는 `stop` 앞까지의 시점이고, 프로퍼티는 시점이 하나입니다. 계약 상수는 레인이 하나입니다. Record 는
        정수로 읽은 8바이트입니다. 보존 창만 남기는 정의는 읽을 수 없습니다.
        """
        slot, shape = self.layout.slots[name], self.layout.shapes[name]
        if slot.form == "window":
            raise ValueError(f"{name} is a retention window and cannot be read")
        lane = slot.program == LANE
        if slot.form == "full":
            buffer, start = self._full[slot.offset], 0
        else:
            buffer, start, stop = self._lane if lane else self._const, slot.offset // 8, 1
        words = buffer[start : start + stop * slot.size // 8].copy()
        dtype = np.float64 if "f" in (shape.kind, shape.item) else np.int64
        return words.view(dtype).reshape(stop, shape.leaves, self.layout.lanes if lane else 1)

    # ---- 계측 ------------------------------------------------------------------------------------

    def profile(self) -> dict[str, tuple[int, int]]:
        """계측 빌드에서 이름마다 쓴 주기 수와 부른 횟수입니다. 지난번에 읽은 뒤로 더한 것입니다."""
        names = self.layout.profile
        if not names:
            raise ValueError("not a profiling build (`Program(profile=True)`)")
        ticks, calls = (ctypes.c_uint64 * len(names))(), (ctypes.c_uint64 * len(names))()
        self.library.uju_profile(ticks, calls)
        found: dict[str, tuple[int, int]] = {}
        for name, spent, count in zip(names, ticks, calls, strict=True):
            total, times = found.get(name, (0, 0))
            found[name] = (total + spent, times + count)
        return found

    def cycles(self) -> int:
        """계측 빌드에서 읽은 지금의 주기 계수기입니다."""
        self.library.uju_cycles.restype = ctypes.c_uint64
        return self.library.uju_cycles()


def _buffer(size: int) -> np.ndarray:
    """`size` 바이트의 버퍼입니다. 크기가 0 이어도 주소가 있게 8바이트는 만듭니다."""
    return np.zeros(max((size + 7) // 8, 1), dtype=np.uint64)


def _address(array: np.ndarray) -> int:
    return array.ctypes.data


def _addresses(arrays: Iterable[np.ndarray]) -> ctypes.Array:
    """주소를 이어 쓴 C 배열입니다."""
    found = [_address(array) for array in arrays] or [0]
    return (ctypes.c_void_p * len(found))(*found)
