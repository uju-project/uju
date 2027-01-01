"""모델 패키지를 임포트합니다. 배열의 크기는 모델을 임포트할 때 정해지므로 시나리오 수와 축을 먼저 설정합니다.

모델 패키지를 찾는 일은 :mod:`uju.build.target` 이 합니다.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from types import ModuleType

from . import __version__
from .axes import set_axes
from .config import app_root, get_settings, run_axes
from .lanes import set_lane_axis
from .modelpackage import MODEL_ATTRIBUTE


def load_model(name: str, root: Path | None = None) -> tuple[ModuleType, type]:
    """작업 폴더의 시나리오 수와 축으로 모델을 임포트하고 `(모듈, Model 클래스)` 를 반환합니다.

    `root` 는 모델 패키지가 있는 폴더입니다. 생략하면 작업 폴더입니다.
    """
    if num_scenarios := get_settings().run_num_scenarios:
        set_lane_axis(num_scenarios)
    set_axes(run_axes())
    return import_model(name, root if root is not None else app_root())


def import_model(name: str, root: Path) -> tuple[ModuleType, type]:
    """설정을 읽지 않고 모델을 임포트합니다. 시나리오 수와 축을 설정하지 않았으면 모델이 선언한 기본값을 씁니다.

    모델 프로젝트는 설치하는 패키지가 아니므로 `root` 를 임포트 경로의 맨 앞에 추가합니다.
    """
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    try:
        module = importlib.import_module(name)
    except ImportError as error:
        raise SystemExit(_import_failure_message(name, error)) from error
    model_cls = getattr(module, MODEL_ATTRIBUTE, None)
    if model_cls is None:
        raise SystemExit(f"Package '{name}' has no Model class.")
    return module, model_cls


def _import_failure_message(name: str, error: ImportError) -> str:
    """임포트하지 못한 이유입니다. uju 에 없는 이름을 임포트했으면 버전이 다른 것이므로 다음에 할 일도 적습니다."""
    message = f"Cannot import model package '{name}': {error}"
    if isinstance(error, ModuleNotFoundError) or (error.name or "").split(".")[0] != "uju":
        return message
    return (
        f"{message}\n"
        f"  Running uju: {__version__} ({Path(__file__).parent})\n"
        "  This uju lacks a name the model calls. The model and this uju are different versions.\n"
        "  → If the model is for a newer uju, raise this project's uju to that version (`uv sync`, then `uv run uju "
        "--version`).\n"
        "  → If the model is for an older uju, change the model code to this uju's API, or run it with the uju version "
        "the model was written for."
    )
