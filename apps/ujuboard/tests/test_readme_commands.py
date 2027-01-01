"""README 에 적은 `ujuboard` 명령을 지금 파서가 읽는지 확인합니다."""

from __future__ import annotations

import re
import shlex
from pathlib import Path

import pytest

from ujuboard.cli.main import build_parser, with_default_command
from ujuboard.runtime import viewfile

_README = Path(__file__).resolve().parents[1] / "README.md"

#: 코드 블록의 줄 `uv run ujuboard …` 입니다. 대괄호가 있는 줄은 명령이 아니라 문법을 적은 것입니다.
_COMMANDS = re.findall(r"^uv run ujuboard\b([^\[\n]*)$", _README.read_text(encoding="utf-8"), re.MULTILINE)


def test_the_readme_has_commands() -> None:
    assert len(_COMMANDS) > 5


@pytest.mark.parametrize("command", _COMMANDS)
def test_the_parser_reads_the_command(command) -> None:
    parser = build_parser()
    # `posix=False` 는 Windows 경로의 `\` 를 그대로 둡니다.
    lexer = shlex.shlex(command, posix=False, punctuation_chars=False)
    lexer.whitespace_split = True
    args = parser.parse_args(with_default_command(parser, list(lexer)))
    assert args.view is None or viewfile.is_view_file(args.view)
