"""보드 테스트가 함께 쓰는 픽스처입니다."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from boards import PACKAGE, Board, WorkFolder

from uju import axes as uju_axes
from uju import config as uju_config
from uju import lanes as uju_lanes
from uju.cli import output as uju_output
from ujuboard import settings as board_settings


@pytest.fixture(autouse=True)
def fresh_process(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """임시 폴더에서 보드를 새로 시작한 프로세스와 같은 상태에서 테스트를 시작합니다.

    작업 폴더는 임시 폴더이고, 모델 사본과 기억한 값도 사용자 폴더가 아니라 임시 폴더에 둡니다. 모델을 import 하며 정한
    축과 시나리오 폭, 테스트 모델의 모듈은 테스트가 끝나면 되돌립니다.
    """
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(board_settings, "cache_root", lambda: tmp_path / ".cache")
    monkeypatch.setattr(board_settings, "state_root", lambda: tmp_path / ".state")
    uju_output.set_verbosity(uju_output.NORMAL)
    board_settings.set_app_dir(tmp_path)
    uju_axes.reset_axes()
    uju_lanes.reset_lane_axis()
    yield
    for name in [name for name in sys.modules if name.split(".")[0] == PACKAGE]:
        del sys.modules[name]
    uju_axes.reset_axes()
    uju_lanes.reset_lane_axis()
    uju_config.set_model_dir(None)
    board_settings.set_app_dir(None)


@pytest.fixture
def work(tmp_path: Path) -> WorkFolder:
    """모델, 표, `uju.toml` 이 있는 작업 폴더입니다."""
    folder = WorkFolder(tmp_path)
    folder.write_model()
    folder.write_table(1.0, 2.0, 3.0)
    folder.write_config('[run]\nprojection_months = 2\ntable_dirs = ["tables"]\n')
    return folder


@pytest.fixture
def board(work: WorkFolder) -> Board:
    """작업 폴더 `work` 의 모델을 연 보드입니다."""
    return work.open()
