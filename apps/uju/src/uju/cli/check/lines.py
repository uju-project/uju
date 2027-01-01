"""`uju check` 가 출력하는 줄의 모양입니다. 절의 제목과 절 안의 항목이 있습니다."""

from __future__ import annotations

import contextlib

from .. import output as cli_output

#: 절의 수입니다. 절의 제목을 `[1/8]` 처럼 적습니다.
SECTIONS = 8


def emit(
    status: str,
    message: str,
    *,
    check: str | None = None,
    prefix: str = "  ",
    tag: str | None = None,
    stderr: bool | None = None,
    **fields: object,
) -> None:
    """절 안의 항목을 들여 써서 출력합니다.

    `check` 는 `--json` 에 적는 점검 이름이고, 주지 않으면 열려 있는 점검의 이름을 씁니다.
    """
    with cli_output.check_section(check) if check else contextlib.nullcontext():
        cli_output.emit(status, message, prefix=prefix, tag=tag, stderr=stderr, **fields)


def section(step: int, title: str) -> None:
    """절의 제목과 밑줄을 출력합니다. `-q` 면 출력하지 않습니다."""
    cli_output.narrate(f"[{step}/{SECTIONS}] {title}...")
    cli_output.narrate("-" * 40)
