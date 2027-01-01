"""커널의 정의 하나를 C 함수로 옮깁니다. 다른 정의와 호스트의 값을 읽는 식을 더합니다."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...ir import nodes as ir
from ...tables.codes import GRID_REF_WIDTH
from ..emit.values import T, Val, c_float, leaf_type
from ..failures import Failure
from ..lanefacts import LaneFacts
from ..layout import INFERRED_KINDS, Field, ValueShape
from ..schedule import Loop
from .functions import FunctionCalls

if TYPE_CHECKING:
    from .program import Program

#: 정의가 `self.<이름>` 으로 읽을 수 있는 실행 인자입니다.
_RUN_SCALARS = frozenset({"policy_id", "valuation_year", "valuation_month", "projection_months", "run_id"})


class KernelEmitter(FunctionCalls):
    """커널의 정의 하나입니다."""

    scratch_base = "st->X"

    def __init__(self, program: Program, definition: ir.Definition) -> None:
        plan = program.plan
        lane = definition.name in plan.lane
        inference, uniform = plan.inferences[definition.name], program.uniform_fields
        facts = LaneFacts(definition, inference, lane=lane, reads_lane=plan.lane.__contains__, uniform=uniform)
        super().__init__(program, definition, inference, lane=lane, facts=facts)
        self.program = program
        self.plan = plan
        #: 호스트 식(노드의 `id`)의 번호입니다.
        self._sites: dict[int, int] = {}
        self._trace = plan.traces.get(definition.name)
        if self._trace is not None:
            nodes = ir.walk(definition.body)
            self._sites = {id(nodes[position]): number for number, position in enumerate(self._trace.sites)}
            #: 배치의 `traces` 에서 이 정의의 위치입니다.
            self._trace_number = list(plan.traces).index(definition.name)

    # ---- 함수 ------------------------------------------------------------------------------------

    def head(self) -> str:
        return f"static void d_{self.name}(uju_ctx *ctx, uju_st *st, int64_t t)"

    def return_place(self) -> str:
        return f"uju_slot(st, SLOT_{self.name}, t)"

    def open(self) -> None:
        super().open()
        if self._trace is not None:
            # 호스트 식 k 의 이번 시점 값은 `TRv` 의 `trp[k]` 부터 `trp[k + 1]` 앞까지입니다. `tc<k>` 는 다음에 읽을
            # 값의 위치입니다.
            count = len(self._trace.sites)
            self.line(f"const int64_t *trp = st->TRp[{self._trace_number}] + t * {count + 1};")
            self.line("int64_t " + ", ".join(f"tc{k} = trp[{k}]" for k in range(count)) + ";")

    def open_return(self) -> None:
        if self.name not in self.plan.carries:
            super().open_return()

    # ---- 문장 ------------------------------------------------------------------------------------

    def statement(self, node: ir.Node) -> None:
        timed = self.fills.depth == 1 or isinstance(node, ir.ForRange | ir.While)
        if self.drafting or not timed or self.name not in self.program.profile_lines:
            super().statement(node)
            return
        with self.program.timed(self, f"{self.name}:{node.line} {ir.kind_name(node)}"):
            super().statement(node)

    def carry_into(self, call: ir.Call) -> None:
        if self.plan.carries.get(self.name) == id(call.args[-1]):
            self.line("/* in-place carry */")
        else:
            super().carry_into(call)

    # ---- 식 --------------------------------------------------------------------------------------

    def expr(self, node: ir.Node) -> Val:
        number = self._sites.get(id(node))
        return super().expr(node) if number is None else self._traced(node, number)

    def is_uniform(self, node: ir.Node) -> bool:
        return self.facts.uniform_read(node)

    def expr_run_scalar(self, node: ir.RunScalar) -> Val:
        if node.name == "scenario_id":
            if not self.lane_def:
                raise self.fail(node, "a policy-constant definition reads scenario_id")
            return Val("st->scen", T("i", lane=True))
        if node.name not in _RUN_SCALARS:
            raise self.fail(node, f"Run scalar {node.name} cannot be read in a kernel")
        return Val(f"st->a->{node.name}", T("i"))

    def read_property(self, node: ir.ModelRead) -> Val:
        name = node.name
        if name in self.plan.host:
            return self._host_value(node, name, self.unit.shape_of(name))
        return self.read_place(f"SLOT_{name}(st, 0)", self._stored_type(node))

    def _stored_type(self, node: ir.ModelRead) -> T:
        """커널이 저장한 정의의 값의 타입입니다."""
        lane = node.name in self.plan.lane
        if lane and not self.lane_def:
            raise self.fail(node, f"a policy-constant definition reads the lane definition {node.name}")
        return T.of(self.unit.shape_of(node.name), lane=lane)

    # ---- 시간 메서드 -----------------------------------------------------------------------------

    def read_time(self, node: ir.ModelRead, index: Val) -> Val:
        """시간 메서드의 값입니다. 시간 축 밖의 시점은 실패하고, 계산이 끝난 뒤의 시점은 0 입니다."""
        name = node.name
        if name in self.plan.host:
            return self._read_series(node, index)
        t = self._stored_type(node)
        loop = self.plan.home[name]
        ahead = self._ahead(node, loop)
        if index.t.lane:
            if not t.scalar:
                raise self.fail(node, "reads an array or a Record at a time that differs per lane")
            return self._gather_times(node, index, t, loop, ahead)
        now = self._offset_from_now(node)
        i = self.temp(index, "ti").code
        end = f"st->a->{loop.end}"
        if now != 0:
            self._require_axis(i, node)
        if ahead:
            condition = f"({i} < {end}) && ({ahead.format(i=i)})"
            self.raise_if(condition, node, Failure.TIME_ORDER, f"{name}() is read before it is computed")
        place = f"SLOT_{name}(st, {i})"
        own = self.plan.home.get(self.name)
        covered = own is not None and (loop.full_span or not own.full_span)
        if not (covered and now is not None and now <= 0):
            place = f"({i} < {end} ? (const char *){place} : st->Z)"
        return self.read_place(place, t)

    def _offset_from_now(self, node: ir.ModelRead) -> int | None:
        """시간 메서드가 `t + k` 시점을 읽으면 `k` 입니다. 다른 시점이거나 프로퍼티가 읽으면 `None` 입니다."""
        if not self.definition.is_time_method:
            return None
        return {ir.IndexForm.T: 0, ir.IndexForm.SHIFT: node.offset}.get(node.form)

    def _require_axis(self, i: str, node: ir.ModelRead) -> None:
        detail = f"the time of {node.name}() is outside the time axis"
        self.raise_if(f"{i} < 0 || {i} >= st->a->axis", node, Failure.INDEX, detail)

    def _ahead(self, node: ir.ModelRead, loop: Loop) -> str:
        """시점 `{i}` 의 값을 아직 계산하지 않았는지 확인하는 C 식입니다. 확인할 필요가 없으면 빈 문자열입니다."""
        if id(node) not in self.plan.order_checks:
            return ""
        ahead = "{i} > t" if loop.forward else "{i} < t"
        late = loop.names.index(node.name) >= loop.names.index(self.name)
        return f"{ahead} || {{i}} == t" if late else ahead

    def _gather_times(self, node: ir.ModelRead, index: Val, t: T, loop: Loop, ahead: str) -> Val:
        """레인마다 다른 시점의 값을 모읍니다."""
        name = node.name
        index = self.temp(index, "ti")
        out = self.variable(T(t.kind, lane=True), "g")
        outside = self.site(node, f"the time of {name}() is outside the time axis")
        with self.block(f"UJU_LANES(l) if (({self.mask})[l])"):
            self.line(f"int64_t i = {index.code}[l];")
            self.line(f"if (i < 0 || i >= st->a->axis) uju_raise(ctx, {Failure.INDEX}, {outside}, l, i, st->a->axis);")
            with self.block(f"if (i < st->a->{loop.end})"):
                if ahead:
                    early = self.site(node, f"{name}() is read before it is computed")
                    condition = ahead.format(i="i")
                    self.line(f"if ({condition}) uju_raise(ctx, {Failure.TIME_ORDER}, {early}, l, i, t);")
                stored = f"((const {leaf_type(t.kind)} *)SLOT_{name}(st, i))"
                self.line(f"{out}[l] = {stored}[{'l' if t.lane else 0}];")
        return self.from_leaf(out, t.kind, lane=True)

    # ---- 호스트의 값 -----------------------------------------------------------------------------

    def _require_host(self, failure: str, node: ir.Node, detail: str, source: tuple[str, int], row: str) -> None:
        """호스트가 계산하지 못한 값이면 실패합니다.

        `failure` 는 호스트의 실패 코드를 읽는 C 식입니다. 0 이면 값이 있습니다.
        """
        site = self.program.site(self.name, node.line, detail, source)
        self.raise_at(failure, Failure.HOST, site, first=failure, second=row)

    def _host_value(self, node: ir.Node, name: str, shape: ValueShape, read: int | None = None) -> Val:
        number, value = self.program.host_value(name, shape, read)
        self._require_host(f"st->bad[{number}]", node, f"host value {name}", ("value", number), "0")
        place = f"st->H + {value.offset}"
        if not shape.scalar:
            place = f"*(const char *const *)({place})"
        return self.read_place(place, T.of(shape, host=name))

    def _read_series(self, node: ir.ModelRead, index: Val) -> Val:
        """호스트가 계산하는 시간 메서드의 값입니다."""
        name = node.name
        if index.t.lane:
            raise self.fail(node, "reads a host time method at a time that differs per lane")
        number, series = self.program.host_series(name)
        i = self.temp(index, "ti").code
        self._require_axis(i, node)
        inside = f"{i} < st->a->full_end"
        failure = f"({inside} ? st->HTbad[{number}][{i}] : 0)"
        self._require_host(failure, node, f"host value {name}", ("series", number), i)
        place = f"({inside} ? st->HT[{number}] + {i} * {series.size} : st->Z)"
        return self.read_place(place, T.of(series.shape, host=name))

    def _traced(self, node: ir.Node, site: int) -> Val:
        """호스트 식의 다음 값입니다."""
        assert self._trace is not None
        j, kind = self._trace_number, self._trace.kinds[site]
        with self.block(f"if (tc{site} >= trp[{site + 1}])"):
            detail = f"host expression {self.name}"
            self._require_host(f"st->TRbad[{j}][t]", node, detail, ("trace", j), "t")
            self.raise_if("1", node, Failure.TRACE, f"{detail} has too few values")
        return self.temp(Val(f"((const {leaf_type(kind)} *)st->TRv[{j}])[tc{site}++]", T(kind)), "h")

    def field_pointer(self, record: Val, field: Field) -> str:
        if not record.t.host:
            return super().field_pointer(record, field)
        return f"(({leaf_type(field.kind)} *)({record.code} + {field.host_offset}))"

    def field_value(self, record: Val, field: Field, node: ir.Node, *, uniform: bool = False) -> Val:
        if not record.t.host or field.kind in ("f", "i"):
            return super().field_value(record, field, node, uniform=uniform)
        if field.kind == "b":
            raise self.fail(node, "the kernel cannot read a bool field of a host Record")
        if self.unit.is_time_method(record.t.host):
            raise self.fail(node, f"the kernel cannot read a string field of the host time method {record.t.host}")
        place = f"st->H + {self.program.host_text(record.t.host, field).offset}"
        return self.read_place(place, T("array", item="s", shape=field.shape) if field.shape else T("s"))

    def expr_input_read(self, node: ir.InputRead) -> Val:
        if node.method == "grid_cell":
            return self._grid_cell(node)
        found = self.inference.type_of(node).kind
        kind = INFERRED_KINDS.get(found)
        if kind is None:
            raise self.fail(node, f"the value of the input read {node.method} is not a scalar ({found})")
        position = next(k for k, read in enumerate(self.definition.input_reads()) if read is node)
        return self._host_value(node, self.name, ValueShape(kind), position)

    def _grid_cell(self, node: ir.InputRead) -> Val:
        """`grid_cell(참조, 시나리오, 달, default=…)` 입니다. 참조는 `grid_ref` 가 만든 정수 배열입니다."""
        if len(node.args) != 3:
            raise self.fail(node, "grid_cell takes a reference, a scenario and a month")
        reference, scenario, month = (self.expr(arg) for arg in node.args)
        if (reference.t.kind, reference.t.item, reference.t.lane) != ("array", "i", False):
            raise self.fail(node, "the reference of grid_cell must be an integer array (policy constant)")
        # 런타임은 참조의 다섯 자리를 읽습니다. 짧은 배열이면 배열 밖을 읽습니다.
        if reference.t.shape != (GRID_REF_WIDTH,):
            raise self.fail(node, f"the reference of grid_cell must be an array of {GRID_REF_WIDTH} integers")
        has_default, default = 0, 0.0
        for key, value in node.keywords:
            if key != "default":
                raise self.fail(node, f"grid_cell does not accept the keyword {key}")
            given = self.expr(value)
            if not given.known:
                raise self.fail(node, "the default of grid_cell must be a constant")
            has_default, default = 1, float(given.const)
        self.program.layout.uses_grid = True
        lane = scenario.t.lane or month.t.lane
        at = ", ".join(self.cast(value, T("i", lane=lane)).code for value in (scenario, month))
        arguments = f"st->pool, {reference.code}, {at}, {has_default}, {c_float(default)}"
        return Val(self.checked("grid_cell", arguments, node, "grid_cell", lane=lane), T("f", lane=lane))
