"""작업 폴더에서 모델 패키지를 찾고 import 하는지 확인합니다.

작업 폴더 바로 아래에서 `Model` 을 공개하는 패키지가 정확히 하나여야 합니다. 패키지의 이름을 설정이나 옵션으로 정하는
방법은 없습니다.
"""

from __future__ import annotations

import sys

import pytest

from uju import config as uju_config
from uju.cli.target import resolve_package_dir
from uju.modelload import load_model
from uju.modelpackage import detect_model_packages

MODEL_SOURCE = "class Model:\n    pass\n"


@pytest.fixture()
def app_root(tmp_path):
    """`uju.toml` 만 있는 작업 폴더입니다."""
    (tmp_path / "uju.toml").write_text("", encoding="utf-8")
    uju_config.set_app_root(tmp_path)
    return tmp_path


def _package(parent, name: str, body: str = MODEL_SOURCE):
    folder = parent / name
    folder.mkdir(parents=True)
    (folder / "__init__.py").write_text(body, encoding="utf-8")
    return folder


# =============================================================================
# 찾는 규칙
# =============================================================================
def test_detects_package_directly_under_app_root(app_root) -> None:
    _package(app_root, "mymodel")

    assert detect_model_packages(app_root) == ["mymodel"]


def test_src_layout_is_not_a_layout(app_root) -> None:
    """`src/` 는 찾지 않습니다. 모델 프로젝트는 wheel 로 만들지 않으므로 `src/` 배치가 필요 없습니다."""
    _package(app_root / "src", "mymodel")

    assert detect_model_packages(app_root) == []


def test_ignores_packages_without_model(app_root) -> None:
    """`Model` 을 공개하지 않는 패키지는 모델 패키지가 아닙니다."""
    _package(app_root, "helpers", body="VALUE = 1\n")

    assert detect_model_packages(app_root) == []


@pytest.mark.parametrize(
    "body",
    [
        "class Model:\n    pass\n",  # 클래스 정의
        "from .core import Model\n",  # 다시 내보낸 이름
        "from .core import Engine as Model\n",  # 별칭
        "from . import core\nModel = core.Engine\n",  # 대입
    ],
    ids=["정의", "재export", "별칭", "대입"],
)
def test_recognises_every_way_of_exposing_model(app_root, body) -> None:
    _package(app_root, "mymodel", body=body)

    assert detect_model_packages(app_root) == ["mymodel"]


def test_does_not_import_the_package(app_root) -> None:
    """소스를 파싱해서 찾으므로 패키지를 import 하지 않습니다."""
    _package(
        app_root,
        "mymodel",
        body="raise RuntimeError('import 되면 안 됩니다')\n\n\nclass Model:\n    pass\n",
    )

    assert detect_model_packages(app_root) == ["mymodel"]


def test_broken_source_is_skipped_not_raised(app_root) -> None:
    _package(app_root, "broken", body="def (\n")
    _package(app_root, "mymodel")

    assert detect_model_packages(app_root) == ["mymodel"]


# =============================================================================
# CLI 의 모델 찾기
# =============================================================================
def test_detection_names_what_it_picked(app_root, capsys) -> None:
    _package(app_root, "detected")

    assert resolve_package_dir(None, "build").name == "detected"
    # 찾은 패키지의 이름을 출력합니다.
    assert "Model package: detected" in capsys.readouterr().out


def test_config_cannot_name_the_model(app_root, capsys) -> None:
    """`[model] package` 는 설정 항목이 아니므로 적어도 쓰지 않습니다."""
    _package(app_root, "detected")
    (app_root / "uju.toml").write_text('[model]\npackage = "configured"\n', encoding="utf-8")
    uju_config.reload()

    assert resolve_package_dir(None, "build").name == "detected"


def test_no_candidate_says_what_the_contract_is(app_root) -> None:
    with pytest.raises(SystemExit) as excinfo:
        resolve_package_dir(None, "check")

    message = str(excinfo.value)
    assert "uju check" in message
    assert "directly contains the model package" in message


def test_multiple_candidates_list_them_instead_of_guessing(app_root) -> None:
    _package(app_root, "alpha")
    _package(app_root, "beta")

    with pytest.raises(SystemExit) as excinfo:
        resolve_package_dir(None, "build")

    message = str(excinfo.value)
    assert "alpha" in message and "beta" in message


# =============================================================================
# 모델의 import
# =============================================================================
def test_load_model_puts_the_app_root_on_the_import_path(app_root) -> None:
    """모델 프로젝트는 설치하지 않으므로, 찾은 패키지의 폴더를 `sys.path` 에 넣고 import 합니다."""
    _package(app_root, "loadable", body="class Model:\n    VALUE = 7\n")

    module, model_cls = load_model("loadable")

    assert module.__name__ == "loadable"
    assert model_cls.VALUE == 7
    assert str(app_root) in sys.path
