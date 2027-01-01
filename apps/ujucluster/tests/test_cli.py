"""`ujucluster` 명령의 모양, 설정 명령, 서비스로 실행하는 명령을 확인합니다.

조정자에 요청하는 명령은 `test_cli_client.py` 입니다.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from pathlib import Path

import pytest
from clirules import commands, surface, violations
from snapshotfile import assert_snapshot

from uju import console
from ujucluster import settings
from ujucluster.agent import keys, node
from ujucluster.cli import jobs_cmd
from ujucluster.cli.main import build_parser, main
from ujucluster.coordinator.store import Store
from ujucluster.settings import CONFIG_NAME

SNAPSHOT = Path(__file__).parent / "snapshots" / "cli_surface.txt"


def write_config(folder: Path, text: str) -> Path:
    path = folder / CONFIG_NAME
    path.write_text(f"format_version = 1\n{text}", encoding="utf-8")
    return path


# =============================================================================
# 명령의 모양과 전역 옵션
# =============================================================================


def test_the_commands_follow_the_rules() -> None:
    assert violations(build_parser()) == []


def test_the_commands_match_the_snapshot() -> None:
    assert_snapshot(SNAPSHOT, surface(build_parser()))


def test_the_config_folder_has_its_own_name() -> None:
    """`-C` 는 `ujucluster.toml` 의 폴더입니다. `uju.toml` 의 폴더인 `submit WORK_DIR` 과 다른 이름을 씁니다."""
    for command in commands(build_parser()):
        [directory] = [action for action in command._actions if "-C" in action.option_strings]
        assert directory.metavar == "APP_DIR"


def test_the_version_is_printed_after_the_console_is_configured(monkeypatch, capsys) -> None:
    printed_before: list[str] = []
    monkeypatch.setattr(console, "configure_console", lambda: printed_before.append(capsys.readouterr().out))
    with pytest.raises(SystemExit) as stopped:
        main(["--version"])
    assert stopped.value.code == 0
    assert printed_before == [""]
    assert capsys.readouterr().out.startswith("ujucluster ")


def test_quiet_and_verbose_together_are_a_usage_error() -> None:
    with pytest.raises(SystemExit) as stopped:
        main(["-q", "nodes", "-v"])
    assert stopped.value.code == 2


def test_the_description_of_a_command_shows_a_percent_sign(capsys) -> None:
    """argparse 는 `help` 의 `%%` 를 `%` 로 바꾸지만 `description` 은 그대로 출력합니다."""
    with pytest.raises(SystemExit):
        main(["config", "init", "-h"])
    out = capsys.readouterr().out
    assert "%APPDATA%" in out.replace("\n", "") and "%%" not in out


def test_ctrl_c_is_one_failed_line_and_exit_code_130(monkeypatch, capsys) -> None:
    def interrupted(args) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(jobs_cmd, "run", interrupted)
    assert main(["jobs"]) == 130
    assert capsys.readouterr().err.strip() == "[failed] Interrupted by Ctrl-C. Outputs being written are incomplete."


# =============================================================================
# config
# =============================================================================


def test_config_init_writes_a_sample_once(tmp_path, capsys) -> None:
    folder = str(tmp_path)
    assert main(["-C", folder, "config", "init"]) == 0
    assert main(["-C", folder, "config", "init"]) == 1
    assert "--force" in capsys.readouterr().err
    assert main(["-C", folder, "config", "init", "--force"]) == 0
    assert main(["-C", folder, "config", "check"]) == 0
    assert "[done] The config has no problems." in capsys.readouterr().out
    assert main(["-C", folder, "config", "migrate"]) == 0
    assert "[skip] Nothing to migrate." in capsys.readouterr().out


def test_config_init_without_a_folder_writes_where_every_folder_finds_it(tmp_path, monkeypatch, capsys) -> None:
    user_dir = tmp_path / "appdata" / "ujucluster"
    monkeypatch.setattr(settings, "user_config_dir", lambda: user_dir)
    here = tmp_path / "here"
    here.mkdir()
    monkeypatch.chdir(here)
    assert main(["config", "init"]) == 0
    assert str(user_dir / CONFIG_NAME) in capsys.readouterr().out
    assert main(["config", "show", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["path"] == str(user_dir / CONFIG_NAME)

    nearer = write_config(here, "")
    assert main(["config", "init", "--force"]) == 0
    assert f"[warning] In this folder {nearer} is read first." in capsys.readouterr().err


def test_config_show_prints_every_section(tmp_path, capsys) -> None:
    path = write_config(tmp_path, "[client]\nurl = 'http://head01/ujucluster'\n")
    assert main(["-C", str(tmp_path), "config", "show", "--json"]) == 0
    document = json.loads(capsys.readouterr().out)
    assert document["client"]["url"] == "http://head01/ujucluster" and document["agent"]["key_provider"] == "tpm"
    assert main(["-C", str(tmp_path), "config", "show"]) == 0
    out = capsys.readouterr().out
    assert out.startswith(f"# {path}\n[client]\nurl = 'http://head01/ujucluster'\n")
    assert "\n[coordinator]\n" in out and "\n[agent]\n" in out and "\n[hpcpack]\n" in out
    assert main(["-C", str(tmp_path), "config", "show", "--raw"]) == 0
    assert capsys.readouterr().out == path.read_text(encoding="utf-8")


def test_config_check_reads_the_secret_that_serve_will_use(tmp_path, capsys) -> None:
    key = tmp_path / "proxy.key"
    write_config(tmp_path, f"[coordinator]\ndb = 'c.db'\nproxy_key_file = '{key.as_posix()}'\n")
    check = ["-C", str(tmp_path), "config", "check"]
    assert main(check) == 0
    assert "[warning] [coordinator] proxy_key_file does not exist" in capsys.readouterr().err
    key.write_text("short", encoding="utf-8")
    assert main(check) == 1
    assert "too short" in capsys.readouterr().err
    key.write_text("k" * 43, encoding="utf-8")
    assert main(check) == 0
    assert "[ok] Read the secret shared with nginx" in capsys.readouterr().out


def test_config_check_warns_only_about_what_the_file_sets(tmp_path, capsys) -> None:
    write_config(tmp_path, "[client]\nurl = 'http://head01/ujucluster'\n")
    assert main(["-C", str(tmp_path), "config", "check"]) == 0
    assert capsys.readouterr().err == ""

    write_config(
        tmp_path,
        "[client]\nauth = 'header'\n[coordinator]\ndev = true\n"
        "[agent]\nauth = 'header'\nkey_provider = 'file'\nlogon_type = 'none'\n",
    )
    assert main(["-C", str(tmp_path), "config", "check"]) == 0
    warnings = capsys.readouterr().err
    for setting in (
        '[client] auth = "header"',
        "[coordinator] dev = true",
        '[agent] auth = "header"',
        '[agent] key_provider = "file"',
        '[agent] logon_type = "none"',
    ):
        assert f"[warning] {setting}" in warnings


# =============================================================================
# serve, agent
# =============================================================================


def test_serve_logs_why_it_did_not_start(tmp_path, caplog, capsys) -> None:
    """서비스로 실행하면 stderr 가 남지 않으므로 이유를 로그에도 남깁니다."""
    db = tmp_path / "state" / "coordinator.db"
    Store(db).close()
    with sqlite3.connect(db) as connection:
        connection.execute("UPDATE meta SET value = '3' WHERE key = 'schema_version'")
    write_config(tmp_path, f"[coordinator]\ndb = '{db.as_posix()}'\ndev = true\n")
    assert main(["-C", str(tmp_path), "serve"]) == 1
    assert "[failed] The schema version of the coordinator DB is 3" in capsys.readouterr().err
    [record] = [record for record in caplog.records if record.levelno == logging.ERROR]
    assert record.getMessage().startswith("Cannot start the coordinator: The schema version of the coordinator DB is 3")
    assert record.exc_info is None


def agent_config(folder: Path, key_provider: str = "tpm", coordinator: str = "") -> None:
    state_dir = (folder / "state").as_posix()
    write_config(
        folder,
        f"[coordinator]\n{coordinator}\n"
        f"[agent]\nurl = 'http://127.0.0.1:9'\nkey_provider = '{key_provider}'\nstate_dir = '{state_dir}'\n",
    )


@pytest.mark.parametrize(("coordinator", "require_unc"), [("require_unc = false", False), ("", True)])
def test_the_agent_follows_the_path_rule_of_the_coordinator(tmp_path, monkeypatch, coordinator, require_unc) -> None:
    """개발용 PC 는 한 설정 파일로 조정자와 에이전트를 실행합니다. 로컬 작업 폴더를 받는 규칙이 둘에서 같아야 합니다."""
    agent_config(tmp_path, key_provider="file", coordinator=coordinator)
    with (tmp_path / CONFIG_NAME).open("a", encoding="utf-8") as config:
        config.write(f"key_file = '{(tmp_path / 'node.pem').as_posix()}'\nlogon_type = 'none'\n")
    given: dict = {}

    class FakeAgent:
        node = "NODE01"

        def __init__(self, *_args, **options) -> None:
            given.update(options)

        def run_forever(self) -> None:
            raise KeyboardInterrupt

        def kill_all(self) -> None:
            given["killed"] = True

    monkeypatch.setattr(node, "Agent", FakeAgent)
    assert main(["-C", str(tmp_path), "agent"]) == 130
    assert given == {"require_unc": require_unc, "killed": True}


def test_the_agent_logs_how_to_fix_a_start_failure(tmp_path, monkeypatch, caplog, capsys) -> None:
    def no_tpm(*_args) -> None:
        raise keys.NCryptError("NCryptOpenStorageProvider", 0x80090030)

    monkeypatch.setattr(keys, "NCryptKey", no_tpm)
    agent_config(tmp_path, "tpm")
    assert main(["-C", str(tmp_path), "agent"]) == 1
    assert '[agent] key_provider = "cng"' in capsys.readouterr().err
    [record] = [record for record in caplog.records if "Cannot start the agent" in record.getMessage()]
    assert 'key_provider = "cng"' in record.getMessage() and record.exc_info is None


def test_the_agent_logs_the_traceback_of_an_unexpected_failure(tmp_path, monkeypatch, caplog) -> None:
    def broken(*_args) -> None:
        raise keys.NCryptError("NCryptOpenKey", 0x80090030)

    monkeypatch.setattr(keys, "NCryptKey", broken)
    agent_config(tmp_path, "cng")
    with pytest.raises(keys.NCryptError):
        main(["-C", str(tmp_path), "agent"])
    [record] = [record for record in caplog.records if "Cannot start the agent" in record.getMessage()]
    assert record.exc_info is not None
