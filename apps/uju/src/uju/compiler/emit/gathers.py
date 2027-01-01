"""`sum(… for i in range(…))` 처럼 범위를 돌며 값을 모으는 식을 옮깁니다."""

from __future__ import annotations

import contextlib
import dataclasses
from collections.abc import Iterator

from ...ir import nodes as ir
from ..failures import Failure
from .statements import Emitter
from .values import T, Val, select


class Gathers(Emitter):
    """범위를 돌며 모은 값입니다. `_gather_<함수>` 가 함수마다 모으는 방법을 옮깁니다."""

    def expr_gather(self, node: ir.Gather) -> Val:
        with self.discarded(), self.gathered(node) as value:
            t = self.gathered_type(node, value)
        if not t.scalar:
            raise self.fail(node, f"{node.function} gathers numbers, not values of kind {t.kind}")
        # 모으는 동안 활성 레인이 줄어들 수 있으면 레인마다 값이 다릅니다.
        t = dataclasses.replace(t, lane=t.lane or self.facts.any_lane((node.start, node.stop, node.step, node.test)))
        return getattr(self, f"_gather_{node.function.partition('.')[2]}")(node, t)

    def gathered_type(self, node: ir.Gather, value: Val) -> T:
        """모은 값의 타입입니다."""
        if not value.t.scalar:
            return value.t
        match node.function:
            case "builtins.any" | "builtins.all":
                return T("b", lane=value.t.lane)
            case "builtins.sum":
                zero_of_sum = self.constant(0)
                return self.common_type(zero_of_sum.t, self.binary("+", zero_of_sum, value, node).t, node)
        return value.t if node.default is None else self.common_type(value.t, self.expr(node.default).t, node)

    @contextlib.contextmanager
    def gathered(self, node: ir.Gather, finished: str = "") -> Iterator[Val]:
        """범위를 돌며, 조건에 맞는 값을 하나씩 계산합니다. `finished` 는 더 모으지 않는 레인의 마스크입니다."""
        with self.each(node), contextlib.ExitStack() as nested:
            if finished:
                nested.enter_context(self.only_lanes(f"~{finished}"))
            if node.test is not None:
                test = self.truth(self.expr(node.test))
                narrowed = self.only_lanes(test.code) if test.t.lane else self.block(f"if ({test.code})")
                nested.enter_context(narrowed)
            yield self.expr(node.value)

    def _gather_sum(self, node: ir.Gather, t: T) -> Val:
        total = Val(self.variable(t, "g"), t)
        with self.gathered(node) as value:
            self.assign(total.code, t, self.cast(self.binary("+", total, value, node), t).code)
        return total

    def _gather_min(self, node: ir.Gather, t: T) -> Val:
        return self._gather_extreme(node, t, "<")

    def _gather_max(self, node: ir.Gather, t: T) -> Val:
        return self._gather_extreme(node, t, ">")

    def _gather_extreme(self, node: ir.Gather, t: T, better: str) -> Val:
        """가장 작거나 큰 값입니다. 같으면 앞의 값입니다."""
        found = T("b", lane=t.lane)
        best, any_found = Val(self.variable(t, "g"), t), Val(self.variable(found, "g"), found)
        with self.gathered(node) as value:
            value = self.temp(self.cast(value, t))
            chosen = self.truth(self.compare(better, value, best, node))
            if t.lane:
                mask = f"(act & (~{any_found.code} | {self.lane_mask(chosen)}))"
                self.line(f"{best.code} = {select(t.kind, mask, value.code, best.code)};")
                self.line(f"{any_found.code} |= act;")
            else:
                self.line(f"if (!{any_found.code} || {chosen.code}) {best.code} = {value.code};")
                self.line(f"{any_found.code} = 1;")
        if node.default is not None:
            return self.chosen(any_found, best, self.expr(node.default), node)
        detail = f"{node.function.partition('.')[2]}() iterable argument is empty"
        if t.lane:
            with self.only_lanes(f"~{any_found.code}"):
                self.raise_if("1", node, Failure.VALUE, detail)
        else:
            self.raise_if(f"!{any_found.code}", node, Failure.VALUE, detail)
        return best

    def _gather_any(self, node: ir.Gather, t: T) -> Val:
        return self._gather_until(node, t, stop=True)

    def _gather_all(self, node: ir.Gather, t: T) -> Val:
        return self._gather_until(node, t, stop=False)

    def _gather_until(self, node: ir.Gather, t: T, *, stop: bool) -> Val:
        """참거짓이 `stop` 인 값이 하나라도 있으면 `stop` 입니다. 그런 값을 찾으면 뒤의 값은 계산하지 않습니다."""
        found = self.variable(t, "g")
        with self.gathered(node, finished=found if t.lane else "") as value:
            test = self.truth(value)
            hit = test.code if stop else f"~{test.code}" if test.t.lane else f"!({test.code})"
            if t.lane:
                mask = hit if test.t.lane else f"uju_splat_i(-({hit}))"
                self.line(f"{found} |= act & {mask};")
            else:
                self.line(f"if ({hit}) {{ {found} = 1; break; }}")
        if stop:
            return Val(found, t)
        return Val(f"(~{found})" if t.lane else f"(!{found})", t)
