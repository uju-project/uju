"""실행이 폭을 정하는 배열 차원입니다.

모델은 `sizes.py` 에서 폭의 이름과 기본값만 선언합니다.

    NUM_FUNDS = run_axis("NUM_FUNDS", 8)

실행은 모델을 임포트하기 전에 `set_axes({"NUM_FUNDS": 1})` 로 값을 정합니다. 값은 작업 폴더 `uju.toml` 의 `[run.axes]`
에 적습니다. 그러면 `Shape(sizes.NUM_FUNDS + 1)` 과 Record 의 dtype 이 임포트할 때 이번 실행의 폭으로 정해집니다. C
엔진은 폭을 컴파일에 넣으므로 값마다 따로 빌드합니다. 값을 정하지 않은 프로세스에서는 기본값을 씁니다.

모델이 `run_axis()` 로 읽은 폭은 바꿀 수 없습니다. 이미 만든 배열 모양이 앞의 값을 쓰기 때문입니다.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Self

from .valueforms import is_identifier, is_positive_int


class AxisWidth(int):
    """실행이 정하는 폭입니다. 이름과 기본값을 함께 가진 정수입니다.

    분석기는 모델의 모듈에 있는 이 값에서 어떤 폭을 선언했는지 읽습니다(`ModelAnalyzer.axis_defaults`). 더하거나 곱한
    결과는 보통 정수입니다. `repr` 도 정수의 것입니다. 빌드 키와 생성한 코드가 그 표기를 수로 읽습니다.
    """

    name: str
    default: int

    def __new__(cls, value: int, name: str, default: int) -> Self:
        width = super().__new__(cls, value)
        width.name = name
        width.default = default
        return width

    def __getnewargs__(self) -> tuple[int, str, int]:
        return int(self), self.name, self.default


#: 실행이 정한 폭입니다.
_values: dict[str, int] = {}
#: 모델이 선언한 폭의 기본값입니다.
_defaults: dict[str, int] = {}


def _check_name(name: str) -> None:
    if not is_identifier(name):
        raise ValueError(f"An axis name must be a Python identifier: {name!r}")


def _check_width(name: str, value: object) -> int:
    if not is_positive_int(value):
        raise ValueError(f"The width of axis {name} must be an integer of 1 or more: {value!r}")
    return int(value)


def set_axes(values: Mapping[str, int]) -> None:
    """이 프로세스가 쓸 폭을 정합니다. 모델을 임포트하기 전에 부릅니다.

    모델이 이미 읽은 폭을 다른 값으로 바꾸면 `RuntimeError` 입니다. 모델이 선언하지 않은 이름은 여기서 알 수 없어
    :func:`resolve_axes` 가 검사합니다.
    """
    for name, raw in values.items():
        _check_name(name)
        value = _check_width(name, raw)
        if name in _defaults and (fixed := current_axes()[name]) != value:
            raise RuntimeError(
                f"Axis {name} is already fixed at {fixed}. "
                f"To change it to {value}, set it before the model is imported."
            )
        _values[name] = value


def run_axis(name: str, default: int) -> AxisWidth:
    """Declares an axis width in the model source: ``NUM_FUNDS = run_axis("NUM_FUNDS", 10)``.

    The value is the one the run set, or ``default`` when the run set none. Bind the result to a module-level name
    before using it in arithmetic: uju finds the declared axes by those names. `uju check` compares the names in
    `[run.axes]` with the declared ones.
    """
    _check_name(name)
    default = _check_width(name, default)
    if _defaults.setdefault(name, default) != default:
        raise ValueError(f"The default of axis {name} is declared twice: {_defaults[name]} and {default}")
    return AxisWidth(_values.get(name, default), name, default)


def current_axes() -> dict[str, int]:
    """선언하거나 정한 모든 폭의 값입니다."""
    return {**_defaults, **_values}


def resolve_axes(values: Mapping[str, object] | None, defaults: Mapping[str, int]) -> dict[str, int]:
    """기본값에 실행 입력의 폭을 덮어 이번 실행의 폭을 모두 반환합니다.

    선언하지 않은 이름과 1 이상의 정수가 아닌 값은 `ValueError` 입니다.
    """
    resolved = dict(defaults)
    for name, raw in (values or {}).items():
        if name not in defaults:
            known = ", ".join(sorted(defaults)) or "(none)"
            raise ValueError(f"[run.axes] {name}: the model does not declare this axis. Declared axes: {known}")
        resolved[name] = _check_width(name, raw)
    return resolved


def reset_axes() -> None:
    """정한 폭과 선언을 모두 지웁니다."""
    _values.clear()
    _defaults.clear()
