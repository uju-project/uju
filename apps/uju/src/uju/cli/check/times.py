"""`uju check` 의 점검 가운데 시점을 보는 것들입니다.

투영 지평선의 영향, 시간 배열을 넘는 첨자, 같은 층을 읽는 첨자를 봅니다.
"""

from __future__ import annotations

import math
from collections.abc import Iterable

from uju.analysis.analyzer import ModelAnalyzer
from uju.analysis.axisreads import HorizonRead, TimeForm, always_overflowing, horizon_reads
from uju.analysis.info import SameStepRead
from uju.definitions import DefinitionKind
from uju.plural import listed
from uju.timeaxis import Direction

from .. import output as cli_output
from .closure import Closure
from .lines import emit

#: 화면에 하나씩 적는, 순서로 풀린 읽기의 수. JSON 출력에는 모두 적습니다.
_RESOLVED_SHOWN = 10


# =============================================================================
# 투영 지평선
# =============================================================================
def report_horizon(closure: Closure) -> None:
    """투영 지평선(`[run] projection_months`)이 기록 변수의 값에 영향을 주는지 보고합니다.

    만기가 지평선 뒤인 계약은 지평선에서 계산이 끝납니다. 앞 시점만 읽는 변수는 지평선 안에서 값이 같지만, 현가처럼 뒤
    시점을 읽는 정의가 폐포에 있으면 대개 지평선까지만 반영한 값이 됩니다. 뒤의 층이 지평선 뒤일 수 있는 시점에서 읽는
    층은 만기까지 계산하므로(`uju.compiler.schedule`), 문구는 「만기까지 계산한 값과 다를 수 있다」고만 말합니다.
    """
    horizon = closure.inputs.job.get("projection_months")
    cap = closure.spec.calc_end_max
    if horizon and cap and horizon != cap:
        if horizon < cap:
            message = (
                f"projection_months = {horizon} < uju_spec.calc_end_max = {cap}. A policy that matures after the "
                "horizon is cut there, and for such a policy the 'horizon-dependent' variables below can differ from "
                f"the values computed to maturity. To compute all the way to maturity, set projection_months >= {cap}."
            )
        else:
            message = (
                f"projection_months = {horizon} > uju_spec.calc_end_max = {cap}. Time arrays have {cap} cells, so rows "
                f"from {cap} on in by_month are uncomputed zeros. To compute further, raise calc_end_max in the model."
            )
        emit("info", message, projection_months=horizon, calc_end_max=cap)
    if not closure.recorded:
        return

    attributes = closure.analyzer.attributes
    unknown = [name for name in closure.recorded if name not in attributes]
    not_time = [
        name
        for name in closure.recorded
        if name in attributes and attributes[name].kind is not DefinitionKind.TIME_METHOD
    ]
    groups: dict[str, list[str]] = {"exact": [], "dependent": [], "maybe": []}
    rules = _HorizonRules(closure)
    for name in closure.recorded:
        if name not in unknown and name not in not_time:
            groups[rules.dependence(name)].append(name)
    summary = (
        f"{len(closure.recorded)} recorded variables: {len(groups['exact'])} exact within the horizon (every time "
        f"they read is computed), {len(groups['dependent'])} horizon-dependent (read later times, as a backward "
        f"present value does, or read projection_months), {len(groups['maybe'])} possibly horizon-dependent (read a "
        "time that can lie past the horizon)"
    )
    cli_output.narrate(f"  {summary}")
    cli_output.record("info", summary, **groups)
    for title, group in (
        ("Horizon-dependent", "dependent"),
        ("Possibly horizon-dependent", "maybe"),
        ("Exact within the horizon", "exact"),
    ):
        if groups[group]:
            cli_output.narrate(f"    {title}: {listed(groups[group], limit=8)}")
    if unknown:
        emit("error", f"Recorded variables not in the model: {', '.join(unknown)}", variables=unknown)
    if not_time:
        kinds = ", ".join(f"{name}({attributes[name].kind.name})" for name in not_time)
        emit(
            "error",
            f"Recorded variables that are not time methods: {kinds}. Only time methods of the form "
            "`def X(self, t: int)` can be recorded, so the build of uju run stops. Remove them from [[run.vars]] or "
            "write time methods",
            variables=not_time,
        )


class _HorizonRules:
    """기록 변수의 값이 투영 지평선에 따라 달라지는지 정합니다.

    엔진은 층마다 루프를 지평선(평가 시점 + `projection_months`)에서 끝냅니다. 뒤의 층이 `t` 도 정수도 평가 시점도
    아닌 시점(`self.X(self.term_months)`)에서 읽는 층만 만기까지 계산합니다(`uju.compiler.schedule`). 그래서 계산하지
    않은 0 을 읽을 수 있는 읽기는 넷입니다. `self.projection_months` 를 읽는 정의는 지평선의 값을 바로 씁니다.

    - 거꾸로 계산하는 메서드는 지평선에서 시작합니다.
    - `self.X(t + 3)` 처럼 `t` 보다 뒤를 읽으면 지평선 앞의 몇 달이 지평선 뒤를 읽습니다.
    - 정수나 평가 시점으로 적은 시점이 지평선 뒤일 수 있습니다.
    - 만기까지 계산하는 층이 읽는 앞의 층은 지평선에서 끝납니다. 그 층의 지평선 뒤 값은 0 에서 계산한 값입니다.

    폐포는 다른 시점의 읽기와 프로퍼티가 시점을 정해 읽는 것까지 따라갑니다.
    """

    def __init__(self, closure: Closure) -> None:
        self._analyzer = closure.analyzer
        self._time_methods = {
            name: info for name, info in closure.analyzer.attributes.items() if info.kind is DefinitionKind.TIME_METHOD
        }
        self._origin = closure.spec.origin_point
        self._horizon = closure.inputs.job.get("projection_months")
        self._reads: dict[str, list[HorizonRead]] = {}
        self._cut: dict[str, bool] = {}

    def dependence(self, name: str) -> str:
        """값이 지평선에 따라 달라지면 `dependent`, 달라질 수 있으면 `maybe`, 아니면 `exact` 입니다."""
        upstream = self._analyzer.upstream(name, include_weak=True)
        reads = [read for dep in upstream for read in self._reads_of(dep)]
        backward = any(
            self._time_methods[dep].time_direction is Direction.BACKWARD
            for dep in upstream
            if dep in self._time_methods
        )
        reads_the_horizon = any(
            "projection_months" in self._analyzer.attributes[dep].uju_property_reads for dep in upstream
        )
        if backward or reads_the_horizon or any(0 < read.ahead < math.inf for read in reads):
            return "dependent"
        for read in reads:
            if read.form is TimeForm.BY_T:
                # `self.X(t + self.lag)` 처럼 `t` 보다 뒤인지 모르는 시점입니다.
                if read.ahead > 0:
                    return "maybe"
            elif read.form is TimeForm.FIXED:
                # 지평선은 평가 시점 + `projection_months` 이고 평가 시점은 0 이상입니다.
                if self._horizon and read.offset >= self._horizon:
                    return "maybe"
            elif read.form is TimeForm.FREE and self._reads_a_cut_layer(read.target):
                return "maybe"
        return "exact"

    def _reads_of(self, name: str) -> list[HorizonRead]:
        if name not in self._reads:
            info = self._analyzer.attributes[name]
            self._reads[name] = horizon_reads(info, self._time_methods, origin=self._origin)
        return self._reads[name]

    def _reads_a_cut_layer(self, target: str) -> bool:
        """만기까지 계산하는 `target` 의 폐포가, 지평선에서 끝나는 앞의 층을 읽을 수 있는지입니다.

        엔진은 `t` 보다 뒤일 수 있는 시점에서 읽히는 메서드와 프로퍼티가 시점을 정해 읽는 메서드를 앞의 층에 둡니다. 그
        읽기가 `FREE` 이면 앞의 층도 만기까지 계산하지만, 아니면 앞의 층은 지평선에서 끝납니다. 그런 읽기가 폐포에
        하나도 없으면 폐포의 층은 모두 만기까지 계산합니다.
        """
        if target not in self._cut:
            self._cut[target] = any(
                read.form is not TimeForm.FREE and (dep not in self._time_methods or read.can_be_ahead)
                for dep in self._analyzer.upstream(target, include_weak=True)
                for read in self._reads_of(dep)
            )
        return self._cut[target]


# =============================================================================
# 시간 배열을 넘는 첨자
# =============================================================================
def report_time_indices(closure: Closure) -> bool:
    """시간 메서드를 읽는 첨자가 시간 배열의 길이를 언제나 넘는지 봅니다.

    넘는 읽기를 만난 계약은 `IndexError` 로 실패합니다. 기록 변수가 있으면 그 폐포만, 없으면 모든 속성을 봅니다.
    """
    if not closure.views:
        return True
    if axis_length := closure.spec.calc_end_max:
        axis_label = f"uju_spec.calc_end_max = {axis_length}"
    elif axis_length := closure.inputs.job.get("projection_months"):
        axis_label = f"projection_months = {axis_length}"
    else:
        emit(
            "info",
            "The time array length is unknown: [run] projection_months is not set, so indices are not checked",
            tag=cli_output.SKIP,
        )
        return True
    passed = True
    for view in closure.views:
        product = None if view.product is None else str(view.product)
        label = f"{product}: " if product else ""
        names, where, scope = list(view.attributes), "all attributes", "all_attributes"
        if closure.recorded_in(view):
            names = view.upstream(closure.roots(view), include_weak=True)
            where, scope = "closure of recorded variables", "recorded_closure"
        fields = {"product": product, "scope": scope, "axis_length": axis_length}
        overflows = always_overflowing(view.attributes, names, axis_length)
        if not overflows:
            emit("ok", f"{label}no indexed read that surely exceeds the time array ({axis_label}) ({where})", **fields)
        for read in overflows:
            passed = False
            emit(
                "error",
                f"{label}{read.reader} reads {read.target}({read.index}), which surely exceeds the time array "
                f"({axis_label}): a policy that reaches this read fails with IndexError. Keep the index within the "
                "length",
                **fields,
                reader=read.reader,
                target=read.target,
                subscript=read.index,
            )
    return passed


# =============================================================================
# 같은 층을 읽는 첨자
# =============================================================================
def report_same_step_reads(analyzer: ModelAnalyzer, names: Iterable[str], label: str = "") -> bool:
    """시간 메서드가 같은 층의 시간 메서드를 t 와 같을 수 있는 첨자로 읽는지 봅니다.

    `X(1)` 이나 `X(int(self.lapse_month))` 는 t 가 그 값인 시점에서 같은 시점을 읽습니다. 앞 층은 이미 모든 시점을
    계산했지만 같은 층에서는 대상을 먼저 계산해야 맞습니다. 순서를 정할 수 없으면 `[error]` 이고, 순서는 정했지만 첨자가
    아직 계산하지 않은 시점일 수 있으면 `[warning]` 입니다. 뒤의 경우는 엔진이 실행할 때 다시
    검사합니다(`uju.compiler.plan.Plan.order_checks`).
    """
    known = [name for name in names if name in analyzer.attributes]
    if not known:
        return True
    try:
        conflicts = analyzer.same_step_conflicts(analyzer.upstream(known, include_weak=True))
    except ValueError as error:
        emit("warning", f"Could not judge the same-layer indexed reads: {error}")
        return True
    prefix = f"{label}: " if label else ""
    product = label or None
    if not conflicts:
        emit(
            "ok",
            f"{prefix}no call reads a time method of the same layer with an index that can equal t",
            product=product,
        )
        return True

    resolved = []
    unproven = []
    unresolved = []
    for read, layer in conflicts:
        if not read.ordered:
            unresolved.append((read, layer))
        elif _index_is_computed(analyzer, read):
            resolved.append((read, layer))
        else:
            unproven.append((read, layer))
    summary = (
        f"{prefix}{len(conflicts)} calls read a time method of the same layer with an index that can equal t: "
        f"{len(resolved)} resolved by order within the step, {len(unproven)} with unproven index direction, "
        f"{len(unresolved)} unresolvable"
    )
    cli_output.narrate(f"  {summary}")
    cli_output.record(
        "info",
        summary,
        product=product,
        resolved=len(resolved),
        unproven=len(unproven),
        unresolved=len(unresolved),
    )

    def fields(read: SameStepRead, layer: int) -> dict[str, object]:
        return {
            "product": product,
            "reader": read.reader,
            "target": read.target,
            "subscript": read.index,
            "stratum": layer,
        }

    for read, layer in unproven:
        if analyzer.attributes[read.reader].time_direction is Direction.BACKWARD:
            side, guard = "before", "an integer constant such as `if t <= 12:`"
        else:
            side, guard = "after", f"`if t >= {read.index}:`"
        emit(
            "warning",
            f"{read.reader} reads {read.target}({read.index}): layer {layer}; the target comes first within the step, "
            f"but the index can be {side} t, so it may read a cell the loop has not computed yet. In the same loop "
            f"the kernel checks this order at run time and leaves a policy that breaks it as [failed]. Putting the "
            f"read under a guard of {guard} proves it",
            prefix="    ",
            **fields(read, layer),
        )
    for position, (read, layer) in enumerate(resolved):
        message = f"{read.reader} reads {read.target}({read.index}): layer {layer}, the target comes first"
        if position < _RESOLVED_SHOWN:
            emit("ok", message, prefix="    ", **fields(read, layer))
        else:
            cli_output.record("ok", message, **fields(read, layer))
    if len(resolved) > _RESOLVED_SHOWN:
        cli_output.narrate(f"    … {len(resolved) - _RESOLVED_SHOWN} more reads resolved by order")
    for read, layer in unresolved:
        emit(
            "error",
            f"{read.reader} reads {read.target}({read.index}): layer {layer}; {read.target} waits for {read.reader} "
            "(at t), so no order can be chosen: the index reads a cell not yet written in the step equal to t",
            prefix="    ",
            **fields(read, layer),
        )
    return not unresolved


def _index_is_computed(analyzer: ModelAnalyzer, read: SameStepRead) -> bool:
    """첨자가 이미 계산한 시점임을 증명할 수 있는지 봅니다. 순방향은 `첨자 ≤ t`, 역방향은 `첨자 ≥ t` 입니다."""
    if analyzer.attributes[read.reader].time_direction is Direction.BACKWARD:
        return read.low >= 0
    return read.high <= 0
