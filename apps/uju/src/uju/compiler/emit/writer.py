"""들여쓰기를 맞추며 C 소스를 한 줄씩 씁니다."""

from __future__ import annotations

import contextlib
from collections.abc import Iterator


class Writer:
    """쓰고 있는 C 함수의 본문입니다."""

    def __init__(self) -> None:
        self.start_over()

    def start_over(self) -> None:
        """쓴 것을 모두 지웁니다."""
        self.lines: list[str] = []
        self.indent = 1
        self._names = 0

    def line(self, text: str) -> None:
        self.lines.append("    " * self.indent + text)

    def fresh(self, prefix: str) -> str:
        """함수 안에서 한 번만 쓰는 C 이름입니다."""
        self._names += 1
        return f"{prefix}{self._names}"

    @contextlib.contextmanager
    def block(self, head: str = "") -> Iterator[None]:
        """`head { … }` 입니다."""
        self.line(f"{head} {{" if head else "{")
        self.indent += 1
        yield
        self.indent -= 1
        self.line("}")

    @contextlib.contextmanager
    def otherwise(self) -> Iterator[None]:
        """바로 앞의 블록에 `else` 를 붙입니다. 안에서 쓴 줄이 없으면 붙이지 않습니다."""
        closing = self.lines.pop()
        self.line("} else {")
        start = len(self.lines)
        self.indent += 1
        yield
        self.indent -= 1
        if len(self.lines) == start:
            self.lines[-1] = closing
        else:
            self.line("}")

    @contextlib.contextmanager
    def counted(self, count: int | str, prefix: str = "k") -> Iterator[str]:
        """0 부터 `count` 앞까지 도는 `for` 입니다. 카운터의 이름을 줍니다."""
        k = self.fresh(prefix)
        with self.block(f"for (int64_t {k} = 0; {k} < {count}; {k}++)"):
            yield k

    @contextlib.contextmanager
    def discarded(self) -> Iterator[None]:
        """안에서 쓴 줄과 이름을 버립니다."""
        saved = (list(self.lines), self.indent, self._names)
        try:
            yield
        finally:
            self.lines, self.indent, self._names = saved
