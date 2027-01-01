"""uju: an actuarial modeling framework.

A model is a class that inherits `Uju`. The names a model imports from here (`Uju`, `ModelSpec`, `case`,
`return_value`, `at` and the others in `__all__`) are the public API.
"""

# 공개 이름은 처음 쓸 때 임포트합니다(PEP 562). `import uju` 만으로는 pandas 를 임포트하지 않으므로 CLI 가 `--help` 를
# 빨리 출력합니다.

from importlib.metadata import version
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # 타입 검사기와 IDE 가 보는 정의입니다.
    from .axes import run_axis
    from .cases import case
    from .core import Uju
    from .declarations import policy_field
    from .definitions import return_value
    from .idioms import (
        at,
        carry_into,
        exact_int,
        lane_at,
        lane_put,
        num_to_text,
        put,
        round_away,
        round_half_away,
        round_toward_zero,
        text_array,
        text_at,
        text_left,
        text_length,
        text_mid,
        text_right,
        text_to_num,
    )
    from .lanes import lane_axis
    from .schema import Array, Record, Shape
    from .spec import ModelSpec

__version__ = version("uju")

#: 공개 이름을 정의한 모듈입니다. `__all__` 의 이름이 모두 있어야 합니다(`test_public_api.py`).
_HOME = {
    "Uju": "core",
    "Array": "schema",
    "ModelSpec": "spec",
    "Record": "schema",
    "Shape": "schema",
    "at": "idioms",
    "carry_into": "idioms",
    "case": "cases",
    "policy_field": "declarations",
    "exact_int": "idioms",
    "lane_at": "idioms",
    "lane_put": "idioms",
    "lane_axis": "lanes",
    "num_to_text": "idioms",
    "put": "idioms",
    "return_value": "definitions",
    "round_away": "idioms",
    "round_half_away": "idioms",
    "round_toward_zero": "idioms",
    "run_axis": "axes",
    "text_array": "idioms",
    "text_at": "idioms",
    "text_left": "idioms",
    "text_length": "idioms",
    "text_mid": "idioms",
    "text_right": "idioms",
    "text_to_num": "idioms",
}

__all__ = (
    "Array",
    "ModelSpec",
    "Record",
    "Shape",
    "Uju",
    "__version__",
    "at",
    "carry_into",
    "case",
    "exact_int",
    "lane_at",
    "lane_axis",
    "lane_put",
    "num_to_text",
    "policy_field",
    "put",
    "return_value",
    "round_away",
    "round_half_away",
    "round_toward_zero",
    "run_axis",
    "text_array",
    "text_at",
    "text_left",
    "text_length",
    "text_mid",
    "text_right",
    "text_to_num",
)


def __getattr__(name: str):
    home = _HOME.get(name)
    if home is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    from importlib import import_module

    return getattr(import_module(f".{home}", __name__), name)


def __dir__() -> list[str]:
    return sorted(__all__)
