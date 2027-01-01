"""진단 명령(`uju inspect`)이 `uju.toml` 의 설정을 쓰고, 특정 모델의 이름을 알지 못하는지 확인합니다."""

from __future__ import annotations

import pytest

from uju import __version__ as UJU_VERSION
from uju import config as uju_config
from uju.build import cache as buildcache
from uju.cli.main import main

#: 빈 `main.py` 입니다. 부모(`runner_script`)는 파일이 있는지와 BUILD_INFO 만 봅니다.
STUB_MAIN = f"BUILD_INFO = {{'uju_version': {UJU_VERSION!r}, 'uju_source': {buildcache.uju_source_digest()!r}}}\n"


@pytest.fixture()
def app_root(tmp_path):
    """빌드 폴더와 실행 입력이 있는 작업 폴더입니다."""
    (tmp_path / "uju.toml").write_text(
        '[build]\ndir = "build/default"\n\n[run]\nvaluation_year = 2026\nvaluation_month = 2\nprojection_months = 12\n',
        encoding="utf-8",
    )
    uju_config.set_app_root(tmp_path)
    return tmp_path


# =============================================================================
# 설정 파일이 없을 때
# =============================================================================
@pytest.mark.parametrize("command", ["run"])
def test_run_input_commands_say_where_they_looked_when_there_is_no_config(app_root, command, capsys) -> None:
    """`uju.toml` 이 없으면 빌드 폴더를 지정하라는 안내보다 찾은 경로를 먼저 적습니다."""
    (app_root / "uju.toml").unlink()
    uju_config.reload()

    assert main([command]) == 1

    message = capsys.readouterr().err
    assert message.startswith("[failed] ")
    assert str(app_root / "uju.toml") in message
    assert "-C" in message
    assert "build folder" not in message


# =============================================================================
# 특정 모델을 알지 않습니다
# =============================================================================


def test_diagnostics_are_reachable_from_the_cli() -> None:
    """도움말에 진단 명령이 있습니다."""
    import contextlib
    import io

    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer), pytest.raises(SystemExit):
        main(["--help"])

    text = buffer.getvalue()
    assert "inspect" in text
