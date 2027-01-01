"""0 에서 시작하는 저장소를 언제 0 으로 채울지 정합니다.

반환하는 배열·Record 와 `np.zeros` 로 만든 지역 배열은 0 에서 시작합니다. 커널이 부를 때마다 이것을 모두 채우면
느리므로, 채우는 시점을 그 부분을 처음 읽거나 쓰는 문장 앞까지 미룹니다. 그 문장이 읽지 않고 전체를 덮어쓰면 채우지
않습니다. 문장마다 무엇을 읽고 덮어쓰는지는 :mod:`uju.compiler.zerofill` 이 찾습니다.
"""

from __future__ import annotations

import contextlib
import dataclasses
from collections.abc import Collection, Iterable, Iterator

from ...ir import nodes as ir
from ..zerofill import WHOLE, ZeroedStorage, never_read
from .writer import Writer


@dataclasses.dataclass
class FillRecord:
    """저장소 하나를 채운 결과입니다. 개발 도구가 이 기록으로 채움이 남은 정의를 찾습니다."""

    #: 지역 배열의 이름입니다. 반환값이면 `return` 입니다.
    label: str
    #: 저장소의 워드 수입니다.
    words: int
    #: 소스에 남은 채움의 워드 수입니다. 두 갈래에서 따로 채우면 두 번 셉니다.
    filled: int = 0
    #: 그 가운데 정의를 부를 때마다 실행하는 채움의 워드 수입니다.
    always: int = 0
    #: 덮어쓰는 문장이 있어 채우지 않은 부분이 있는지입니다.
    overwritten: bool = False
    #: 한 갈래에서만 채운 부분이 있는지입니다.
    branched: bool = False
    #: 처음부터 채울 필요가 없는 지역 배열의 까닭입니다(`unread`, `first`).
    exempt: str = ""

    @property
    def verdict(self) -> str:
        """결과를 한 낱말로 나타냅니다.

        `unread` 는 읽는 곳이 없는 배열이고 `first` 는 읽는 원소를 모두 먼저 쓰는 배열입니다. `proven` 은 채움이 없고,
        `partial` 은 일부만 채우고, `filled` 는 전체를 채웁니다.
        """
        if self.exempt:
            return self.exempt
        if self.filled == 0:
            return "proven"
        if self.overwritten or self.branched or self.filled < self.words:
            return "partial"
        return "filled"


@dataclasses.dataclass(frozen=True)
class _Pending:
    """채움을 미룬 저장소입니다."""

    storage: ZeroedStorage
    record: FillRecord
    #: 지역 배열을 읽거나 쓰는 이름의 노드(`id`)입니다. 만든 대입의 대상은 뺍니다. 반환값이면 비어 있습니다.
    uses: frozenset[int] = frozenset()


class ZeroFills:
    """본문을 쓰는 동안 채움을 미룬 저장소입니다. 저장소는 그 시작을 가리키는 C 포인터 식으로 구분합니다."""

    def __init__(self, writer: Writer) -> None:
        self.records: list[FillRecord] = []
        #: 지금 쓰는 블록의 깊이입니다. 본문의 맨 바깥 블록이 1 입니다.
        self.depth = 0
        self._writer = writer
        self._pending: dict[str, _Pending] = {}
        #: 저장소에서 아직 채우지 않은 부분입니다. 남은 부분이 없는 저장소는 넣지 않습니다.
        self._left: dict[str, frozenset[str]] = {}
        #: 바깥 루프부터, 루프에 들어올 때 있던 저장소입니다.
        self._before_loop: list[frozenset[str]] = []
        #: 레인마다 실행 여부가 다른 갈래 안에서만 쓰는 배열과, 그 갈래 블록의 깊이입니다.
        self._arm_depth: dict[str, int] = {}

    # ---- 저장소 추가 -----------------------------------------------------------------------------

    def add_return(self, pointer: str, storage: ZeroedStorage, words: int) -> None:
        """반환값을 쓰는 곳입니다."""
        self._add(pointer, _Pending(storage, FillRecord("return", words)))

    def add_local(
        self, pointer: str, target: ir.Local, body: tuple[ir.Node, ...], *, ndim: int, words: int, written_first: bool
    ) -> None:
        """본문이 `np.zeros` 로 만든 지역 배열입니다. `written_first` 는 읽는 원소를 모두 먼저 쓰는지입니다."""
        name = target.name
        exempt = "unread" if never_read(body, name) else "first" if written_first else ""
        record = FillRecord(name, words, exempt=exempt)
        if exempt:
            self.records.append(record)
            return
        uses = frozenset(id(node) for node in _locals(body, {name}) if node is not target)
        storage = ZeroedStorage(frozenset((name,)), {WHOLE: (0, words)}, ndim=ndim)
        self._add(pointer, _Pending(storage, record, uses))

    def _add(self, pointer: str, pending: _Pending) -> None:
        self.records.append(pending.record)
        self._pending[pointer] = pending
        self._left[pointer] = frozenset(pending.storage.parts)

    # ---- 채우기 ----------------------------------------------------------------------------------

    def flush_all(self, *, nested: bool = False) -> None:
        """남은 부분을 모두 채웁니다. `nested` 는 정의를 부를 때마다 실행하지 않는 곳인지입니다."""
        for pointer in list(self._left):
            self._flush(pointer, nested=nested)

    def flush_return(self) -> None:
        """반환값에서 남은 부분을 채웁니다."""
        for pointer in list(self._left):
            if self._pending[pointer].storage.returned:
                self._flush(pointer)

    def _flush(self, pointer: str, parts: frozenset[str] | None = None, *, nested: bool = False) -> None:
        pending, left = self._pending[pointer], self._left[pointer]
        parts = left if parts is None else parts & left
        for offset, words in _merged(pending.storage.parts[part] for part in parts):
            start = f"{pointer} + {offset}" if offset else pointer
            self._writer.line(f"uju_zero({start}, {words});")
            pending.record.filled += words
            if self.depth <= 1 and not nested:
                pending.record.always += words
        self._keep(pointer, left - parts)

    def _keep(self, pointer: str, parts: frozenset[str]) -> None:
        if parts:
            self._left[pointer] = parts
        else:
            self._left.pop(pointer, None)

    # ---- 문장 ------------------------------------------------------------------------------------

    def settle(self, statement: ir.Node, *, masked: bool) -> None:
        """문장을 쓰기 전에, 문장이 읽거나 쓰는 부분을 채우거나 채우지 않기로 정합니다.

        `masked` 는 문장의 실행 여부가 레인마다 다를 수 있는지입니다. 그런 문장은 다른 레인의 값을 남기므로 덮어쓰는
        것으로 세지 않습니다. 레인 갈래 안에서만 쓰는 배열은 예외입니다. 그 갈래의 레인만 배열을 읽고, 갈래의 맨 바깥
        블록에 있는 쓰기는 그 레인을 모두 씁니다.
        """
        if not self._left:
            return
        if self._before_loop and ir.breaks_out((statement,)):
            self._flush_loop()
        for pointer in list(self._left):
            touched = self._touched(pointer, (statement,))
            if not touched:
                continue
            pending = self._pending[pointer]
            writes_all = not masked or self._arm_depth.get(pointer) == self.depth
            if writes_all and touched <= pending.storage.overwritten_by(statement):
                pending.record.overwritten = True
                self._keep(pointer, self._left[pointer] - touched)
            elif not self._decided_inside(pointer, statement):
                self._flush(pointer, touched)

    def _touched(self, pointer: str, nodes: Collection[ir.Node]) -> frozenset[str]:
        return self._left[pointer] & self._pending[pointer].storage.touched_by(*nodes)

    def _decided_inside(self, pointer: str, statement: ir.Node) -> bool:
        """문장 안의 블록에서 따로 정하는지입니다."""
        match statement:
            case ir.Guarded():
                return True
            case ir.If(test=test, body=body, orelse=orelse):
                arms = (*body, *orelse)
                return not (self._touched(pointer, (test,)) or ir.has_return(arms) or ir.breaks_out(arms))
        return False

    @contextlib.contextmanager
    def block(self) -> Iterator[None]:
        """블록 하나를 쓰는 동안입니다."""
        self.depth += 1
        yield
        self.depth -= 1

    @contextlib.contextmanager
    def loop(self) -> Iterator[None]:
        """루프의 본문을 쓰는 동안입니다.

        본문에서 만든 배열은 본문 끝에서 채웁니다. 다음 바퀴가 앞에서 읽을 수 있기 때문입니다.
        """
        self._before_loop.append(frozenset(self._left))
        yield
        self._flush_loop(nested=True)
        self._before_loop.pop()

    def _flush_loop(self, *, nested: bool = False) -> None:
        for pointer in [pointer for pointer in self._left if pointer not in self._before_loop[-1]]:
            self._flush(pointer, nested=nested)

    # ---- 갈래 ------------------------------------------------------------------------------------

    def branches(self, node: ir.If) -> Branches:
        """`if` 의 두 갈래에서 채울 것을 정합니다."""
        return Branches(self, node)


class Branches:
    """`if` 하나의 두 갈래입니다.

    조건이 모든 레인에서 같으면 갈래마다 :meth:`arm` 안에서 쓰고 :meth:`close` 로 끝냅니다. 조건이 레인 값이면 두 갈래를
    모두 실행할 수 있으므로, :meth:`flush_shared` 를 먼저 부르고 갈래마다 :meth:`lane_arm` 안에서 씁니다.
    """

    def __init__(self, fills: ZeroFills, node: ir.If) -> None:
        arms = (*node.body, *node.orelse)
        self._fills = fills
        self._before = dict(fills._left)
        #: 두 갈래가 읽거나 쓰는 부분입니다.
        self._touched = {pointer: found for pointer in fills._left if (found := fills._touched(pointer, arms))}
        inside = {id(local) for local in ir.walk(arms) if isinstance(local, ir.Local)}
        #: 이 `if` 안에서만 쓰는 지역 배열입니다. 밖에서 읽지 않으므로 갈래 끝에 남은 부분은 채우지 않습니다.
        self._confined = [p for p in self._touched if (uses := fills._pending[p].uses) and uses <= inside]

    @contextlib.contextmanager
    def arm(self) -> Iterator[None]:
        """갈래 하나를 쓰는 동안입니다.

        다른 갈래와 뒤의 문장이 같은 상태에서 시작하게, 이 `if` 가 쓰는 부분은 갈래 끝에서 채웁니다.
        """
        fills = self._fills
        fills._left = dict(self._before)
        yield
        for pointer, left in list(fills._left.items()):
            if pointer in self._confined:
                continue
            parts = left & self._touched.get(pointer, frozenset()) if pointer in self._before else left
            if parts:
                fills._pending[pointer].record.branched = True
                fills._flush(pointer, parts, nested=True)

    def close(self) -> None:
        """두 갈래를 모두 쓴 뒤의 상태로 바꿉니다."""
        fills = self._fills
        fills._left = dict(self._before)
        for pointer, parts in self._touched.items():
            fills._keep(pointer, frozenset() if pointer in self._confined else fills._left[pointer] - parts)

    def flush_shared(self) -> None:
        """`if` 밖에서도 쓰는 저장소를 갈래 앞에서 채웁니다."""
        for pointer, parts in self._touched.items():
            if pointer not in self._confined:
                self._fills._flush(pointer, parts)

    @contextlib.contextmanager
    def lane_arm(self) -> Iterator[None]:
        """갈래 하나를 쓰는 동안입니다. `if` 안에서만 쓰는 배열은 갈래마다 처음부터 따로 정합니다."""
        fills = self._fills
        for pointer in self._confined:
            fills._left[pointer] = self._before[pointer]
            fills._arm_depth[pointer] = fills.depth + 1
        yield
        for pointer in self._confined:
            del fills._arm_depth[pointer]
            fills._keep(pointer, frozenset())


def _locals(body: tuple[ir.Node, ...], names: Collection[str]) -> list[ir.Local]:
    return [node for node in ir.walk(body) if isinstance(node, ir.Local) and node.name in names]


def _merged(spans: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """(시작, 길이) 가운데 이어진 것을 합칩니다."""
    merged: list[tuple[int, int]] = []
    for start, length in sorted(spans):
        if merged and sum(merged[-1]) == start:
            merged[-1] = (merged[-1][0], merged[-1][1] + length)
        else:
            merged.append((start, length))
    return merged
