"""준비 프로그램 하나의 C 소스를 만듭니다.

소스는 다음 순서입니다.

- **문자 상수.** 목록에서의 위치가 코드입니다. 앞부분은 커널의 문자 상수와 같은
  코드입니다(:mod:`uju.compiler.prep.literals`).
- **정의의 목록(`uju_defs`).** `K_<이름>` 이 정의의 번호입니다. 프로퍼티가 앞에 있고 시간 메서드가 뒤에 있습니다.
  호스트가 읽는 입력의 번호는 `IN_<정의>_<위치>` 입니다.
- **함수.** 정의가 부르는 함수입니다(:mod:`uju.compiler.prep.functions`).
- **정의.** 정의마다 `q_<이름>` 함수 하나입니다(:mod:`uju.compiler.prep.emitter`).

값을 읽을 때 계산하는 일과 호스트가 부르는 함수는 런타임(`runtime/uju_prep_defs.h`)에 있습니다.
"""

from __future__ import annotations

import dataclasses
import functools
from collections.abc import Iterable
from typing import NamedTuple

from ...graphs import dependencies_first
from ...ir import nodes as ir
from ...ir.infer import TypeInference
from ..emit.functions import CompiledFunctions, in_order
from ..emit.values import T
from ..layout import ValueShape, value_shape
from ..plan import Plan
from .emitter import PrepEmitter
from .functions import PrepFunction
from .layout import RUN_SCALARS, PrepEntry, PrepLayout
from .literals import caseless_table, literal_table


def prep_closure(plan: Plan, extra: Iterable[str] = ()) -> list[str]:
    """준비 프로그램에 넣을 정의입니다. 읽히는 정의가 앞에 옵니다.

    커널이 읽는 호스트 정의와 `extra`, 그리고 그것들이 읽는 계약 상수입니다. `extra` 는 해석기가 따로 읽는 정의입니다.
    호스트 식이 읽는 정의와, 계산 구간을 정하는 정의가 그렇습니다.
    """
    constants = {name: found.reads for name, found in plan.graph.items() if not found.scenario_dependent}
    return dependencies_first(constants, [*plan.frontier, *extra])


class _Compiled(NamedTuple):
    """C 로 옮긴 정의 하나입니다."""

    source: str
    emitter: PrepEmitter
    #: 길이에 제한이 없는 문자 배열을 돌려주는지입니다.
    unbounded: bool


class PrepProgram:
    """준비 프로그램 하나입니다. :meth:`source` 가 소스이고 :attr:`layout` 이 배치입니다."""

    lanes = 1

    def __init__(self, plan: Plan, names: Iterable[str], strings: dict[str, int], *, check: bool = False) -> None:
        """`names` 는 :func:`prep_closure` 의 정의이고, `strings` 는 커널의 문자 상수와 그 코드입니다.

        `check` 이면 정의를 부를 때마다 결과를 쓸 곳을 정해진 값으로 덮어, 초기화하지 않은 메모리를 읽는 오류를
        찾습니다.
        """
        self.check = check
        self.names = dict.fromkeys(names)
        self.definitions = plan.view.definitions
        self._returns = plan.view.returns
        self._time_methods = {name for name, definition in self.definitions.items() if definition.is_time_method}
        self._strings = dict(strings)
        #: 정의가 부르는 함수입니다.
        self.functions = CompiledFunctions(functools.partial(PrepFunction, self))
        self._compiled: dict[str, _Compiled] = {}
        with ir.remembered_children():
            interpreted = self._compile()
        self.layout = self._place(interpreted)

    def _compile(self) -> dict[str, str]:
        """정의를 하나씩 옮깁니다. 옮기지 못한 정의와 그 이유를 반환합니다."""
        interpreted: dict[str, str] = {}
        for name in self.names:
            try:
                emitter = PrepEmitter(self, self.definitions[name])
                self._compiled[name] = _Compiled(emitter.function(), emitter, emitter.returns_unbounded)
            except ValueError as error:
                interpreted[name] = str(error)
        # 해석기가 계산하는 정의를 읽는 정의도 해석기가 계산합니다.
        settled = False
        while not settled:
            settled = True
            for name, compiled in list(self._compiled.items()):
                if missing := compiled.emitter.reads & interpreted.keys():
                    interpreted[name] = f"reads {min(missing)}, which stays in the interpreter"
                    del self._compiled[name]
                    settled = False
        return interpreted

    def _place(self, interpreted: dict[str, str]) -> PrepLayout:
        """정의마다 값을 저장할 곳을 정합니다."""
        layout = PrepLayout(strings=sorted(self._strings, key=self._strings.__getitem__), interpreted=interpreted)
        for name in sorted(self._compiled, key=self.is_time_method):
            is_time_method, unbounded = self.is_time_method(name), self._compiled[name].unbounded
            offset = layout.step_size if is_time_method else layout.values_size
            entry = PrepEntry(name, is_time_method, offset, self.shape_of(name), unbounded)
            layout.entries.append(entry)
            if is_time_method:
                layout.step_size += entry.size
            else:
                layout.values_size += entry.size
        for _, emitter, _ in self._compiled.values():
            layout.inputs += emitter.inputs.values()
            layout.stack_words += emitter.scratch_words
            layout.uses_tables |= emitter.uses_tables
        return layout

    # ---- 정의를 옮길 때 쓰는 것 ------------------------------------------------------------------

    def infer(self, definition: ir.Definition) -> TypeInference:
        return TypeInference(definition, self._returns, self._time_methods)

    def shape_of(self, name: str) -> ValueShape:
        return value_shape(self.definitions[name].returns)

    def value_type(self, name: str) -> T:
        """정의가 돌려주는 값의 타입입니다. 아직 옮기지 않은 정의의 문자 배열은 길이에 제한이 있는지 모릅니다."""
        found = self._compiled.get(name)
        return dataclasses.replace(T.of(self.shape_of(name)), unbounded=None if found is None else found.unbounded)

    def is_time_method(self, name: str) -> bool:
        return name in self._time_methods

    def string_code(self, text: str) -> int:
        return self._strings.setdefault(text, len(self._strings))

    def site(self, definition: str, line: int, detail: str) -> int:
        """실패한 곳을 기록하지 않습니다. 실패한 정의는 해석기가 다시 계산하고 파이썬의 예외를 냅니다."""
        return 0

    # ---- 소스 ------------------------------------------------------------------------------------

    def source(self) -> str:
        """C 소스 전체입니다."""
        layout = self.layout
        entries = layout.entries
        head = ["/* Prep program generated by uju.compiler.prep - do not edit. */"]
        if self.check:
            head.append("#define UJU_CHECK 1")
        head += [
            '#include "uju_rt.h"',
            literal_table(layout.strings),
            caseless_table(),
            f"#define UJU_RUN_SCALARS {len(RUN_SCALARS)}",
            '#include "uju_prep.h"',
            "",
            f"#define UJU_DEFINITIONS {len(entries)}",
            f"#define UJU_PROPERTIES {layout.properties}",
            f"#define UJU_STEP_SIZE {layout.step_size}",
            f"#define UJU_STACK {layout.stack_words}",
            *(f"#define K_{entry.name} {number}" for number, entry in enumerate(entries)),
            *(f"#define IN_{site.definition}_{site.position} {number}" for number, site in enumerate(layout.inputs)),
            "",
            *(f"static void q_{entry.name}(uju_ctx *ctx, uju_pst *st, int64_t t);" for entry in entries),
            "static const uju_def uju_defs[UJU_DEFINITIONS + 1] = {",
            *(f"    {{q_{entry.name}, {entry.offset}}}," for entry in entries),
            "};",
            '#include "uju_prep_defs.h"',
            "",
        ]
        compiled = [self._compiled[entry.name] for entry in entries]
        called = in_order(function for found in compiled for function in found.emitter.called.values())
        return "\n".join([*head, *(found.source for found in (*called, *compiled))])
