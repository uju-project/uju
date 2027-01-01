from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from uju import ModelSpec, modelload
from uju import config as uju_config
from uju.build import builder as build_module
from uju.build import vars as build_vars
from uju.cli import main as cli_module
from uju.cli import output as cli_output


@pytest.fixture()
def write_config(tmp_path, edit_config):
    """모델 패키지 `mymodel` 이 있는 임시 작업 폴더에 `uju.toml` 을 쓰는 함수입니다."""
    package = tmp_path / "mymodel"
    package.mkdir()
    (package / "__init__.py").write_text("class Model:\n    pass\n", encoding="utf-8")
    return edit_config


class _Build:
    """모델의 import 와 빌드를 대신하고, 마지막 빌드가 받은 인자를 `received` 에 둡니다."""

    def __init__(self, monkeypatch) -> None:
        self.received = SimpleNamespace()
        #: 가짜 모델 클래스의 속성입니다. 빌드가 `uju_spec` 을 모델 클래스에서 읽습니다.
        self.model_attributes: dict[str, object] = {}
        monkeypatch.setattr(modelload, "load_model", self._load_model)
        monkeypatch.setattr(build_module, "run", self._run)
        monkeypatch.setattr(build_vars, "configured_vars", self._configured_vars)

    def _load_model(self, name: str, root=None):
        return SimpleNamespace(__name__=name), type("Model", (), self.model_attributes)

    def _run(self, module, model, build_dir, *, outputs, products=(), vars_source="") -> None:
        self.received = SimpleNamespace(
            model=module.__name__,
            build_dir=Path(build_dir),
            outputs=outputs,
            products=products,
            vars_source=vars_source,
        )

    @staticmethod
    def _configured_vars(override=None, *, required):
        return [build_vars.OutputSpec(override or "CONFIG")]


@pytest.fixture()
def build(monkeypatch) -> _Build:
    return _Build(monkeypatch)


# =============================================================================
# uju build
# =============================================================================
BUILD_CONFIG = '[build]\ndir = "data/model"\n'


def test_build_reads_the_folder_from_the_config(write_config, tmp_path, build) -> None:
    """설정의 상대 경로는 작업 폴더 기준입니다."""
    write_config(BUILD_CONFIG)

    cli_module.main(["build"])

    assert build.received.build_dir == tmp_path / "data" / "model"
    assert build.received.model == "mymodel"
    assert build.received.products == ()


def test_the_build_folder_argument_overrides_the_config(write_config, build) -> None:
    """위치 인자의 상대 경로는 실행 위치 기준입니다."""
    write_config(BUILD_CONFIG)

    cli_module.main(["build", "out/build"])

    assert build.received.build_dir == Path("out/build").resolve()
    assert build.received.model == "mymodel"


def test_the_products_option_overrides_the_config(write_config, build) -> None:
    """상품을 선언한 모델만 상품을 고를 수 있습니다(`uju.cli.gate.require_products`)."""
    write_config(BUILD_CONFIG + 'products = ["term_life", "variable_life"]\n')
    build.model_attributes["uju_spec"] = ModelSpec(products=("TERM_LIFE", "VARIABLE_LIFE", "SAVINGS_LIFE"))

    cli_module.main(["build"])
    assert build.received.products == ("term_life", "variable_life")

    cli_module.main(["build", "--products", "savings_life"])
    assert build.received.products == ("savings_life",)


def test_build_passes_the_recorded_variables_and_where_they_came_from(write_config, build) -> None:
    """기록 변수는 `--vars`, 없으면 `[[run.vars]]` 입니다. 빌드에는 이름만 넘깁니다. 시점은 실행 입력입니다.

    이름이 틀리면 오류에 `--vars` 인지 `uju.toml` 인지 적습니다.
    """
    write_config(BUILD_CONFIG)

    cli_module.main(["build", "--vars", "CASH"])
    assert build.received.outputs == ["CASH"]
    assert build.received.vars_source == build_vars.VARS_FROM_CLI

    cli_module.main(["build"])
    assert build.received.outputs == ["CONFIG"]
    assert build.received.vars_source == build_vars.VARS_FROM_CONFIG


def test_build_without_a_folder_says_how_to_set_it(write_config, build, capsys) -> None:
    write_config("")

    assert cli_module.main(["build"]) == 1

    message = capsys.readouterr().err
    assert message.startswith("[failed] ") and "build folder" in message


# =============================================================================
# 다른 명령
# =============================================================================
def _fake_model_loader(calls: dict[str, object]):
    def fake_load_model(name: str, root=None):
        # `check` 는 `[model] path` 우선순위를 따르므로 패키지의 부모(`root`)를 함께 줍니다.
        calls["model"] = name
        return SimpleNamespace(), type("Model", (), {})

    return fake_load_model


def test_format_needs_no_positional_arguments(write_config, monkeypatch) -> None:
    """`uju format` 은 위치 인자를 받지 않고 `uju.toml` 을 읽지 않습니다."""
    calls: dict[str, object] = {}
    write_config("")
    monkeypatch.setattr(modelload, "import_model", _fake_model_loader(calls))

    def fake_sort(module, model, *, check: bool) -> int:
        calls["ran"] = ("format", check)
        return 0

    monkeypatch.setattr("uju.cli.format_cmd.sort_model", fake_sort)

    assert cli_module.main(["format"]) == 0
    assert calls == {"model": "mymodel", "ran": ("format", False)}

    calls.clear()
    assert cli_module.main(["format", "--check"]) == 0
    assert calls == {"model": "mymodel", "ran": ("format", True)}


def test_check_looks_at_the_config_before_the_model(write_config, monkeypatch) -> None:
    """`uju check` 는 설정에 틀린 항목이 있어도 모델까지 점검합니다. 한 번에 모두 고칠 수 있습니다."""
    order: list[str] = []
    calls: dict[str, object] = {}
    write_config("")
    monkeypatch.setattr(modelload, "load_model", _fake_model_loader(calls))

    def fake_config_check() -> int:
        order.append("config")
        cli_output.error("설정에 틀린 항목이 있습니다")
        return 1

    def fake_model_check(module, model, inputs) -> int:
        order.append("model")
        return 0

    monkeypatch.setattr("uju.cli.config_cmd.check", fake_config_check)
    monkeypatch.setattr("uju.cli.check.model.check_model", fake_model_check)

    # 설정이 어긋났으므로 모델이 멀쩡해도 종료 코드는 0이 아닙니다.
    assert cli_module.main(["check"]) == 1
    assert order == ["config", "model"]
    assert calls["model"] == "mymodel"


@pytest.mark.parametrize("command", ["format", "check"])
def test_model_only_commands_reject_missing_model(write_config, tmp_path, command, capsys) -> None:
    """모델 패키지가 없으면 `--model` 을 안내하고 중단합니다."""
    write_config("")
    (tmp_path / "mymodel" / "__init__.py").unlink()
    (tmp_path / "mymodel").rmdir()

    assert cli_module.main([command]) == 1

    message = capsys.readouterr().err
    assert "package that exports Model" in message and "--model" in message
    assert f"uju {command}" in message


def test_uju_run_takes_the_build_folder_it_is_given(write_config, tmp_path, monkeypatch) -> None:
    """`uju run --build-dir` 은 그 폴더를 실행합니다. 상대 경로는 실행 위치 기준입니다."""
    folders: list[Path] = []
    write_config('[[run.vars]]\nname = "CASH"\ntime = 0\n')
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("uju.cli.run_cmd.run_build", lambda build_dir, **options: folders.append(build_dir) or 0)

    assert cli_module.main(["run", "--build-dir", "data/model"]) == 0
    assert folders == [(tmp_path / "data" / "model").resolve()]


def test_uju_run_without_a_model_says_what_to_give(write_config, tmp_path, capsys) -> None:
    """실행할 모델을 찾지 못하면 정할 수 있는 방법 넷을 적고 종료 코드 1 입니다."""
    write_config("")
    (tmp_path / "mymodel" / "__init__.py").unlink()
    (tmp_path / "mymodel").rmdir()

    assert cli_module.main(["run"]) == 1

    message = capsys.readouterr().err
    assert message.startswith("[failed] ")
    assert "uju run --model MODEL_DIR" in message and "[model] path" in message and "--build-dir BUILD_DIR" in message
    assert "directly under the work folder" in message


def test_uju_run_finds_the_work_folder_model_before_it_asks_for_the_vars(write_config, capsys) -> None:
    """작업 폴더의 모델 패키지를 찾으면 그다음에 없는 것은 기록 변수입니다. `[failed]` 와 종료 코드 1 입니다."""
    write_config("")

    assert cli_module.main(["run"]) == 1
    err = capsys.readouterr().err
    assert "[failed]" in err and "recorded variables" in err and "Traceback" not in err


def test_ujuboard_opens_the_model_uju_run_would_open(write_config, tmp_path) -> None:
    """보드는 `uju run` 과 같은 순서로 모델 폴더를 정합니다. 두 명령이 같은 모델을 읽어야 합니다."""
    from ujuboard.runtime.snapshot import resolve_model_folder

    write_config("[run]\nvaluation_year = 2025\n")
    assert resolve_model_folder() == tmp_path.resolve()

    published = tmp_path / "published" / "1.4.1"
    published.mkdir(parents=True)
    write_config('[model]\npath = "published/1.4.1"\n')
    assert resolve_model_folder() == published.resolve()

    given = tmp_path / "other"
    given.mkdir()
    uju_config.set_model_dir(given)
    assert resolve_model_folder() == given.resolve()
