"""모델 사본의 패키지를 import 하고 메모리에서 내립니다. 실행 탭의 입력을 모델에 쓰고 읽습니다.

모델은 import 할 때 시나리오 폭과 이름 있는 축의 값으로 배열의 모양을 정합니다. 그래서 색인을 만들 때와 계산할 때 모두
import 하기 전에 두 값을 정합니다(`apply_import_axes`).

색인은 임시 폴더에 복사한 패키지를 import 해 만들고(`runtime/snapshot.py`), 계산은 완성한 사본의 패키지를 import 합니다.
이름이 같은 패키지이므로 앞의 것을 `sys.modules` 에서 지워야 뒤의 것을 import 합니다.
"""

from __future__ import annotations

import contextlib
import importlib
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path
from types import ModuleType
from typing import Any

from uju.axes import set_axes
from uju.core import Uju
from uju.lanes import set_lane_axis
from uju.plural import counted
from uju.run.slices import parquet_rows


# =============================================================================
# import
# =============================================================================
def apply_import_axes(num_scenarios: int | None, axes: Mapping[str, int] | None) -> None:
    """모델을 import 하기 전에 시나리오 폭과 이름 있는 축의 폭을 정합니다. 값이 없으면 그 설정은 바꾸지 않습니다."""
    if num_scenarios:
        set_lane_axis(num_scenarios)
    if axes:
        set_axes(dict(axes))


def load_model(folder: Path, package: str) -> type[Uju]:
    """`folder` 의 모델 패키지를 import 하고 모델 클래스를 반환합니다.

    `folder` 를 `sys.path` 맨 앞에 두어, 설치한 같은 이름의 패키지보다 먼저 찾게 합니다. 같은 이름의 다른 패키지를 이미
    import 했으면 먼저 `unload_model` 로 내려야 합니다.
    """
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
    model_cls = getattr(importlib.import_module(package), "Model", None)
    if model_cls is None:
        raise AttributeError(f"Package '{package}' has no Model class.")
    return model_cls


def unload_model(folder: Path, package: str) -> None:
    """`load_model` 로 import 한 패키지를 `sys.modules` 와 `sys.path` 에서 지웁니다."""
    _pop_modules(package)
    with contextlib.suppress(ValueError):
        sys.path.remove(str(folder))
    importlib.invalidate_caches()


@contextlib.contextmanager
def without_model(package: str) -> Iterator[None]:
    """블록 안에서 이미 import 한 패키지를 `sys.modules` 에서 뺐다가 블록이 끝나면 되돌립니다.

    고친 코드로 색인을 만드는 동안 씁니다. 색인을 만들다 실패해도 보드는 앞의 모델로 계산합니다.
    """
    kept = _pop_modules(package)
    try:
        yield
    finally:
        sys.modules.update(kept)
        importlib.invalidate_caches()


def _pop_modules(package: str) -> dict[str, ModuleType]:
    names = [name for name in sys.modules if name == package or name.startswith(f"{package}.")]
    return {name: sys.modules.pop(name) for name in names}


# =============================================================================
# 입력
# =============================================================================
def read_input(model: Uju, key: str) -> Any:
    """모델이 지금 쓰는 실행 입력입니다. 표 폴더는 문자열의 목록입니다."""
    if key == "policy_filepath":
        return model._get_policy_filepath()
    if key == "table_dirs":
        return [str(folder) for folder in model.table_dirs]
    return getattr(model, key)


def set_post_input(model: Uju, key: str, value: Any) -> None:
    """모델을 만든 뒤 정하는 입력(`inputs.POST_KEYS`)을 정합니다."""
    if key == "policy_filepath":
        # 계약 파일은 모델의 공개 이름이 아닙니다. `uju run` 도 이 메서드로 정합니다.
        model._set_policy_filepath(value)
    else:
        setattr(model, key, value)


def check_position(policy_filepath: str | None, policy_id: int, scenario_id: int) -> None:
    """계약 번호와 시나리오 번호가 범위 안인지 확인합니다. 범위 밖이면 `ValueError` 입니다.

    모델은 정수인지만 검사합니다. 음수는 numpy 의 음수 색인이 되어 마지막 계약이나 시나리오를 계산합니다. 계약 번호는
    계약 파일 안의 행 번호이므로 파일의 행 수와 비교합니다. 계약 파일을 읽을 수 없으면 비교하지 않습니다. 그 오류는
    모델이 냅니다.
    """
    if scenario_id < 0:
        raise ValueError(f"scenario_id is out of range: {scenario_id}. Choose a scenario number of 0 or more.")
    if policy_id < 0:
        raise ValueError(f"policy_id is out of range: {policy_id}. Choose a policy number of 0 or more.")
    if not policy_filepath:
        return
    try:
        rows = parquet_rows(policy_filepath)
    except (OSError, ValueError):
        return
    if policy_id >= rows:
        raise ValueError(
            f"policy_id is outside the {counted(rows, 'row')} of policy file {Path(policy_filepath).name}: "
            f"{policy_id}. Choose a policy number from 0 to {rows - 1}."
        )
