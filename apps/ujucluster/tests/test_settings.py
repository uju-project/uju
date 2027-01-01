"""설정 파일을 확인합니다: 찾는 순서, 견본, 틀린 값의 안내."""

from __future__ import annotations

from pathlib import Path

import pytest

from ujucluster import settings
from ujucluster.errors import SettingsError
from ujucluster.settings import AgentSettings, Settings


def _load(folder: Path, text: str) -> Settings:
    """`text` 를 설정 파일로 적고 읽습니다."""
    (folder / settings.CONFIG_NAME).write_text(f"format_version = 1\n{text}\n", encoding="utf-8")
    return settings.load(folder)


# =============================================================================
# 파일 찾기와 견본
# =============================================================================
def test_the_template_loads(tmp_path) -> None:
    path = settings.write_template(tmp_path)
    loaded = settings.load(tmp_path)
    assert loaded.path == path
    assert loaded.coordinator.admins == ["CORP\\admin"]
    assert loaded.coordinator.port == settings.DEFAULT_PORT
    assert loaded.agent.logon_type == "service" and loaded.agent.key_provider == "tpm"
    assert not loaded.hpcpack.enabled


def test_an_existing_config_is_overwritten_only_with_force(tmp_path) -> None:
    path = settings.write_template(tmp_path)
    path.write_text("format_version = 1\n", encoding="utf-8")
    with pytest.raises(SettingsError, match="--force"):
        settings.write_template(tmp_path)
    settings.write_template(tmp_path, force=True)
    assert settings.load(tmp_path).coordinator.db


def test_the_config_is_searched_upward_then_in_the_user_folder(tmp_path, monkeypatch) -> None:
    work, user = tmp_path / "work", tmp_path / "user"
    nested = work / "a" / "b"
    nested.mkdir(parents=True)
    monkeypatch.chdir(nested)
    monkeypatch.setattr(settings, "user_config_dir", lambda: user)
    with pytest.raises(SettingsError, match="not found"):
        settings.load()
    in_user = settings.write_template(user)
    assert settings.find_config() == in_user
    in_work = settings.write_template(work)
    assert settings.find_config() == in_work


def test_a_given_folder_is_the_only_place_searched(tmp_path) -> None:
    settings.write_template(tmp_path)
    nested = tmp_path / "a"
    nested.mkdir()
    assert settings.find_config(nested) is None


# =============================================================================
# 값 검사
# =============================================================================
@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("[extra]", "Unknown sections"),
        ("[agent]\nlogon = 'x'", "unknown keys"),
        ("[agent]\nlogon_type = 'interactive'", "logon_type must be one of service, batch, none"),
        ("[client]\nauth = 'basic'", r"\[client\] auth"),
        ("[coordinator]\nport = '8640'", "must be an integer"),
        ("[coordinator]\nport = true", "must be an integer"),
        ("[coordinator]\nadmins = 'CORP\\\\kim'", "must be a list of strings"),
        # 따옴표로 감싼 "false" 는 파이썬에서 참이므로 개발 모드가 켜지지 않게 거절합니다.
        ("[coordinator]\ndev = 'false'", "must be true or false without quotes"),
        ("[coordinator]\nhost = '0.0.0.0'", "127.0.0.1"),
        ("[coordinator]\ndev = true\nproxy_key_file = 'k'", "has both"),
        ("[coordinator]\nproxy_key_header = 'X Key'", "proxy_key_header must be an HTTP header name"),
        ("[coordinator]\nsmtp_host = 'mail'", "requires mail_from and mail_domain"),
        ("[hpcpack]\nenabled = true\nnodes = ['NODE01']", "requires scheduler"),
        ("[hpcpack]\nenabled = true\nscheduler = 'HEAD01'", "requires nodes"),
        ("[hpcpack]\nidle_minutes = nan", "number of 0 or above"),
        ("[hpcpack]\nidle_minutes = -1", "number of 0 or above"),
    ],
)
def test_a_wrong_value_is_refused(tmp_path, text: str, message: str) -> None:
    with pytest.raises(SettingsError, match=message):
        _load(tmp_path, text)


def test_another_format_version_is_refused(tmp_path) -> None:
    (tmp_path / settings.CONFIG_NAME).write_text("format_version = 9\n", encoding="utf-8")
    with pytest.raises(SettingsError, match="format_version is 9"):
        settings.load(tmp_path)


@pytest.mark.parametrize("name", ["NODE 01", "NODE01;rm", "'x'", "-dash", "node01.corp", "A" * 16])
def test_a_node_name_is_a_computer_name(tmp_path, name: str) -> None:
    """이름은 PowerShell 로 넘어가므로 섹션을 켜지 않아도 형식을 확인합니다. FQDN 은 노드 이름이 아닙니다."""
    with pytest.raises(SettingsError, match="Names in"):
        _load(tmp_path, f'[hpcpack]\nnodes = ["{name}"]')


def test_the_head_node_may_be_an_fqdn(tmp_path) -> None:
    text = "[hpcpack]\nenabled = true\nscheduler = 'head01.corp.example'\nnodes = ['NODE01']"
    assert _load(tmp_path, text).hpcpack.scheduler == "head01.corp.example"


def test_the_header_account_of_an_agent_defaults_to_the_computer_account() -> None:
    assert AgentSettings(auth="header", node="devpc").header_user() == "DEVPC$"
    assert AgentSettings(auth="header", node="devpc", user="CORP\\NODE01$").header_user() == "CORP\\NODE01$"
    assert AgentSettings(auth="negotiate", node="devpc").header_user() == ""


# =============================================================================
# 읽을 수 없는 파일
# =============================================================================
@pytest.mark.parametrize(
    ("encoding", "message"),
    [
        ("utf-8-sig", "starts with a UTF-8 BOM"),
        ("utf-16", "is encoded in UTF-16"),
        ("cp949", "is not UTF-8"),
    ],
)
def test_a_file_in_another_encoding_says_how_to_save_it(tmp_path, encoding: str, message: str) -> None:
    """PowerShell 5.1 과 메모장은 UTF-8 이 아닌 인코딩으로 저장할 수 있습니다."""
    path = tmp_path / settings.CONFIG_NAME
    path.write_text("format_version = 1  # 설정\n", encoding=encoding)
    with pytest.raises(SettingsError) as caught:
        settings.load(tmp_path)
    text = str(caught.value)
    assert message in text and str(path) in text, text
    assert "→ Save it again as UTF-8 without BOM" in text, text


def test_a_double_quoted_windows_path_suggests_single_quotes(tmp_path) -> None:
    with pytest.raises(SettingsError) as caught:
        _load(tmp_path, '[coordinator]\ndb = "C:\\ujucluster\\coordinator.db"')
    text = str(caught.value)
    assert "Invalid hex value" in text and "→ Write path values in single quotes" in text, text
