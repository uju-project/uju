"""커널 하나의 C 소스를 만듭니다.

소스는 다음 순서입니다.

- **상태(`uju_st`).** 계약 하나를 계산하는 데 쓰는 버퍼의 주소입니다. 호스트의 값, 정의의 값을 저장하는 곳, 지역 배열의
  작업 공간, 지금 계산하는 시나리오가 들어 있습니다. 버퍼의 크기와 위치는 :class:`~uju.compiler.kernel.layout.Layout` 이
  정합니다.
- **저장소의 위치.** `SLOT_<이름>(st, t)` 매크로가 정의의 `t` 시점 값이 있는 곳을 가리킵니다.
- **정의.** 정의마다 `d_<이름>` 함수 하나입니다(:mod:`uju.compiler.kernel.emitter`).
- **실행.** `uju_const` 는 계약 상수를 계약마다 한 번, `uju_lanes` 는 레인 정의를 시나리오 묶음마다 계산합니다. 둘 다
  층의 순서대로 프로퍼티를 계산하고 시간 루프를 돕니다.

`profile` 을 켜면 정의를 부를 때마다 CPU 의 주기 수를 재서 더합니다. `profile_lines` 에 든 정의는 본문의 맨 바깥 문장과
모든 루프도 잽니다. 값은 달라지지 않습니다.
"""

from __future__ import annotations

import contextlib
import functools
from collections.abc import Collection, Iterator

from ...ir import nodes as ir
from ..emit.fills import FillRecord
from ..emit.functions import CompiledFunction, CompiledFunctions, in_order
from ..emit.writer import Writer
from ..failures import CompileError
from ..lanefacts import LaneFacts
from ..layout import Field, ValueShape, align, value_shape
from ..plan import Plan
from ..schedule import CONST, LANE
from .emitter import KernelEmitter
from .functions import FunctionEmitter
from .layout import ARGS, HostSeries, HostText, HostValue, Layout, Site, Slot

_STATE = """\
typedef struct uju_st {
    const uju_args *a;          /* run arguments */
    const char *H;              /* host values */
    const uint8_t *bad;         /* failure code of each host value, 0 when it has a value */
    const char *const *HT;      /* host time methods */
    const uint8_t *const *HTbad;
    char *C;                    /* policy constants */
    char *L;                    /* lane definitions */
    char *const *F;             /* definitions stored for the whole time axis */
    uint64_t *X;                /* scratch space for local arrays */
    const char *Z;              /* zeros */
    const double *pool;         /* values of the tables that differ by scenario */
    const int64_t *const *TRp;  /* host expressions: positions, values and failure codes */
    const int64_t *const *TRv;
    const uint8_t *const *TRbad;
    uju_vi live;                /* mask of the lanes in use */
    uju_vi scen;                /* scenario of each lane */
} uju_st;

#define uju_slot(st, S, t) S(st, t)
"""

_EXPORTS = """\
static int64_t run(uju_st *st, uju_fail *fail, const int64_t *scenarios, void (*program)(uju_ctx *, uju_st *))
{
    uju_ctx ctx;
    ctx.fail = fail;
    ctx.t = -1;
    ctx.scenarios = scenarios;
    if (setjmp(ctx.jmp)) return fail->code;
    program(&ctx, st);
    return 0;
}

/* Computes the policy constants of one policy. Returns the failure code, 0 on success. */
UJU_EXPORT int64_t uju_const(uju_st *st, uju_fail *fail) { return run(st, fail, 0, run_const); }

/* Computes the lane definitions for the scenarios in `st->scen`. */
UJU_EXPORT int64_t uju_lanes(uju_st *st, uju_fail *fail)
{
    return run(st, fail, (const int64_t *)&st->scen, run_lane);
}

UJU_EXPORT int64_t uju_lane_width(void) { return UJU_W; }
"""

#: 계측 빌드의 함수입니다. 더한 주기 수와 부른 횟수를 꺼내면서 0 으로 되돌리는 함수와, 지금의 주기 계수기를 읽는
#: 함수입니다.
_PROFILE_EXPORTS = """
UJU_EXPORT int64_t uju_profile(uint64_t *ticks, uint64_t *calls)
{
    for (int64_t k = 0; k < UJU_COUNTERS; k++) {
        ticks[k] = uju_prof_ticks[k];
        calls[k] = uju_prof_calls[k];
        uju_prof_ticks[k] = 0;
        uju_prof_calls[k] = 0;
    }
    return UJU_COUNTERS;
}

UJU_EXPORT uint64_t uju_cycles(void) { return __builtin_readcyclecounter(); }
"""


class Program:
    """계획 하나의 커널입니다. :meth:`source` 가 소스이고 :attr:`layout` 이 배치입니다."""

    def __init__(
        self,
        plan: Plan,
        *,
        lanes: int = 1,
        check: bool = False,
        profile: bool = False,
        profile_lines: Collection[str] = (),
    ) -> None:
        """`check` 이면 정의를 부를 때마다 결과를 쓸 곳을 정해진 값으로 덮어, 초기화하지 않은 메모리를 읽는 오류를
        찾습니다.
        """
        self.plan = plan
        self.lanes = lanes
        self.check = check
        self.profile = profile
        self.profile_lines = frozenset(profile_lines) if profile else frozenset()
        self.layout = Layout(lanes, unreachable_t=plan.unreachable_t, traces=list(plan.traces.values()))
        for name in (*plan.kernel, *plan.frontier):
            try:
                self.layout.shapes[name] = value_shape(plan.view.definitions[name].returns)
            except ValueError as error:
                raise CompileError(f"{name}: {error}", (name,)) from None
        self._host_numbers: dict[tuple[str, int | None], int] = {}
        self._site_numbers: dict[Site, int] = {}
        self._place()
        #: 레인 정의가 돌려주는 Record 의 균일 필드입니다(:class:`~uju.compiler.lanefacts.LaneFacts`).
        self.uniform_fields = _uniform_fields(plan, self.layout.shapes)
        #: 0 에서 시작하는 저장소를 채운 결과입니다. 개발 도구가 씁니다.
        self.fills: dict[str, list[FillRecord]] = {}
        #: 정의가 부르는 함수입니다.
        self.functions = CompiledFunctions(functools.partial(FunctionEmitter, self))
        self._called: dict[str, CompiledFunction] = {}
        self._functions = [self._function(name) for name in plan.kernel]
        self._runners = [self._runner(program) for program in (CONST, LANE)]

    def _function(self, name: str) -> str:
        emitter = KernelEmitter(self, self.plan.view.definitions[name])
        source = emitter.function()
        self.fills[name] = emitter.fills.records
        self._called |= emitter.called
        self.layout.scratch_size = max(self.layout.scratch_size, emitter.scratch_words * 8)
        return source

    # ---- 저장소의 배치 ---------------------------------------------------------------------------

    def _place(self) -> None:
        """정의마다 값을 저장할 곳을 정합니다."""
        layout, plan = self.layout, self.plan
        sizes = {CONST: 0, LANE: 0}
        for name in plan.kernel:
            program = LANE if name in plan.lane else CONST
            size = layout.shapes[name].leaves * 8 * (self.lanes if program == LANE else 1)
            if name in plan.home and name not in plan.window:
                layout.slots[name] = Slot(program, "full", size, len(layout.full), 0)
                layout.full.append(name)
                continue
            steps = plan.window.get(name, 1)
            form = "window" if name in plan.window else "property"
            layout.slots[name] = Slot(program, form, size, sizes[program], steps)
            sizes[program] = align(sizes[program] + size * steps)
        layout.const_size, layout.lane_size = sizes[CONST], sizes[LANE]
        layout.zero_size = max([8, *(slot.size for slot in layout.slots.values())])
        layout.ends = {name: loop.end for name, loop in plan.home.items()}

    # ---- 정의를 옮길 때 쓰는 것 ------------------------------------------------------------------

    def shape_of(self, name: str) -> ValueShape:
        return self.layout.shapes[name]

    def is_time_method(self, name: str) -> bool:
        return self.plan.view.definitions[name].is_time_method

    def string_code(self, text: str) -> int:
        return self.layout.strings.setdefault(text, len(self.layout.strings))

    def site(self, definition: str, line: int, detail: str, source: tuple[str, int] | None = None) -> int:
        site = Site(definition, line, detail, source)
        if site not in self._site_numbers:
            self._site_numbers[site] = len(self.layout.sites)
            self.layout.sites.append(site)
        return self._site_numbers[site]

    def host_value(self, name: str, shape: ValueShape, read: int | None = None) -> tuple[int, HostValue]:
        """호스트가 계약마다 한 번 넘기는 값과 그 번호입니다. 처음 읽을 때 `H` 에 넣습니다."""
        layout = self.layout
        if (name, read) not in self._host_numbers:
            self._host_numbers[name, read] = len(layout.host)
            layout.host.append(HostValue(name, shape, layout.host_size, read))
            layout.host_size += 8
        number = self._host_numbers[name, read]
        return number, layout.host[number]

    def host_series(self, name: str) -> tuple[int, HostSeries]:
        """호스트가 시점마다 넘기는 시간 메서드와 그 번호입니다."""
        layout = self.layout
        for number, series in enumerate(layout.series):
            if series.name == name:
                return number, series
        shape = layout.shapes[name]
        size = shape.leaves * 8 if shape.record is None else align(shape.record.host_size, 8)
        layout.series.append(HostSeries(name, shape, size))
        return len(layout.series) - 1, layout.series[-1]

    def host_text(self, record: str, field: Field) -> HostText:
        """호스트의 Record `record` 에 있는 문자 필드입니다."""
        layout = self.layout
        for text in layout.texts:
            if (text.record, text.field) == (record, field.name):
                return text
        layout.texts.append(HostText(record, field.name, layout.host_size))
        layout.host_size += field.leaves * 8
        return layout.texts[-1]

    @contextlib.contextmanager
    def timed(self, writer: Writer, label: str) -> Iterator[None]:
        """안에서 쓰는 코드의 주기 수를 잽니다. `label` 은 배치의 `profile` 에 적을 이름입니다."""
        number, start = len(self.layout.profile), writer.fresh("pc")
        self.layout.profile.append(label)
        writer.line(f"const uint64_t {start} = __builtin_readcyclecounter();")
        yield
        writer.line(f"uju_prof_ticks[{number}] += __builtin_readcyclecounter() - {start}; uju_prof_calls[{number}]++;")

    # ---- 소스 ------------------------------------------------------------------------------------

    def source(self) -> str:
        """C 소스 전체입니다."""
        head = ["/* Source generated by uju.compiler - do not edit. */", f"#define UJU_W {self.lanes}"]
        if self.check:
            head.append("#define UJU_CHECK 1")
        arguments = "".join(f"    int64_t {name};\n" for name in ARGS)
        head += ['#include "uju_array.h"\n', f"typedef struct uju_args {{\n{arguments}}} uju_args;\n", _STATE]
        head += [f"#define SLOT_{name}(st, t) {_place_of(slot)}" for name, slot in self.layout.slots.items()]
        head.append("")
        exports = [_EXPORTS]
        if self.profile:
            head += [
                f"#define UJU_COUNTERS {max(len(self.layout.profile), 1)}",
                "static uint64_t uju_prof_ticks[UJU_COUNTERS], uju_prof_calls[UJU_COUNTERS];\n",
            ]
            exports.append(_PROFILE_EXPORTS)
        called = [function.source for function in in_order(self._called.values())]
        return "\n".join([*head, *called, *self._functions, *self._runners, *exports])

    def _runner(self, program: str) -> str:
        """프로그램 하나의 정의를 층의 순서대로 계산하는 C 함수입니다."""
        writer = Writer()
        for phase in self.plan.phases[program]:
            writer.line(f"/* layer {phase.layer} */")
            if phase.properties:
                writer.line("ctx->t = -1;")
            for name in phase.properties:
                self._call(writer, name, "0")
            for loop in phase.loops:
                end = f"st->a->{loop.end}"
                span = f"int64_t t = 0; t < {end}; t++" if loop.forward else f"int64_t t = {end} - 1; t >= 0; t--"
                with writer.block(f"for ({span})"):
                    writer.line("ctx->t = t;")
                    for name in loop.names:
                        self._call(writer, name, "t")
        return "\n".join([f"static void run_{program}(uju_ctx *ctx, uju_st *st)", "{", *writer.lines, "}\n"])

    def _call(self, writer: Writer, name: str, t: str) -> None:
        with self.timed(writer, name) if self.profile else contextlib.nullcontext():
            writer.line(f"d_{name}(ctx, st, {t});")


def _place_of(slot: Slot) -> str:
    """`t` 시점의 값이 있는 곳을 가리키는 C 식입니다."""
    if slot.form == "full":
        return f"((st)->F[{slot.offset}] + (t) * {slot.size})"
    start = f"(st)->{'C' if slot.program == CONST else 'L'} + {slot.offset}"
    return f"({start})" if slot.form == "property" else f"({start} + ((t) & {slot.steps - 1}) * {slot.size})"


def _uniform_fields(plan: Plan, shapes: dict[str, ValueShape]) -> dict[str, dict[str, Field]]:
    """레인 정의가 돌려주는 Record 의 균일 필드입니다.

    모든 필드가 균일하다고 보고 시작해, 레인 값을 쓰는 필드를 뺍니다. 한 정의의 판정이 그것을 읽는 정의의 판정을
    바꾸므로 더 빠지지 않을 때까지 되풀이합니다.
    """
    uniform = {
        name: {field.name: field for field in record.fields}
        for name in plan.kernel
        if name in plan.lane and (record := shapes[name].record) is not None
    }
    settled = False
    while not settled:
        settled = True
        for name, fields in uniform.items():
            definition: ir.Definition = plan.view.definitions[name]
            inference = plan.inferences[name]
            facts = LaneFacts(definition, inference, lane=True, reads_lane=plan.lane.__contains__, uniform=uniform)
            for field in facts.lane_fields.intersection(fields):
                del fields[field]
                settled = False
    return uniform
