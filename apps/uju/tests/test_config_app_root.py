"""작업 폴더를 찾는 방법과, 상대 경로의 기준 폴더를 확인합니다.

작업 폴더는 ``uju.toml`` 이 있는 폴더이고, 명령을 실행한 폴더에서 위로 올라가며 찾습니다. 설정에 적은 경로는 작업 폴더가
기준이고, 명령의 인자로 준 경로는 실행한 폴더가 기준입니다.
"""

from __future__ import annotations

import pytest

from uju import config as uju_config


# =============================================================================
# 작업 폴더 탐색
# =============================================================================
def test_find_app_root_walks_up_to_config_file(tmp_path) -> None:
    """하위 폴더에서 실행하면 위로 올라가며 `uju.toml` 을 찾습니다."""
    (tmp_path / "uju.toml").write_text("", encoding="utf-8")
    nested = tmp_path / "src" / "mymodel"
    nested.mkdir(parents=True)

    assert uju_config.find_app_root(nested) == tmp_path


def test_find_app_root_stops_at_nearest_config_file(tmp_path) -> None:
    """설정 파일이 여럿이면 가장 가까운 것을 씁니다."""
    (tmp_path / "uju.toml").write_text("", encoding="utf-8")
    inner = tmp_path / "model"
    inner.mkdir()
    (inner / "uju.toml").write_text("", encoding="utf-8")

    assert uju_config.find_app_root(inner) == inner


def test_find_app_root_falls_back_to_working_dir(tmp_path) -> None:
    """설정 파일이 없으면 실행한 폴더가 작업 폴더입니다. `uju init` 이 그 폴더에 설정 파일을 만듭니다."""
    nested = tmp_path / "a" / "b"
    nested.mkdir(parents=True)

    assert uju_config.find_app_root(nested) == nested


def test_set_app_root_points_config_at_that_folder(tmp_path) -> None:
    """`uju -C <폴더>` 는 그 폴더의 `uju.toml` 을 씁니다."""
    (tmp_path / "uju.toml").write_text('[build]\ndir = "data/model"\n', encoding="utf-8")

    uju_config.set_app_root(tmp_path)

    assert uju_config.config_path() == tmp_path / "uju.toml"
    assert uju_config.app_root() == tmp_path
    assert uju_config.get_settings().build_dir == "data/model"


def test_set_app_root_rejects_missing_folder(tmp_path) -> None:
    with pytest.raises(SystemExit):
        uju_config.set_app_root(tmp_path / "없는폴더")


# =============================================================================
# 상대 경로의 기준
# =============================================================================
def test_resolve_path_is_relative_to_app_root(tmp_path) -> None:
    """설정에 적은 상대 경로는 작업 폴더가 기준입니다."""
    (tmp_path / "uju.toml").write_text("", encoding="utf-8")
    uju_config.set_app_root(tmp_path)

    assert uju_config.resolve_path("data/tables") == tmp_path / "data" / "tables"


def test_resolve_path_keeps_absolute_values(tmp_path) -> None:
    (tmp_path / "uju.toml").write_text("", encoding="utf-8")
    uju_config.set_app_root(tmp_path)
    absolute = (tmp_path / "elsewhere").resolve()

    assert uju_config.resolve_path(absolute) == absolute


def test_cd_and_dash_c_resolve_build_dir_identically(tmp_path, monkeypatch) -> None:
    """작업 폴더 안에서 실행할 때와 `-C` 로 지정할 때가 같습니다."""
    app = tmp_path / "model"
    app.mkdir()
    (app / "uju.toml").write_text('[build]\ndir = "data/models/test1"\n', encoding="utf-8")
    expected = app / "data" / "models" / "test1"

    # 작업 폴더 안에서 실행합니다.
    monkeypatch.chdir(app)
    uju_config.set_config_path(None)
    from_cd = uju_config.resolve_build_dir(None, "build")

    # 바깥 폴더에서 `-C` 로 지정합니다.
    monkeypatch.chdir(tmp_path)
    uju_config.set_app_root(app)
    from_dash_c = uju_config.resolve_build_dir(None, "build")

    assert from_cd == from_dash_c == expected


def test_positional_argument_stays_relative_to_working_dir(tmp_path, monkeypatch) -> None:
    """명령의 인자로 준 경로는 실행한 폴더가 기준입니다."""
    app = tmp_path / "model"
    app.mkdir()
    (app / "uju.toml").write_text('[build]\ndir = "data/models/test1"\n', encoding="utf-8")
    uju_config.set_app_root(app)
    monkeypatch.chdir(tmp_path)

    resolved = uju_config.resolve_build_dir("out/build", "build")

    assert resolved == tmp_path / "out" / "build"


def test_a_missing_build_dir_names_the_config_entry_without_suggesting_init(tmp_path, monkeypatch) -> None:
    """`uju.toml` 에 `[build] dir` 만 없으면 그 항목을 적습니다.

    `uju init` 은 있는 설정을 고치지 않으므로 권하지 않습니다.
    """
    app = tmp_path / "work"
    app.mkdir()
    (app / "uju.toml").write_text("[build]\nproducts = ['ul']\n", encoding="utf-8")
    uju_config.set_app_root(app)
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit) as caught:
        uju_config.resolve_build_dir(None, "build")
    message = str(caught.value)
    assert message.startswith("Specify the build folder path for `uju build`.")
    assert f"write it under [build] dir in {app / 'uju.toml'}" in message
    assert "uju init" not in message


def test_without_a_config_file_the_missing_build_dir_points_at_init(tmp_path, monkeypatch) -> None:
    """설정 파일이 없을 때만 `uju init` 을 권합니다. 새로 만든 설정에는 `[build] dir` 이 있습니다."""
    uju_config.set_app_root(tmp_path)
    monkeypatch.chdir(tmp_path)

    with pytest.raises(SystemExit) as caught:
        uju_config.resolve_build_dir(None, "build")
    assert "There is no config file. `uv run uju init`" in str(caught.value)
