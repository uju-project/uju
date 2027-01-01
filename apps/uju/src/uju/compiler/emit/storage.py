"""배열의 원소와 Record 의 필드를 읽고 쓰는 C 코드입니다."""

from __future__ import annotations

import math
from collections.abc import Sequence

from ...ir import nodes as ir
from ..failures import Failure
from ..layout import Field
from .scalars import Scalars
from .values import T, Val, c_type, leaf_type, splat, zero


class Storage(Scalars):
    """메모리에 있는 값을 다루는 연산입니다."""

    def width(self, lane: bool) -> int:
        """스칼라 하나가 메모리에서 쓰는 워드 수입니다."""
        return self.unit.lanes if lane else 1

    def read_place(self, place: str, t: T) -> Val:
        """다른 정의의 값을 읽습니다.

        `place` 는 그 값이 있는 곳을 가리키는 C 식입니다. 배열과 Record 는 그곳을 가리킵니다.
        """
        if t.scalar:
            leaf = self.from_leaf(f"(*(const {leaf_type(t.kind, t.lane)} *)({place}))", t.kind, lane=t.lane)
            return Val(leaf.code, t)
        return Val(f"(({c_type(t)})({place}))", t, borrowed=True)

    def require_writable(self, value: Val, node: ir.Node) -> None:
        """배열이나 Record 에 써도 되는지 확인합니다."""
        if value.t.host:
            raise self.fail(node, "writes to a host Record")
        if value.borrowed:
            raise self.fail(node, "writes to the value of another definition")

    # ---- 인덱스 ----------------------------------------------------------------------------------

    def element_index(self, shape: tuple[int, ...], indices: list[Val], node: ir.Node) -> Val:
        """원소가 배열의 몇 번째인지입니다. 범위 밖의 인덱스는 실패합니다."""
        lane = any(index.t.lane for index in indices)
        parts: list[str] = []
        for axis, (index, n) in enumerate(zip(indices, shape, strict=True)):
            index = self.integer_index(index, node)
            if not index.known:
                index = self.temp(self.to_lane(index) if lane else index, "i")
                detail = f"index out of bounds for axis {axis} with size {n}"
                parts.append(self.checked("wrap", f"{index.code}, {n}", node, detail, lane=lane))
            elif -n <= index.const < n:
                parts.append(str(index.const % n))
            else:
                detail = f"index {index.const} is out of bounds for axis {axis} with size {n}"
                self.raise_if("1", node, Failure.INDEX, detail)
                parts.append("0")
        return flatten(parts, shape, lane)

    def guarded_index(self, shape: tuple[int, ...], indices: list[Val], node: ir.Node) -> tuple[Val, str | None]:
        """원소가 배열의 몇 번째인지와, 인덱스가 모두 범위 안인지 확인하는 C 식입니다.

        확인할 것이 없으면 `None` 입니다.
        """
        lane = any(index.t.lane for index in indices)
        parts: list[str] = []
        conditions: list[str] = []
        for index, n in zip(indices, shape, strict=True):
            index = self.integer_index(index, node)
            if index.known:
                inside = -n <= index.const < n
                parts.append(str(index.const % n if inside else 0))
                if not inside:
                    conditions.append("0")
            elif lane:
                i = self.temp(self.to_lane(index), "i").code
                parts.append(f"uju_vwrap_soft({i}, {n})")
                conditions.append(f"uju_vin({i}, {n})")
            else:
                i = self.temp(index, "i").code
                parts.append(f"({i} < 0 ? {i} + {n} : {i})")
                conditions.append(f"({i} >= -{n} && {i} < {n})")
        return flatten(parts, shape, lane), (" & " if lane else " && ").join(conditions) or None

    def integer_index(self, index: Val, node: ir.Node) -> Val:
        """인덱스나 시점으로 쓸 정수입니다."""
        if index.t.kind not in ("i", "b"):
            raise self.fail(node, f"an index is not an integer ({index.t.kind})")
        return self.to_kind(index, "i")

    # ---- 배열의 원소 -----------------------------------------------------------------------------

    def load(self, array: Val, index: Val, *, inside: str | None = None, uniform: bool = False) -> Val:
        """배열의 원소 하나입니다.

        `inside` 가 거짓이면 0 입니다. `uniform` 이면 모든 레인이 같으므로 레인 0 을 읽습니다.
        """
        if index.t.lane:
            return self._gather(array, index, inside)
        item, lane = array.t.item, array.t.lane
        place = f"{array.code}[{index.code}]"
        if uniform and lane:
            place, lane = f"(*(const {leaf_type(item)} *)&{place})", False
        if inside:
            place = f"(({inside}) ? {place} : {zero(item, lane)})"
        return self.from_leaf(place, item, lane=lane)

    def _gather(self, array: Val, index: Val, inside: str | None) -> Val:
        """레인마다 다른 원소를 모은 레인 값입니다. 활성이 아닌 레인은 0 입니다."""
        item = array.t.item
        index = self.temp(index, "f")
        out = self.variable(T(item, lane=True), "g")
        element = _lane_element(array, index) if array.t.lane else f"{array.code}[{index.code}[l]]"
        self.line(f"UJU_LANES(l) if (({self._inside_mask(inside)})[l]) {out}[l] = {element};")
        return self.from_leaf(out, item, lane=True)

    def store(self, array: Val, index: Val, value: Val, node: ir.Node, *, inside: str | None = None) -> None:
        """배열의 원소 하나에 씁니다. `inside` 가 거짓이면 쓰지 않습니다."""
        item, lane = array.t.item, array.t.lane
        if (item == "s") != (value.t.kind == "s"):
            raise self.fail(node, "mixes a string array and a numeric array")
        if not lane and (value.t.lane or index.t.lane):
            raise self.fail(node, "writes a lane value to a non-lane array")
        leaf = self.to_leaf(value, item, lane=lane)
        if not index.t.lane:
            guard = f"if ({inside}) " if inside else ""
            self.assign(f"{array.code}[{index.code}]", T(item, lane=lane), leaf.code, guard=guard)
            return
        leaf, index = self.temp(leaf, "w"), self.temp(index, "f")
        place = _lane_element(array, index)
        self.line(f"UJU_LANES(l) if (({self._inside_mask(inside)})[l]) {place} = {leaf.code}[l];")

    def _inside_mask(self, inside: str | None) -> str:
        return f"({self.mask}) & ({inside})" if inside else self.mask

    # ---- Record 의 필드 --------------------------------------------------------------------------

    def field_of(self, record: Val, name: str, node: ir.Node) -> Field:
        if record.t.record is None:
            raise self.fail(node, f"a field of a value that is not a Record ({record.t.kind})")
        try:
            return record.t.record.field(name)
        except KeyError:
            raise self.fail(node, f"{record.t.record.name} has no field {name}") from None

    def field_pointer(self, record: Val, field: Field) -> str:
        """필드의 첫 값을 가리키는 포인터입니다."""
        lane = record.t.lane
        return f"(({leaf_type(field.kind, lane)} *)({record.code} + {field.leaf * 8 * self.width(lane)}))"

    def field_value(self, record: Val, field: Field, node: ir.Node, *, uniform: bool = False) -> Val:
        """필드의 값입니다. 배열 필드는 그 배열을 가리킵니다. `uniform` 이면 모든 레인이 같으므로 레인 0 을 읽습니다."""
        pointer, lane = self.field_pointer(record, field), record.t.lane
        if field.shape:
            t = T("array", lane=lane, item=field.kind, shape=field.shape)
            return Val(pointer, t, borrowed=record.borrowed)
        if uniform:
            return self.from_leaf(f"(*(const {leaf_type(field.kind)} *){pointer})", field.kind)
        return self.from_leaf(f"{pointer}[0]", field.kind, lane=lane)

    def store_field(self, record: Val, field: Field, value: Val, node: ir.Node) -> None:
        """배열이 아닌 필드에 씁니다."""
        lane = record.t.lane
        if (field.kind == "s") != (value.t.kind == "s"):
            raise self.fail(
                node, f"field {field.name} and the value written to it are not both strings or both numbers"
            )
        if value.t.lane and not lane:
            raise self.fail(node, "writes a lane value to a non-lane Record")
        if field.kind == "i" and value.t.kind == "f":
            value = self.cast_int(value, node)
        leaf = self.to_leaf(value, field.kind, lane=lane)
        self.assign(f"{self.field_pointer(record, field)}[0]", T(field.kind, lane=lane), leaf.code)

    # ---- 전체 복사 -------------------------------------------------------------------------------

    def copy(self, target: Val, source: Val, node: ir.Node) -> None:
        """배열이나 Record 전체를 복사합니다. 배열에 스칼라를 복사하면 모든 원소에 씁니다."""
        if target.t.kind == "record":
            self._copy_record(target, source, node)
            return
        count = math.prod(target.t.shape)
        if not source.t.scalar and (
            source.t.kind != "array" or source.t.item != target.t.item or math.prod(source.t.shape) != count
        ):
            raise self.fail(node, "copies a value of a different shape or type into an array")
        with self.counted(count) as k:
            index = Val(k, T("i"))
            element = source if source.t.scalar else self.load(source, index)
            self.store(target, index, element, node)

    def _copy_record(self, target: Val, source: Val, node: ir.Node) -> None:
        layout = target.t.record
        assert layout is not None
        if source.t.record is None or source.t.record.cls is not layout.cls:
            raise self.fail(node, f"copies a value that is not a {layout.name} into a {layout.name}")
        if not source.t.host and source.t.lane == target.t.lane and not self.divergent:
            self.line(f"uju_copy({target.code}, {source.code}, {layout.leaves * self.width(target.t.lane)});")
            return
        for field in layout.fields:
            value = self.field_value(source, field, node)
            if field.shape:
                self.copy(self.field_value(target, field, node), value, node)
            else:
                self.store_field(target, field, value, node)


def flatten(parts: Sequence[str], shape: Sequence[int | str], lane: bool = False) -> Val:
    """축마다의 인덱스를 C 순서의 위치 하나로 합칩니다."""
    flat = parts[0] if parts else "0"
    for part, n in zip(parts[1:], shape[1:], strict=True):
        flat = f"({flat}) * {splat('i', str(n)) if lane else n} + {part}"
    if lane and all(part.isdigit() for part in parts):
        flat = splat("i", flat)
    return Val(flat, T("i", lane=lane))


def _lane_element(array: Val, index: Val) -> str:
    """레인 `l` 이 고른 원소의 레인 `l` 값입니다."""
    return f"(({leaf_type(array.t.item)} *)({array.code} + {index.code}[l]))[l]"
