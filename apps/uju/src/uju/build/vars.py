"""기록 변수입니다. 산출물에 어느 변수를 어느 시점에서 저장할지 정합니다.

명령 인자 `--vars` 가 있으면 그것을, 없으면 작업 폴더 `uju.toml` 의 `[[run.vars]]` 를 씁니다(:func:`configured_vars`).
이름과 시점은 실행 입력의 `vars` 로 넘기고, 빌드의 지문에는 이름만 들어갑니다. `uju run` 이 모델을 열지 않고 읽으므로 이
모듈은 pandas 와 분석기를 임포트하지 않습니다.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any, NamedTuple

from uju import config

#: 기록 변수를 어디에서 읽었는지 오류 메시지에 적을 때 씁니다.
VARS_FROM_CLI = "--vars"
VARS_FROM_CONFIG = f"[[run.{config.VARS_KEY}]] in {config.CONFIG_FILENAME}"
VARS_FROM_EITHER = f"{VARS_FROM_CLI} or {VARS_FROM_CONFIG}"


class OutputSpec(NamedTuple):
    """기록 변수 하나입니다. 산출물의 컬럼 하나가 됩니다."""

    name: str
    time_index: int = 0

    @property
    def label(self) -> str:
        """산출물의 컬럼 이름입니다. 시점이 0 이면 변수 이름 그대로입니다."""
        return self.name if self.time_index == 0 else f"{self.name}({self.time_index})"


def record_names(variables: Iterable[tuple[str, int]]) -> list[str]:
    """기록 변수의 이름을 적은 순서대로 한 번씩 반환합니다. `by_month` 의 컬럼이 됩니다."""
    return list(dict.fromkeys(name for name, _time_index in variables))


def configured_vars(override: str | None = None, *, required: bool = True) -> list[OutputSpec]:
    """기록 변수를 읽습니다. `override` 는 `--vars` 의 값입니다. 같은 변수와 시점은 한 번만 남깁니다.

    아무 데도 적지 않았으면 `ValueError` 입니다. `required` 가 거짓이면 빈 목록을 반환합니다. 모델이 출력 목록을
    선언했으면 기록 변수 없이도 빌드할 수 있어 `uju build` 가 그렇게 부릅니다.
    """
    if vars_source(override) == VARS_FROM_CLI:
        return parse_vars(override)
    entries = config.run_vars()
    if not entries and required:
        raise ValueError(
            f"There are no recorded variables to build. Add [[run.{config.VARS_KEY}]] entries to "
            f"{config.config_path()} or pass `--vars`.\n"
            "Example:\n"
            f"[[run.{config.VARS_KEY}]]\n"
            'name = "reserve"\n'
            "times = [0, 60]\n"
        )
    # 한 변수를 블록 둘에 적어 시점이 겹쳐도 `--vars` 처럼 한 번만 남깁니다. 산출물의 컬럼 이름이 겹치면 안 됩니다.
    specs = (spec for index, entry in enumerate(entries) for spec in _read_entry(entry, f"run.vars[{index}]"))
    return list(dict.fromkeys(specs))


def vars_source(override: str | None = None) -> str:
    """:func:`configured_vars` 가 기록 변수를 읽는 곳입니다."""
    return VARS_FROM_CLI if override is not None and override.strip() else VARS_FROM_CONFIG


# =============================================================================
# `--vars` 의 문법
# =============================================================================
#: `NAME`, `NAME(시점)`, `NAME(시작:끝)`, `NAME(시작:끝:간격)`.
_ITEM = re.compile(
    r"(?P<name>[A-Za-z_][A-Za-z0-9_]*)"
    r"(?:\(\s*(?P<start>[0-9]+)(?::(?P<end>[0-9]+)(?::(?P<step>[0-9]+))?)?\s*\))?"
)


def parse_vars(text: str | None) -> list[OutputSpec]:
    """쉼표로 구분한 기록 변수 목록을 읽습니다. 같은 변수와 시점은 한 번만 남깁니다.

    시점은 바로 앞의 이름에만 붙습니다. `"reserve,pv_benefits(0:120:12)"` 는 `reserve` 의 시점 0 과 `pv_benefits` 의 시점 0,
    12, …, 120 입니다. 시점의 구간은 `uju.toml` 의 `range` 처럼 끝을 포함합니다. `--policies 0:10000` 은 번호를 자르는
    구간이라 끝을 포함하지 않습니다.
    """
    items = [item.strip() for item in (text or "").split(",")]
    return list(dict.fromkeys(spec for item in items if item for spec in _parse_item(item)))


def _parse_item(item: str) -> list[OutputSpec]:
    match = _ITEM.fullmatch(item)
    if match is None:
        raise ValueError(
            f"Not recorded-variable syntax: {item!r}\n"
            "  It must be one of NAME | NAME(time) | NAME(start:end:step) "
            "(for example reserve, pv_benefits(12), pv_benefits(0:120:12))."
        )
    start = int(match["start"] or 0)
    end = int(match["end"] or start)
    step = int(match["step"] or 1)
    if step < 1:
        raise ValueError(f"The step of a range must be 1 or more: {item!r}")
    if end < start:
        raise ValueError(f"The end of a range must be start or more: {item!r}")
    return [OutputSpec(match["name"], time_index) for time_index in range(start, end + 1, step)]


# =============================================================================
# `[[run.vars]]` 의 항목
# =============================================================================
def _read_entry(entry: Any, label: str) -> list[OutputSpec]:
    """항목 하나를 읽습니다. 시점은 `time`, `times`, `range` 가운데 하나로 적습니다."""
    where = f"in {config.CONFIG_FILENAME}"
    if not isinstance(entry, dict):
        raise ValueError(f"{label} {where} must be a table.")
    name = entry.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"{label}.name {where} must be a non-empty string.")
    name = name.strip()
    if not name.isidentifier():
        raise ValueError(f"{label}.name {where} must be a Python identifier: {name}")
    keys = [key for key in ("time", "times", "range") if key in entry]
    if len(keys) != 1:
        raise ValueError(f"{label} {where} must have only one of time, times and range.")
    (key,) = keys
    return [OutputSpec(name, time_index) for time_index in _read_times(key, entry[key], f"{label}.{key}", where)]


def _read_times(key: str, value: Any, label: str, where: str) -> Iterable[int]:
    if key == "time":
        return [_read_time(value, f"{label} {where}")]
    if key == "times":
        if not isinstance(value, list) or not value:
            raise ValueError(f"{label} {where} must be a non-empty array of integers.")
        return [_read_time(item, f"{label}[{index}] {where}") for index, item in enumerate(value)]
    if not isinstance(value, dict):
        raise ValueError(f"{label} {where} must be a table.")
    start = _read_time(value.get("start"), f"{label}.start {where}")
    end = _read_time(value.get("end"), f"{label}.end {where}")
    step = _read_time(value.get("step", 1), f"{label}.step {where}")
    if step == 0:
        raise ValueError(f"{label}.step {where} must be 1 or more.")
    if end < start:
        raise ValueError(f"{label}.end {where} must be start or more.")
    return range(start, end + 1, step)


def _read_time(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label} must be an integer of 0 or more.")
    return value
