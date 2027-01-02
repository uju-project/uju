"""입력 읽기를 옮깁니다.

표는 C 가 표 풀(:class:`uju.tables.flat.FlatTables`)에서 직접 읽습니다. 계약과 전역 표의 필드, 실행 인자(`run_param`)는
호스트가 읽어 넘깁니다. 호스트는 C 가 그 값을 처음 쓸 때 읽습니다. 실행 인자 `run_id` 등(`RunScalar`)은 계약을 시작할 때
넘깁니다.
"""

from __future__ import annotations

import dataclasses

from ...ir import nodes as ir
from ...ir.valuetypes import FLOAT, UNKNOWN, ValueType
from ...lanes import current_lanes
from ...tables.codes import GRID_REF_WIDTH
from ..emit.values import T, Val, c_float, leaf_type
from ..failures import Failure
from ..hostforms import constant_arguments, named_arguments
from ..layout import INFERRED_KINDS
from .layout import RUN_SCALARS, InputSite
from .vectors import Vectors


class Inputs(Vectors):
    """입력 읽기를 옮기는 메서드입니다. `input_<메서드>` 가 표를 읽는 메서드 하나를 옮깁니다."""

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        #: 호스트가 읽는 입력입니다. 키는 본문에서 몇 번째 입력 읽기인지입니다.
        self.inputs: dict[int, InputSite] = {}
        #: 표를 읽는지입니다.
        self.uses_tables = False

    def expr_input_read(self, node: ir.InputRead) -> Val:
        method = getattr(self, f"input_{node.method}", None)
        if method is not None:
            self.uses_tables = True
            return method(node)
        if constant_arguments(node):
            return self._host_input(node)
        if named_arguments(node):
            return self._host_input(node, self._text(self.expr(node.args[0]), node))
        raise self.fail(node, f"the input read {node.method} has an argument that is not a constant")

    def expr_run_scalar(self, node: ir.RunScalar) -> Val:
        if node.name not in RUN_SCALARS:
            raise self.fail(node, f"Run scalar {node.name} cannot be compiled")
        number = RUN_SCALARS.index(node.name)
        return Val(f"uju_run_scalar(ctx, st, {number})", T("s" if node.name == "policy_file_stem" else "i"))

    # ---- 호스트가 읽는 입력 ----------------------------------------------------------------------

    def _host_input(self, node: ir.InputRead, name: str | None = None) -> Val:
        """호스트가 읽는 값입니다. 필드의 이름을 C 가 만들면 `name` 이 그 코드입니다."""
        found = self._input_type(node).kind
        kind = INFERRED_KINDS.get(found)
        if kind is None:
            raise self.fail(node, f"the value of the input read {node.method} is not a scalar ({found})")
        position = next(k for k, read in enumerate(self.definition.input_reads()) if read is node)
        self.inputs[position] = InputSite(self.name, position, kind, named=name is not None)
        # 실수 필드의 값도 파이썬에서는 정수일 수 있습니다. `default=0` 으로 읽은 값이 그렇습니다.
        t = T(kind, maybe_int=kind == "f")
        if name is None:
            return self.read_place(f"uju_input(ctx, st, IN_{self.name}_{position})", t)
        return self.read_place(f"uju_named_input(ctx, st, IN_{self.name}_{position}, {name})", t)

    def _input_type(self, node: ir.InputRead) -> ValueType:
        """호스트가 읽는 값의 타입입니다. 기본값이 없어 타입을 모르면, 그 값을 그대로 반환하는 정의의 주석을 따릅니다.

        파일의 값이 주석과 다른 종류이면 :func:`write_scalar` 가 쓰지 않고 그 정의를 해석기가 계산합니다. 커널의
        호스트는 그렇게 되돌리지 못하고 값을 바꾸므로, 커널로 옮기는 정의는 주석을 따르지 않습니다.
        """
        found = self.inference.type_of(node)
        if found != UNKNOWN:
            return found
        if not any(isinstance(part, ir.Return) and part.value is node for part in ir.walk(self.definition.body)):
            return UNKNOWN
        declared = self.inference.returns
        # 계약 필드와 전역 값의 수는 실수로 읽습니다(`Uju.policy_field`).
        return FLOAT if declared.is_number else declared

    # ---- 표의 원소 -------------------------------------------------------------------------------

    def input_table_lookup(self, node: ir.InputRead) -> Val:
        return self._lookup(node, "uju_t_lookup", "f")

    def input_table_lookup_text(self, node: ir.InputRead) -> Val:
        return self._lookup(node, "uju_t_lookup_text", "s")

    def input_table_cell(self, node: ir.InputRead) -> Val:
        return self._cell(node, "uju_t_cell", "f")

    def input_table_cell_text(self, node: ir.InputRead) -> Val:
        return self._cell(node, "uju_t_cell_text", "s")

    def _lookup(self, node: ir.InputRead, function: str, kind: str) -> Val:
        table, *keys = self._table_arguments(node, 2)
        default = self._default(node)
        return self._found(function, f"{table.code}, {self._keys(keys, node)}, {len(keys)}", kind, default, node)

    def _cell(self, node: ir.InputRead, function: str, kind: str) -> Val:
        table, row, column = self._table_arguments(node, 3, 3)
        if row.t.kind == "s":
            raise self.fail(node, f"the row number of {node.method} is a string")
        default = self._default(node)
        return self._found(function, f"{table.code}, {self._keys([row, column], node)}", kind, default, node)

    def _found(self, function: str, arguments: str, kind: str, default: Val | None, node: ir.InputRead) -> Val:
        """표에서 찾은 값입니다. 찾지 못하면 기본값이고, 기본값이 없으면 실패합니다."""
        t = T(kind) if default is None else self.common_type(T(kind), default.t, node)
        out = self.fresh("tv")
        self.line(f"{leaf_type(kind)} {out};")
        with self.block(f"if (!{function}(ctx, {arguments}, &{out}))"):
            if default is None:
                self.raise_if("1", node, Failure.KEY, f"{node.method} found nothing")
            else:
                self.line(f"{out} = {self.to_kind(default, kind).code};")
        return Val(out, t)

    def input_table_row_count(self, node: ir.InputRead) -> Val:
        (table,) = self._table_arguments(node, 1, 1)
        return Val(f"uju_t_row_count(ctx, {table.code})", T("i"))

    def input_table_column_count(self, node: ir.InputRead) -> Val:
        (table,) = self._table_arguments(node, 1, 1)
        return Val(f"uju_t_column_count(ctx, {table.code})", T("i"))

    # ---- 월 격자 ---------------------------------------------------------------------------------

    def input_scenario_column(self, node: ir.InputRead) -> Val:
        table, *keys, year, month = self._table_arguments(node, 3)
        return self._month_column(table, keys, self.whole(year, node), self.whole(month, node), node)

    def input_scenario_column_date(self, node: ir.InputRead) -> Val:
        table, *keys, date = self._table_arguments(node, 2)
        date, hundred = self.in_order(self.whole(date, node)), self.constant(100)
        year, month = (self.binary(op, date, hundred, node) for op in ("//", "%"))
        return self._month_column(table, keys, year, month, node)

    def _month_column(self, table: Val, keys: list[Val], year: Val, month: Val, node: ir.InputRead) -> Val:
        """월 격자에서 한 달의 값을 시나리오마다 읽은 벡터입니다."""
        months = self.binary("+", self.binary("*", year, self.constant(12), node), month, node)
        out = self._new_vector("f", current_lanes())
        arguments = f"{table.code}, {self._keys(keys, node)}, {len(keys)}, {months.code}, {out.t.shape[0]}"
        self.line(f"uju_t_month_column(ctx, {arguments}, {out.code});")
        # 해석기에서는 표의 한 부분을 가리키는 배열입니다.
        return dataclasses.replace(out, t=dataclasses.replace(out.t, computed=False))

    def input_grid_cell(self, node: ir.InputRead) -> Val:
        """`grid_cell(참조, 시나리오, 달, default=…)` 입니다."""
        if len(node.args) != 3:
            raise self.fail(node, "grid_cell takes a reference, a scenario and a month")
        reference, scenario, month = (self.expr(arg) for arg in node.args)
        self._require_reference(reference, node)
        if not scenario.t.kind == month.t.kind == "i":
            raise self.fail(node, "the scenario and the month of grid_cell must be integers")
        default = self._default(node)
        if default is not None and not (default.known and default.t.kind in ("f", "i")):
            raise self.fail(node, "the default of grid_cell must be a numeric constant")
        fallback = "0, 0.0" if default is None else f"1, {c_float(float(default.const))}"
        cell = f"{reference.code}, {scenario.code}, {month.code}"
        return Val(f"uju_t_grid_cell(ctx, {cell}, {fallback})", T("f"))

    def stmt_effect(self, node: ir.Effect) -> None:
        match node.call:
            case ir.InputRead(method="grid_ref") as call:
                self._grid_ref(call)
            case _:
                super().stmt_effect(node)

    def _grid_ref(self, call: ir.InputRead) -> None:
        """`self.grid_ref(참조, 표, *키)` 입니다. 참조에 정수 다섯을 씁니다."""
        self.uses_tables = True
        if call.keywords or len(call.args) < 2:
            raise self.fail(call, "grid_ref takes a reference, a table name and keys")
        reference, table, *keys = (self.expr(arg) for arg in call.args)
        self._require_reference(reference, call)
        self.require_writable(reference, call)
        arguments = f"{self._text(table, call)}, {self._keys(keys, call)}, {len(keys)}"
        self.line(f"uju_t_grid_ref(ctx, {arguments}, {reference.code});")

    def _require_reference(self, value: Val, node: ir.InputRead) -> None:
        if (value.t.kind, value.t.item, value.t.shape) != ("array", "i", (GRID_REF_WIDTH,)):
            raise self.fail(node, f"the reference of {node.method} must be an array of {GRID_REF_WIDTH} integers")

    # ---- 인자 ------------------------------------------------------------------------------------

    def _table_arguments(self, node: ir.InputRead, least: int, most: int | None = None) -> list[Val]:
        """표의 이름과 나머지 위치 인자입니다. 이름까지 세어 `least` 개부터 `most` 개까지여야 합니다."""
        if len(node.args) < least or (most is not None and len(node.args) > most):
            raise self.fail(node, f"{node.method} got {len(node.args)} arguments")
        values = [self.expr(arg) for arg in node.args]
        self._text(values[0], node)
        return values

    def _default(self, node: ir.InputRead) -> Val | None:
        """`default=` 의 값입니다. 파이썬처럼 표를 읽기 전에 계산합니다."""
        value = None
        for name, given in node.keywords:
            if name != "default":
                raise self.fail(node, f"{node.method} does not accept the keyword {name}")
            value = self.expr(given)
        return value

    def _keys(self, keys: list[Val], node: ir.InputRead) -> str:
        """키 배열을 가리키는 C 이름입니다. 문자는 코드이고 수는 실수입니다."""
        if not keys:
            return "NULL"
        codes = []
        for key in keys:
            if key.t.kind not in ("s", "f", "i"):
                raise self.fail(node, f"a table key is not a string or a number ({key.t.kind})")
            if key.t.kind == "s":
                codes.append(f"uju_text_key({key.code})")
            else:
                codes.append(f"uju_number_key({self.to_kind(key, 'f').code})")
        name = self.fresh("k")
        self.line(f"const uju_key {name}[{len(codes)}] = {{{', '.join(codes)}}};")
        return name
