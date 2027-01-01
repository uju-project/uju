"""`apps/uju/tests` 의 테스트가 함께 쓰는 픽스처입니다."""

from __future__ import annotations

import importlib
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType

import pytest
from modelfolder import forget_package, write_package


@pytest.fixture(autouse=True)
def fresh_process(tmp_path_factory):
    """테스트가 프로세스에 남기는 상태를 없앱니다. 테스트는 끝난 뒤에 되돌리는 코드를 쓰지 않습니다.

    - 전역 옵션(`-q`, `-C`, `--model`), 읽은 설정 파일, 실행 축의 길이는 테스트를 시작할 때와 끝날 때 되돌립니다.
      끝날 때 되돌리지 않으면 같은 프로세스에서 이어 실행되는 다른 패키지의 테스트가 남은 `--model` 을 읽습니다.
    - `sys.path` 와, 테스트가 임시 폴더에서 import 한 모델 패키지는 끝날 때 되돌립니다. 다른 테스트가 같은 이름의
      패키지를 다른 폴더에서 import 할 수 있습니다.
    """
    _reset_process_state()
    path, modules = list(sys.path), set(sys.modules)
    yield
    _reset_process_state()
    sys.path[:] = path
    temporary = tmp_path_factory.getbasetemp()
    for name in [name for name in set(sys.modules) - modules if _is_inside(sys.modules[name], temporary)]:
        del sys.modules[name]


def _reset_process_state() -> None:
    from uju import axes, config, lanes
    from uju.cli import output

    output.set_verbosity(output.NORMAL)
    config.set_app_root(None)
    config.set_model_dir(None)
    axes.reset_axes()
    lanes.reset_lane_axis()


def _is_inside(module: ModuleType, folder: Path) -> bool:
    """모듈의 파일이 폴더 안에 있는지입니다. `__init__.py` 가 없는 패키지는 파일이 없어 패키지의 폴더를 봅니다."""
    places = [getattr(module, "__file__", None) or "", *getattr(module, "__path__", ())]
    return any(Path(place).is_relative_to(folder) for place in places)


@pytest.fixture(scope="module")
def build_dir(request) -> Path:
    """컴파일한 커널을 다시 쓰는 폴더입니다."""
    return Path(request.config.cache.mkdir("compiler_build"))


@pytest.fixture()
def edit_config(tmp_path):
    """설정 파일 `tmp_path/uju.toml` 의 내용을 바꾸는 함수입니다. 바꾼 뒤 다시 읽습니다."""
    from uju import config

    path = tmp_path / "uju.toml"
    config.set_config_path(path)

    def edit(text: str) -> None:
        path.write_text(text, encoding="utf-8")
        config.reload()

    return edit


@pytest.fixture()
def check_inputs(monkeypatch):
    """`uju -C <root> check` 에서 실행 입력만 점검하는 함수입니다. 종료 코드를 반환합니다.

    설정 파일의 서식과 모델은 통과한 것으로 합니다. 모델 패키지는 있어야 하지만 import 하지 않습니다.
    """
    from uju import modelload
    from uju.cli import config_cmd
    from uju.cli.check import model
    from uju.cli.main import main

    monkeypatch.setattr(config_cmd, "check", lambda: 0)
    monkeypatch.setattr(modelload, "load_model", lambda name, root=None: (None, None))
    monkeypatch.setattr(model, "check_model", lambda module, model_cls, inputs: 0)
    return lambda root, *options: main(["-C", str(root), "check", *options])


@pytest.fixture()
def run_job(tmp_path):
    """:func:`uju.run.job.assemble_job` 이 만드는 것과 같은 항목이 모두 있는 실행 입력을 만드는 함수입니다."""

    def make(**values):
        return {
            "valuation_year": 2026,
            "valuation_month": 1,
            "projection_months": 12,
            "num_scenarios": 1,
            "run_ids": [1],
            "table_dirs": [],
            "policy_dir": str(tmp_path),
            "out_dir": str(tmp_path / "out"),
            "axes": {},
            "params": {},
            "vars": [("out", 0)],
            **values,
        }

    return make


@pytest.fixture()
def load_package(tmp_path):
    """모델 패키지를 쓰고 import 하는 함수 ``load(package, model)`` 입니다. ``(모듈, Model)`` 을 반환합니다.

    ``model`` 은 :func:`modelfolder.write_package` 와 같습니다. 부를 때마다 새 폴더에 쓰므로, 같은 이름으로 다시 부르면
    새 소스를 import 합니다.
    """

    def load(package: str, model: str | Mapping[str, str]):
        root = Path(tempfile.mkdtemp(prefix="models-", dir=tmp_path))
        write_package(root, package, model)
        forget_package(package)
        sys.path.insert(0, str(root))
        importlib.invalidate_caches()
        module = importlib.import_module(package)
        return module, module.Model

    return load
