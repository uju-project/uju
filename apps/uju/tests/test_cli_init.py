"""`uju init` 이 만든 프로젝트는 고치지 않아도 모델을 찾고, 점검하고, 계산할 수 있습니다."""

from __future__ import annotations

import datetime

import pytest

from uju import __version__, configfile, publish
from uju.cli import init_cmd, projectfiles
from uju.cli.main import main
from uju.modelload import import_model, load_model
from uju.modelpackage import STANDARD_MODEL_MODULE_FILES, detect_model_packages


def test_init_creates_the_standard_layout(tmp_path, capsys) -> None:
    root = tmp_path / "my-model"

    assert main(["init", str(root)]) == 0
    capsys.readouterr()

    assert (root / "uju.toml").is_file()
    assert (root / "pyproject.toml").is_file()
    assert (root / "README.md").is_file()
    # `uju.toml` 은 PC 마다, 실행마다 달라서 커밋하지 않습니다.
    assert "uju.toml" in (root / ".gitignore").read_text(encoding="utf-8").splitlines()
    # 첫 버전 `0.1` 의 릴리스 노트가 있어 바로 발행할 수 있습니다.
    assert publish.release_notes((root / "CHANGELOG.md").read_text(encoding="utf-8"), "0.1")
    # 패키지의 이름은 폴더의 이름으로 만듭니다(`my-model` 이면 `my_model`).
    assert (root / "my_model" / "__init__.py").is_file()
    assert (root / "my_model" / "records.py").is_file()
    assert (root / "my_model" / "enums.py").is_file()
    assert (root / "my_model" / "sizes.py").is_file()
    for name in ("tables", "scenarios", "policies"):
        assert (root / "data" / name).is_dir()


def test_scaffolded_project_carries_the_case_lint_exception(tmp_path, capsys) -> None:
    """`@case` 로 같은 이름의 정의를 여러 번 적으면 ruff 가 F811 을 냅니다. 새 프로젝트는 이 규칙을 끕니다.

    실수로 두 번 적은 정의는 `uju check` 가 찾습니다.
    """
    root = tmp_path / "my-model"
    main(["init", str(root)])
    capsys.readouterr()

    text = (root / "pyproject.toml").read_text(encoding="utf-8")
    assert "[tool.ruff.lint.per-file-ignores]" in text
    assert '"my_model/*.py" = ["F811"]' in text


def test_the_standard_files_are_standard_but_not_required(tmp_path, capsys) -> None:
    """`records.py`, `enums.py`, `sizes.py` 가 모두 없어도 명령이 실패하지 않습니다.

    `uju check` 는 없는 파일의 점검을 `[skip]` 으로 적고 종료 코드 0 입니다.
    """
    import pandas as pd

    root = tmp_path / "my-model"
    main(["init", str(root)])
    capsys.readouterr()
    assert STANDARD_MODEL_MODULE_FILES == ("records.py", "enums.py", "sizes.py")
    # 실행 입력이 빠지면 `run_inputs` 점검이 실패하므로 모두 적습니다.
    (root / "uju.toml").write_text(
        "[run]\nvaluation_year = 2026\nvaluation_month = 1\nprojection_months = 12\n"
        "table_dirs = ['data/tables']\npolicy_dir = 'data/policies'\nout_dir = 'out'\n\n"
        '[[run.vars]]\nname = "discount_factor"\ntime = 0\n',
        encoding="utf-8",
    )
    pd.DataFrame({"SEED": [1.0]}).to_parquet(root / "data" / "policies" / "pol.parquet", index=False)

    for name in STANDARD_MODEL_MODULE_FILES:
        (root / "my_model" / name).unlink()

    status = main(["-C", str(root), "check"])
    out = capsys.readouterr().out

    assert status == 0
    assert "[skip] records.py not found; the standard module file is my_model/records.py" in out
    assert "[skip] enums.py not found; the standard module file is my_model/enums.py" in out
    assert "[skip] sizes.py not found; the standard module file is my_model/sizes.py" in out
    assert "Traceback" not in out


def test_the_scaffold_guides_check_then_run(tmp_path, capsys) -> None:
    """새 프로젝트의 안내는 `check`, `inspect policy 0`, `run` 순서입니다.

    `uju run` 이 필요하면 빌드하므로 `build` 는 안내하지 않습니다.
    """
    root = tmp_path / "my-model"
    assert main(["init", str(root)]) == 0
    out = capsys.readouterr().out

    steps = [line.strip() for line in out.split("Next:", 1)[1].splitlines() if line.strip().startswith("uv run")]
    assert [step.split("#")[0].strip() for step in steps] == [
        "uv run uju check",
        "uv run uju inspect policy 0",
        "uv run uju run",
    ]

    readme = (root / "README.md").read_text(encoding="utf-8")
    block = readme.split("## Run", 1)[1].split("```", 2)[1]
    # 첫 줄은 언어 이름입니다
    commands = [line.split("#")[0].strip() for line in block.splitlines()[1:] if line.strip()]
    assert commands == ["uv run uju check", "uv run uju inspect policy 0", "uv run uju run"]
    assert "uju run --build-dir build/default" in readme


def test_the_scaffold_says_how_to_start_the_board(tmp_path, capsys) -> None:
    """README 의 보드 절에는 보드를 시작하는 명령만 있습니다.

    보드는 이 폴더에 아무것도 쓰지 않으므로 `.gitignore` 에도 없습니다.
    """
    root = tmp_path / "my-model"
    assert main(["init", str(root)]) == 0
    capsys.readouterr()

    readme = (root / "README.md").read_text(encoding="utf-8")
    block = readme.split("## Board", 1)[1].split("```", 2)[1]
    commands = [line.split("#")[0].strip() for line in block.splitlines()[1:] if line.strip()]
    assert commands[0] == "uv run ujuboard"
    assert all(command.startswith("uv run ujuboard") for command in commands)
    assert not any(word in readme for word in ("ujuboard config", "ujuboard build", "ujuboard.toml"))
    gitignore = (root / ".gitignore").read_text(encoding="utf-8")
    assert "ujuboard" not in gitignore


def test_an_expected_error_is_one_line_and_the_traceback_needs_verbose(tmp_path, capsys) -> None:
    """예상된 오류는 `[failed]` 한 줄과 종료 코드 1 이고, traceback 은 `-v` 에서만 출력합니다.

    새 프로젝트에는 기록 변수가 없어 `uju build` 가 `ValueError` 로 중단합니다.
    """
    root = tmp_path / "my-model"
    main(["init", str(root)])
    capsys.readouterr()

    status = main(["-C", str(root), "build"])
    captured = capsys.readouterr()
    verbose_status = main(["-C", str(root), "-v", "build"])
    verbose = capsys.readouterr()

    assert status == 1
    assert captured.err.startswith("[failed] There are no recorded variables to build")
    assert "Traceback" not in captured.err and "[failed]" not in captured.out
    assert verbose_status == 1
    assert (
        "Traceback (most recent call last)" in verbose.err
        and "[failed] There are no recorded variables to build" in verbose.err
    )


def test_a_model_contract_error_is_an_expected_error(tmp_path, capsys) -> None:
    """프레임워크의 이름(`policy`)을 다시 정의한 모델은 클래스를 만들지 못합니다. 이 오류도 traceback 없이 알립니다."""
    root = tmp_path / "my-model"
    main(["init", str(root)])
    (root / "my_model" / "__init__.py").write_text(
        "from uju import Uju\n\n\n"
        "class Model(Uju):\n    @property\n    def policy(self) -> float:\n        return 1.0\n",
        encoding="utf-8",
    )
    capsys.readouterr()

    status = main(["-C", str(root), "check"])
    captured = capsys.readouterr()

    assert status == 1
    assert "[failed] Cannot create model class 'Model'." in captured.err
    assert "Traceback" not in captured.err


def test_scaffolded_model_is_detected(tmp_path, capsys) -> None:
    """새 프로젝트의 모델 패키지를 바로 찾습니다."""
    root = tmp_path / "my-model"
    main(["init", str(root)])
    capsys.readouterr()

    assert detect_model_packages(root) == ["my_model"]


def test_scaffolded_model_is_already_sorted(tmp_path, monkeypatch, capsys) -> None:
    """새 프로젝트는 손대지 않아도 `uju format --check` 를 통과합니다."""
    root = tmp_path / "sorted-model"
    main(["init", str(root)])
    monkeypatch.chdir(root)
    capsys.readouterr()

    assert main(["format", "--check"]) == 0, capsys.readouterr().err


def test_scaffolded_model_imports_and_computes(tmp_path, capsys) -> None:
    """새 프로젝트의 예시 모델을 그대로 계산할 수 있습니다."""
    root = tmp_path / "my-model"
    main(["init", str(root)])
    capsys.readouterr()

    _module, model_cls = load_model("my_model", root=root)

    model = model_cls()
    assert model.interest_rate == 0.03
    assert model.discount_factor(0) == 1.0
    assert model.discount_factor(12) < model.discount_factor(0)


def test_init_does_not_overwrite_existing_files(tmp_path, capsys) -> None:
    """이미 있는 파일은 덮어쓰지 않습니다."""
    root = tmp_path / "my-model"
    root.mkdir()
    (root / "README.md").write_text("내가 쓴 것\n", encoding="utf-8")

    assert main(["init", str(root)]) == 0
    out = capsys.readouterr().out

    assert (root / "README.md").read_text(encoding="utf-8") == "내가 쓴 것\n"
    assert "already exists, left as it is" in out


def test_config_init_leaves_the_model_alone(tmp_path, capsys) -> None:
    """`uju config init` 은 설정 파일만 만듭니다."""
    root = tmp_path / "my-model"
    main(["init", str(root)])
    capsys.readouterr()
    (root / "uju.toml").write_text("# 손으로 고친 것\n", encoding="utf-8")

    assert main(["-C", str(root), "config", "init", "--force"]) == 0
    capsys.readouterr()

    # 설정은 템플릿으로 다시 쓰고, 이전 파일은 백업에 남깁니다.
    assert "build/default" in (root / "uju.toml").read_text(encoding="utf-8")
    assert list(root.glob("uju-*.toml"))
    # 모델 코드는 그대로입니다.
    assert (root / "my_model" / "__init__.py").is_file()


def test_config_init_force_names_the_backup_and_the_way_back(tmp_path, capsys) -> None:
    """`config init --force` 는 백업의 이름과, 이전 값으로 돌아가는 순서(백업을 되돌린 뒤 `migrate`)를 안내합니다."""
    root = tmp_path / "my-model"
    main(["init", str(root)])
    capsys.readouterr()
    config_file = root / "uju.toml"
    config_file.write_text("[run]\nnum_scenarios = 4\n", encoding="utf-8")

    assert main(["-C", str(root), "config", "init", "--force"]) == 0
    out = capsys.readouterr().out
    (backup,) = root.glob("uju-*.toml")
    assert backup.name in out
    assert "restore" in out and "config migrate" in out

    # 안내대로 백업을 되돌리고 `migrate` 하면 이전 값이 있습니다.
    backup.replace(config_file)
    assert main(["-C", str(root), "config", "migrate"]) == 0
    assert "num_scenarios = 4" in config_file.read_text(encoding="utf-8")


def test_two_config_init_force_in_one_second_keep_the_first_backup(tmp_path, capsys, monkeypatch) -> None:
    """같은 초에 `config init --force` 를 두 번 실행해도 첫 백업이 남습니다. 백업의 이름은 초 단위 시각입니다."""
    fixed = datetime.datetime(2026, 11, 6, 10, 37, 50, tzinfo=datetime.UTC)

    class _FrozenDatetime(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return fixed

    monkeypatch.setattr(configfile.datetime, "datetime", _FrozenDatetime)
    root = tmp_path / "my-model"
    main(["init", str(root)])
    capsys.readouterr()
    config_file = root / "uju.toml"
    config_file.write_text("[run]\nnum_scenarios = 4\n", encoding="utf-8")

    assert main(["-C", str(root), "config", "init", "--force"]) == 0
    first_out = capsys.readouterr().out
    assert main(["-C", str(root), "config", "init", "--force"]) == 0
    second_out = capsys.readouterr().out

    first, second = root / "uju-20261106-103750.toml", root / "uju-20261106-103750-1.toml"
    assert "num_scenarios = 4" in first.read_text(encoding="utf-8")
    assert first.name in first_out
    assert second.is_file() and second.name in second_out
    assert {path.name for path in root.glob("uju-*.toml")} == {first.name, second.name}


def test_a_first_config_init_does_not_point_at_migrate(tmp_path, capsys) -> None:
    """이전 파일이 없으면 `migrate` 를 안내하지 않습니다."""
    root = tmp_path / "fresh"
    root.mkdir()

    assert main(["-C", str(root), "config", "init"]) == 0

    assert "migrate" not in capsys.readouterr().out


def test_config_init_refuses_to_clobber_without_force(tmp_path, capsys) -> None:
    """`--force` 가 없으면 설정 파일을 덮어쓰지 않습니다."""
    root = tmp_path / "my-model"
    main(["init", str(root)])
    capsys.readouterr()
    (root / "uju.toml").write_text("# 손으로 고친 것\n", encoding="utf-8")

    assert main(["-C", str(root), "config", "init"]) == 1

    assert (root / "uju.toml").read_text(encoding="utf-8") == "# 손으로 고친 것\n"
    assert "config migrate" in capsys.readouterr().err


@pytest.mark.parametrize("folder", ["9model", "my model!", "class", "uju", "변액 모델", "model_변액"])
def test_unusable_folder_names_stop_early(tmp_path, folder, capsys) -> None:
    """모델 패키지의 이름으로 쓸 수 없는 폴더에서는 아무것도 만들지 않고 중단합니다."""
    assert main(["init", str(tmp_path / folder)]) == 1

    assert "cannot become a model package name" in capsys.readouterr().err
    assert not (tmp_path / folder).exists(), "중단한 init 이 폴더를 남겼습니다"


@pytest.mark.parametrize(
    ("folder", "reason"),
    [
        ("class", "'class' is a Python keyword and cannot be imported"),
        ("uju", "A module named 'uju' already exists: the uju framework package"),
        ("pandas", "A module named 'pandas' already exists: installed module "),
        ("numpy", "A module named 'numpy' already exists: installed module "),
        ("json", "A module named 'json' already exists: installed module "),
    ],
    ids=["keyword", "framework", "pandas", "numpy", "stdlib"],
)
def test_a_reserved_or_importable_name_says_why(tmp_path, folder, reason, capsys) -> None:
    """예약어와 이미 import 할 수 있는 모듈의 이름은 거절하고 이유를 적습니다."""
    assert main(["init", str(tmp_path / folder)]) == 1

    err = capsys.readouterr().err
    assert "cannot become a model package name" in err and reason in err
    assert "starts with a letter" not in err
    assert not (tmp_path / folder).exists()


@pytest.mark.parametrize("folder", ["data", "build", "out", "Build"])
def test_a_layout_folder_name_says_why(tmp_path, folder, capsys) -> None:
    """입력과 출력 폴더의 이름은 모델 패키지에 쓸 수 없습니다.

    모델의 코드가 `data/` 나 `build/` 와 같은 폴더에 들어갑니다.
    """
    assert main(["init", str(tmp_path / folder)]) == 1

    err = capsys.readouterr().err
    assert "cannot become a model package name" in err
    assert f"'{folder.lower()}' is the name of a project input or output folder (data/, build/, out/)" in err
    assert not (tmp_path / folder).exists()


def test_the_layout_folders_are_the_ignored_folders() -> None:
    """거절하는 이름은 `.gitignore` 가 빼는 프로젝트 루트 폴더와 같습니다."""
    lines = projectfiles.template("gitignore").template.splitlines()
    ignored = {line.rstrip("/") for line in lines if line.endswith("/") and "." not in line}
    assert set(init_cmd.LAYOUT_FOLDERS) == ignored - {"__pycache__"}


def test_the_project_own_package_does_not_count_as_an_existing_module(tmp_path, monkeypatch) -> None:
    """같은 폴더에서 `uju init` 을 다시 실행할 때 그 폴더 안의 모델 패키지는 이미 있는 모듈로 세지 않습니다."""
    root = tmp_path / "again-model"
    assert main(["init", str(root)]) == 0
    monkeypatch.syspath_prepend(str(root))  # `python -m uju` 처럼 작업 폴더가 sys.path 에 있는 경우

    assert init_cmd.package_name_for(root) == "again_model"


def test_package_name_is_derived_from_the_folder(tmp_path) -> None:
    assert init_cmd.package_name_for(tmp_path / "my-model") == "my_model"
    assert init_cmd.package_name_for(tmp_path / "Retirement.Model") == "retirement_model"


def test_the_pyproject_pins_the_uju_that_ran_init_and_its_working_tree(tmp_path) -> None:
    """`pyproject.toml` 에는 `uju init` 을 실행한 uju 를 적습니다.

    편집 가능 설치이면 그 경로를 `[tool.uv.sources]` 에 적습니다.
    """
    root = tmp_path / "pin-model"
    assert main(["init", str(root)]) == 0
    text = (root / "pyproject.toml").read_text(encoding="utf-8")
    version, path = projectfiles.installed_distribution("uju")
    assert version and f'"uju>={version}",' in text
    if path is not None:  # 이 저장소의 uju 는 편집 가능 설치입니다
        assert "[tool.uv.sources]" in text
        assert f"uju = {{ path = '{path.as_posix()}', editable = true }}" in text
    else:
        assert "[tool.uv.sources]" not in text


def test_a_model_that_calls_a_missing_uju_name_names_the_running_uju_and_both_directions(tmp_path) -> None:
    """모델이 이 uju 에 없는 이름을 쓰면 `[failed]` 에 uju 의 버전과 경로, 그리고 할 수 있는 일 둘을 적습니다."""
    package = tmp_path / "newer_model"
    package.mkdir()
    (package / "__init__.py").write_text("from uju import NoSuchNameYet\n", encoding="utf-8")
    with pytest.raises(SystemExit) as caught:
        import_model("newer_model", tmp_path)
    message = str(caught.value)
    assert message.startswith("Cannot import model package 'newer_model': cannot import name 'NoSuchNameYet'")
    assert f"Running uju: {__version__} (" in message
    assert "The model and this uju are different versions" in message
    assert (
        "If the model is for a newer uju, raise this project's uju to that version (`uv sync`, then `uv run uju --version`)"
        in message
    )
    # 모델과 uju 가운데 어느 쪽이 새로운지는 이 오류로 알 수 없으므로 둘 다 안내합니다.
    assert "If the model is for an older uju, change the model code to this uju's API, or" in message
    assert "is newer" not in message
