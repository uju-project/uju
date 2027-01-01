"""작업 폴더와, 보드가 이 PC 에 파일을 쓰는 폴더입니다.

보드에는 설정 파일이 따로 없습니다. 열 모델과 실행 입력은 `uju run` 과 같이 작업 폴더의 `uju.toml` 에서 읽습니다. 보드는
작업 폴더와 모델 폴더에 파일을 쓰지 않습니다.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from uju import config as uju_config

from .errors import BoardError


def set_app_dir(folder: Path | str | None) -> None:
    """작업 폴더를 정합니다(`-C`). `None` 이면 지금 폴더에서 위로 올라가며 `uju.toml` 을 찾습니다."""
    if folder is None:
        uju_config.set_config_path(None)
        return
    target = Path(folder).expanduser().resolve()
    if not target.is_dir():
        raise BoardError(f"Folder not found: {target}")
    uju_config.set_config_path(target / uju_config.CONFIG_FILENAME)


def work_dir() -> Path:
    """작업 폴더입니다. `uju.toml` 이 없어도 됩니다."""
    return uju_config.app_root().resolve()


def cache_root() -> Path:
    """모델 사본을 두는 폴더입니다. 지워도 다시 만듭니다."""
    if sys.platform == "win32":
        return _local_app_data() / "ujuboard" / "Cache"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "ujuboard"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "ujuboard"


def state_root() -> Path:
    """사용자가 입력한 값을 두는 폴더입니다. 실행 탭에서 고친 값과 고친 표가 있습니다."""
    if sys.platform == "win32":
        return _local_app_data() / "ujuboard" / "State"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "ujuboard"
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "ujuboard"


def _local_app_data() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
