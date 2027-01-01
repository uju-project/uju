"""스칼라 값을 바꾸고 검사하고 쓰는 C 코드입니다."""

from __future__ import annotations

import enum
import math
from typing import Any, Protocol

import numpy as np

from ...ir import nodes as ir
from ...ir.infer import TypeInference
from ...ir.valuetypes import INT, ValueType
from ...schema import Record
from ..failures import CompileError, Failure
from ..layout import ValueShape
from .values import T, Val, c_float, c_int, c_type, constant_kind, declare, letter, select, splat, wider_kind, zero
from .writer import Writer


class Unit(Protocol):
    """정의를 담는 C 소스 하나입니다. 커널 프로그램이거나 준비 프로그램입니다."""

    #: 벡터 하나로 묶는 시나리오 수입니다.
    lanes: int

    def shape_of(self, name: str) -> ValueShape:
        """정의가 돌려주는 값의 모양입니다."""

    def is_time_method(self, name: str) -> bool: ...

    def string_code(self, text: str) -> int:
        """문자 상수의 코드입니다."""

    def site(self, definition: str, line: int, detail: str) -> int:
        """실패할 수 있는 곳의 번호입니다. 실패 기록에 이 번호가 남습니다. `detail` 은 실패한 이유입니다."""


class Scalars(Writer):
    """정의 하나를 옮기는 상태와 스칼라 연산입니다."""

    def __init__(self, unit: Unit, definition: ir.Code, inference: TypeInference, *, lane: bool) -> None:
        super().__init__()
        self.unit = unit
        self.definition = definition
        self.name = definition.name
        self.inference = inference
        #: 레인 정의인지입니다. 레인 정의의 C 함수에는 활성 레인의 마스크 `act` 가 있습니다.
        self.lane_def = lane
        #: 지금 쓰는 문장의 실행 여부가 레인마다 다를 수 있는지입니다. 그러면 활성 레인의 값만 바꿉니다.
        self.divergent = False

    @property
    def mask(self) -> str:
        """활성 레인의 마스크입니다."""
        return "act" if self.lane_def else "uju_splat_i(-1)"

    # ---- 실패 ------------------------------------------------------------------------------------

    def fail(self, node: ir.Node | None, message: str) -> CompileError:
        """옮길 수 없는 코드의 위치와 이유를 담은 예외입니다."""
        line = self.definition.start_line if node is None else node.line
        return CompileError(f"{self.name}({self.definition.path}:{line}): {message}")

    def site(self, node: ir.Node, detail: str) -> int:
        return self.unit.site(self.name, node.line, detail)

    def raise_if(self, condition: str, node: ir.Node, code: Failure, detail: str) -> None:
        """조건이 참이면 실패합니다."""
        self.raise_at(condition, code, self.site(node, detail))

    def raise_at(self, condition: str, code: Failure, site: int, *, first: str = "0", second: str = "0") -> None:
        """조건이 참이면 `site` 번의 곳에서 실패합니다. 레인 정의에서는 활성 레인이 있을 때만 실패합니다.

        `first` 와 `second` 는 실패 기록에 남길 정수의 C 식입니다.
        """
        lane = "-1"
        if self.lane_def:
            condition, lane = f"({condition}) && uju_any(act)", "uju_first(act)"
        self.line(f"if ({condition}) uju_raise(ctx, {code}, {site}, {lane}, {first}, {second});")

    def checked(self, function: str, arguments: str, node: ir.Node, detail: str, *, lane: bool) -> str:
        """실패할 수 있는 런타임 함수의 호출식입니다.

        함수마다 세 가지가 있습니다. `uju_v<이름>` 은 레인마다 계산하고, `uju_<이름>_m` 은 레인 정의 안에서 스칼라
        하나를 계산하고, `uju_<이름>` 은 레인이 없는 정의에서 계산합니다. 앞의 둘은 활성 레인이 없으면 실패하지
        않습니다.
        """
        site = self.site(node, detail)
        if lane:
            return f"uju_v{function}(ctx, {arguments}, {self.mask}, {site})"
        if self.lane_def:
            return f"uju_{function}_m(ctx, {arguments}, act, {site})"
        return f"uju_{function}(ctx, {arguments}, {site}, -1)"

    # ---- 상수 ------------------------------------------------------------------------------------

    def constant(self, value: Any) -> Val:
        """파이썬 상수입니다. 열거형은 그 값이고 numpy 스칼라는 파이썬 수입니다."""
        if isinstance(value, enum.Enum):
            return self.constant(value.value)
        if isinstance(value, np.generic):
            return self.constant(value.item())
        if value is None:
            return Val("0", T("none"), None)
        if isinstance(value, tuple):
            return Val("0", T("tuple"), value)
        if isinstance(value, type) and issubclass(value, Record):
            return Val("0", T("class"), value)
        kind = constant_kind(value)
        if kind == "b":
            return Val(str(int(value)), T("b"), value)
        if kind == "i":
            return Val(c_int(value), T("i"), int(value))
        if kind == "f":
            return Val(c_float(value), T("f"), value)
        return Val(c_int(self.unit.string_code(value)), T("s"), value)

    # ---- 바꾸기 ----------------------------------------------------------------------------------

    def common_type(self, left: T, right: T, node: ir.Node) -> T:
        """두 스칼라 가운데 어느 것이든 담는 타입입니다."""
        kind = wider_kind(left.kind, right.kind) if left.scalar and right.scalar else None
        if kind is None:
            raise self.fail(node, f"mixes values of different kinds ({left.kind}, {right.kind})")
        return T(kind, lane=left.lane or right.lane)

    def to_lane(self, value: Val) -> Val:
        """레인 값으로 바꿉니다. 스칼라 하나이면 모든 레인에 넣습니다."""
        if value.t.lane:
            return value
        if not value.t.scalar:
            raise CompileError(f"This value cannot be spread over lanes: {value.t}")
        code = f"-({value.code})" if value.t.kind == "b" else value.code
        return Val(splat(value.t.kind, code), T(value.t.kind, lane=True), value.const)

    def to_kind(self, value: Val, kind: str) -> Val:
        """수의 종류를 바꿉니다. bool 과 정수를 실수로, bool 을 정수로 바꿉니다."""
        have, lane = value.t.kind, value.t.lane
        if have == kind:
            return value
        if kind == "b":
            return self.truth(value)
        if value.known and not lane and value.t.number:
            return self.constant(float(value.const) if kind == "f" else int(value.const))
        t = T(kind, lane=lane)
        match have, kind:
            case "b", "i":
                return Val(f"uju_mask_to_int({value.code})" if lane else value.code, t)
            case "b", "f":
                return Val(f"uju_mask_to_f({value.code})" if lane else f"((double)({value.code}))", t)
            case "i", "f":
                return Val(f"uju_i_to_f({value.code})" if lane else f"((double)({value.code}))", t)
        raise CompileError(f"{self.name}: cannot convert {have} to {kind}")

    def truth(self, value: Val) -> Val:
        """참인지입니다. 스칼라는 0 이나 1 이고 레인 값은 마스크입니다."""
        kind = value.t.kind
        if value.known:
            return self.constant(bool(value.const))
        if kind == "b":
            return value
        if not value.t.scalar:
            raise CompileError(f"{self.name}: this value has no truth value ({kind})")
        if value.t.lane:
            return Val(f"uju_truth_{letter(kind)}({value.code})", T("b", lane=True))
        return Val(f"(({value.code}) != {zero(kind)})", T("b"))

    def lane_mask(self, value: Val) -> str:
        """조건이 참인 레인의 마스크입니다."""
        return self.to_lane(self.truth(value)).code

    def int_of(self, value: Val, node: ir.Node) -> Val:
        """실수에 `int()` 를 적용한 값입니다. 0 쪽으로 자릅니다."""
        if value.known and math.isfinite(value.const):
            return self.constant(int(value.const))
        detail = "cannot convert float NaN or infinity to integer"
        lane = value.t.lane
        return Val(self.checked("int_f", value.code, node, detail, lane=lane), T("i", lane=lane))

    def cast_int(self, value: Val, node: ir.Node) -> Val:
        """실수를 정수로 저장할 때의 값입니다."""
        return self.int_of(value, node)

    # ---- 저장과 임시 이름 ------------------------------------------------------------------------

    def to_leaf(self, value: Val, kind: str, *, lane: bool = False) -> Val:
        """메모리에 저장할 값입니다. bool 은 레인 값이어도 0 과 1 로 저장합니다."""
        if kind == "b":
            value = self.truth(value)
        elif kind == "f":
            value = self.to_kind(value, "f")
        elif value.t.kind == "f":
            raise CompileError(f"{self.name}: a float is put in an integer cell")
        if lane:
            value = self.to_lane(value)
        return self.to_kind(value, "i") if value.t.lane and value.t.kind == "b" else value

    def from_leaf(self, code: str, kind: str, *, lane: bool = False) -> Val:
        """메모리에서 읽은 값입니다. 레인 bool 은 마스크로 바꿉니다."""
        return Val(f"(-({code}))" if kind == "b" and lane else code, T(kind, lane=lane))

    def assign(self, place: str, t: T, code: str, *, guard: str = "") -> None:
        """C 이름이나 메모리의 한 곳에 스칼라를 씁니다. `guard` 는 앞에 붙일 `if (…)` 입니다."""
        if t.lane and self.divergent:
            code = select(t.kind, "act", code, place)
        self.line(f"{guard}{place} = {code};")

    def as_inferred(self, value: Val, inferred: ValueType | None) -> Val:
        """타입 추론이 정수로 정한 자리의 bool 을 정수로 둡니다.

        컴파일할 때 정해지는 조건은 고른 쪽만 옮기므로, 값의 종류가 고르지 않은 쪽을 모릅니다. 조건을 실행할 때 정하는 식과
        종류가 같도록, 두 쪽을 모두 본 타입 추론을 따릅니다. Python 경로도 타입 추론을 따릅니다.
        """
        if inferred == INT and value.t.kind == "b":
            return self.to_kind(value, "i")
        return value

    def cast(self, value: Val, t: T) -> Val:
        """종류와 레인을 `t` 에 맞춥니다."""
        value = self.to_kind(value, t.kind)
        return self.to_lane(value) if t.lane else value

    def temp(self, value: Val, prefix: str = "v") -> Val:
        """식을 C 이름에 담습니다. 두 번 이상 쓰는 식에 씁니다."""
        if value.known or not value.t.scalar:
            return value
        name = self.fresh(prefix)
        self.line(f"{declare(value.t, name)} = {value.code};")
        return Val(name, value.t)

    def in_order(self, value: Val) -> Val:
        """다음에 쓸 식보다 먼저 계산해야 하는 값입니다.

        C 는 한 식 안의 호출을 어느 순서로 할지 정하지 않습니다. 커널은 실패의 순서를 맞추지 않으므로 식을 그대로
        둡니다. 준비 프로그램은 실패할 수 있는 식을 C 이름에 담습니다.
        """
        return value

    def variable(self, t: T, prefix: str) -> str:
        """0 으로 시작하는 스칼라 C 이름을 선언합니다."""
        name = self.fresh(prefix)
        self.line(f"{c_type(t)} {name} = {zero(t.kind, t.lane)};")
        return name
