"""실행 파일들이 함께 지키는 명령의 규칙입니다. 앱마다의 테스트가 자기 파서로 확인합니다."""

from __future__ import annotations

import argparse
import os
import re
from collections.abc import Iterator
from unittest import mock

from uju.console import display_width

#: 서브커맨드의 앞과 뒤 어디에 적어도 되는 옵션입니다.
_GLOBAL_OPTIONS = {"-C", "--directory", "-q", "--quiet", "-v", "--verbose"}

#: 값의 이름입니다. 쉼표 목록은 같은 이름을 두 번 적습니다(`NAME[,NAME]`). `DIR` 은 어떤 폴더인지 알 수 없습니다.
_METAVAR = re.compile(r"(?!DIR\b)(?P<item>[A-Z][A-Z_:]*)(\[,(?P=item)\]|\[:STEP\])?")

_HANGUL = re.compile("[가-힣]")


def commands(parser: argparse.ArgumentParser) -> Iterator[argparse.ArgumentParser]:
    """파서와, 그 아래 모든 서브커맨드의 파서입니다. `prog` 가 `uju config show` 같은 명령의 이름입니다."""
    yield parser
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for command in action.choices.values():
                yield from commands(command)


# =============================================================================
# 규칙
# =============================================================================
def violations(parser: argparse.ArgumentParser) -> list[str]:
    """규칙을 어긴 명령과 이유입니다."""
    rules = (_options, _values, _defaults, _groups, _help)
    return [f"{command.prog}: {problem}" for command in commands(parser) for rule in rules for problem in rule(command)]


def _options(command: argparse.ArgumentParser) -> Iterator[str]:
    options = {flag: action for action in command._actions for flag in action.option_strings}
    if missing := _GLOBAL_OPTIONS - options.keys():
        yield f"전역 옵션이 없습니다: {sorted(missing)}"
    elif not (
        isinstance(options["-v"], argparse._CountAction) and isinstance(options["-q"], argparse._StoreTrueAction)
    ):
        yield "-v 는 적은 횟수를 세고 -q 는 값을 받지 않습니다"
    if command.allow_abbrev:
        yield "줄인 옵션 이름을 받습니다. 옵션을 추가하면 줄인 이름의 뜻이 달라집니다"
    for flag, action in options.items():
        if flag.startswith("--out") and flag != "--out":
            yield f"쓸 경로의 이름은 --out 입니다: {flag}"
        if f"{flag}s" in action.option_strings:
            yield f"단수와 복수를 함께 받습니다: {flag}"


def _values(command: argparse.ArgumentParser) -> Iterator[str]:
    for action in command._actions:
        name = "/".join(action.option_strings) or action.dest
        if action.option_strings and action.nargs == "+":
            yield f"목록은 쉼표로 나눕니다. 공백으로 나누면 뒤의 위치 인자까지 읽습니다: {name}"
        if isinstance(action, argparse._SubParsersAction) or (action.option_strings and action.metavar is None):
            continue
        if not all(_METAVAR.fullmatch(metavar) for metavar in str(action.metavar).split("|")):
            yield f"값의 이름을 알 수 없습니다: {name} {action.metavar}"


def _defaults(command: argparse.ArgumentParser) -> Iterator[str]:
    for action in command._actions:
        takes_a_value = action.option_strings and action.nargs != 0 and not action.required
        if takes_a_value and action.help != argparse.SUPPRESS and "Default" not in action.help:
            yield f"생략하면 어떻게 되는지 도움말에 없습니다: {'/'.join(action.option_strings)}"


def _groups(command: argparse.ArgumentParser) -> Iterator[str]:
    """argparse 는 metavar 가 없으면 사용법에 서브커맨드를 `{init,migrate,…}` 로 모두 적습니다."""
    for action in command._actions:
        if isinstance(action, argparse._SubParsersAction):
            if action.metavar not in ("COMMAND", "ACTION"):
                yield f"서브커맨드의 이름은 COMMAND 나 ACTION 입니다: {action.metavar}"
            if hidden := action.choices.keys() - {choice.dest for choice in action._choices_actions}:
                yield f"도움말이 없는 서브커맨드입니다: {sorted(hidden)}"


def _help(command: argparse.ArgumentParser) -> Iterator[str]:
    if not command.description:
        yield "무엇을 하는 명령인지 설명이 없습니다"
    for columns in (80, 120):
        with mock.patch.dict(os.environ, COLUMNS=str(columns)):
            text = command.format_help()
        if wide := [line for line in text.splitlines() if display_width(line) > columns]:
            yield f"도움말이 {columns}열보다 넓습니다: {wide[0]!r}"
    if _HANGUL.search(text) or "**" in text:
        yield "도움말은 서식이 없는 영어입니다"


# =============================================================================
# 명령의 모양
# =============================================================================
def surface(parser: argparse.ArgumentParser) -> str:
    """명령마다의 옵션, 위치 인자, 서브커맨드를 한 줄에 하나씩 적습니다. 스냅샷과 비교합니다."""
    entries = [(command.prog.split(), line) for command in commands(parser) for line in _lines(command)]
    return "".join(f"{' '.join(names)} {line}\n" for names, line in sorted(entries))


def _lines(command: argparse.ArgumentParser) -> Iterator[str]:
    position = 0
    for action in command._actions:
        if action.option_strings:
            name = "/".join(action.option_strings)
        else:
            position += 1
            name = f"[{position}] {action.metavar or action.dest}"
        if isinstance(action, argparse._SubParsersAction):
            choices = ",".join(sorted(action.choices))
            yield f"[{position}] {{subcommand}} choices={choices}{' required' * action.required}"
        elif not isinstance(action, argparse._HelpAction):
            yield " ".join([name, *_attributes(command, action)])
    for group in command._mutually_exclusive_groups:
        members = sorted("/".join(action.option_strings) or action.dest for action in group._group_actions)
        yield f"(exclusive) {' | '.join(members)}{' required' * group.required}"


def _attributes(command: argparse.ArgumentParser, action: argparse.Action) -> Iterator[str]:
    kinds = {kind: name for name, kind in command._registries["action"].items() if name}
    kind = kinds[type(action)]
    yield f"action={kind}"
    if action.nargs not in (None, 0):
        yield f"nargs={action.nargs}"
    if action.option_strings and action.metavar is not None:
        yield f"metavar={action.metavar}"
    if action.choices is not None:
        yield f"choices={','.join(sorted(map(str, action.choices)))}"
    if kind not in ("store_true", "store_false"):
        if action.const is not None:
            yield f"const={action.const!r}"
        # 폴더의 기본값은 PC 마다 다르므로 적지 않습니다.
        if action.default not in (None, argparse.SUPPRESS) and not os.path.isabs(str(action.default)):
            yield f"default={action.default!r}"
    if action.required and action.option_strings:
        yield "required"
    if action.help == argparse.SUPPRESS:
        yield "hidden"
