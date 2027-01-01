"""설정 파일 `ujucluster.toml` 을 읽습니다.

사용자 PC, 조정자, 연산 노드가 같은 형식의 파일을 쓰고, 컴퓨터마다 필요한 섹션만 적습니다. 항목의 설명은 `config init`
이 쓰는 견본(`config_template.toml`)에 있습니다.
"""

from __future__ import annotations

import math
import os
import re
import sys
import typing
from dataclasses import dataclass, field, fields
from pathlib import Path

from uju.config import CONFIG_FILENAME as UJU_CONFIG_NAME
from uju.config import parse_config, read_config_text

from .errors import SettingsError

#: 설정 파일의 이름입니다.
CONFIG_NAME = "ujucluster.toml"

#: 설정 파일의 형식 버전입니다. 섹션이나 항목의 뜻이 바뀌면 올립니다.
FORMAT_VERSION = 1

#: 조정자 포트의 기본값입니다.
DEFAULT_PORT = 8640

#: nginx 가 비밀값을 붙이는 헤더의 기본 이름입니다(`[coordinator] proxy_key_header`).
DEFAULT_PROXY_KEY_HEADER = "X-Proxy-Key"

#: 조정자가 쓰는 루프백 주소입니다. 계정 헤더를 믿으므로 같은 서버의 연결만 받습니다.
LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")

#: `config init` 이 쓰는 견본입니다.
_TEMPLATE_PATH = Path(__file__).with_name("config_template.toml")


def _one_of(default: str, *others: str) -> str:
    """정한 값 가운데 하나만 받는 항목입니다. 첫 값이 기본값입니다."""
    return field(default=default, metadata={"choices": (default, *others)})


@dataclass
class ClientSettings:
    """`[client]`: 사용자 PC 의 CLI 가 조정자에 접속하는 방법입니다."""

    url: str = ""
    #: `negotiate` 는 Kerberos 로 nginx 의 인증을 통과합니다. `header` 는 nginx 없이 접속하는 개발용입니다.
    auth: str = _one_of("negotiate", "header")
    #: `auth = "header"` 일 때 보낼 계정입니다. 비우면 실행한 Windows 계정입니다.
    user: str = ""


@dataclass
class CoordinatorSettings:
    """`[coordinator]`: 조정자 서버입니다."""

    host: str = LOOPBACK_HOSTS[0]
    port: int = DEFAULT_PORT
    db: str = ""
    admins: list[str] = field(default_factory=list)
    #: 자격 증명을 등록할 때 비밀번호를 확인할 LDAP 서버입니다. 비우면 확인하지 않습니다.
    ldap_url: str = ""
    ldap_upn_suffix: str = ""
    #: nginx 와 나눈 비밀값의 파일입니다.
    proxy_key_file: str = ""
    #: nginx 가 그 비밀값을 붙이는 헤더의 이름입니다.
    proxy_key_header: str = DEFAULT_PROXY_KEY_HEADER
    #: nginx 없이 접속하는 개발 모드입니다. 비밀값을 확인하지 않고 계정 헤더를 믿습니다.
    dev: bool = False
    heartbeat_timeout: float = 60.0
    node_loss_timeout: float = 300.0
    dispatch_timeout: float = 30.0
    credential_retention_days: float = 90.0
    require_unc: bool = True
    #: 완료 알림을 보낼 메일 서버입니다. 비우면 보내지 않습니다.
    smtp_host: str = ""
    smtp_port: int = 25
    smtp_starttls: bool = False
    mail_from: str = ""
    #: 받는 주소의 도메인입니다. 계정 `CORP\\kim` 은 `kim@<mail_domain>` 으로 받습니다.
    mail_domain: str = ""
    #: 메일의 작업 링크에 쓸 조정자 주소입니다. 비우면 링크를 넣지 않습니다.
    public_url: str = ""


@dataclass
class AgentSettings:
    """`[agent]`: 연산 노드의 에이전트입니다."""

    url: str = ""
    auth: str = _one_of("negotiate", "header")
    #: `auth = "header"` 일 때 보낼 계정입니다. 비우면 이 노드의 컴퓨터 계정(`NODE01$`)입니다.
    user: str = ""
    node: str = ""
    uju_exe: str = r"C:\uju\.venv\Scripts\uju.exe"
    python_exe: str = ""
    #: 태스크를 실행할 사용자로 로그온하는 종류입니다. `none` 은 에이전트 계정으로 실행하는 개발용입니다.
    logon_type: str = _one_of("service", "batch", "none")
    #: 노드 키를 보관하는 곳입니다. `file` 은 개발용입니다.
    key_provider: str = _one_of("tpm", "cng", "file")
    key_name: str = "ujucluster-node"
    key_file: str = ""
    oaep_hash: str = _one_of("sha256", "sha1")
    state_dir: str = r"C:\ujucluster"
    poll_interval: float = 5.0

    def node_name(self) -> str:
        """노드 이름입니다. 적지 않으면 이 컴퓨터의 이름입니다."""
        name = self.node or os.environ.get("COMPUTERNAME") or os.uname().nodename.split(".")[0]
        return name.upper()

    def header_user(self) -> str:
        """`auth = "header"` 일 때 보낼 계정입니다. 에이전트 API 는 컴퓨터 계정만 받습니다."""
        if self.user or self.auth != "header":
            return self.user
        return f"{self.node_name()}$"


@dataclass
class HpcPackSettings:
    """`[hpcpack]`: 조정자가 MS HPC Pack 과 연산 노드를 함께 쓰는 방법입니다(README 「Sharing nodes with HPC Pack」)."""

    enabled: bool = False
    #: HPC Pack 헤드노드의 이름입니다.
    scheduler: str = ""
    #: HPC Pack 과 함께 쓰는 노드입니다. 나머지 노드는 ujucluster 만 씁니다.
    nodes: list[str] = field(default_factory=list)
    #: 빌린 노드가 이 시간(분) 동안 받을 태스크가 없으면 돌려줍니다.
    idle_minutes: float = 5.0


@dataclass
class Settings:
    """설정 파일 하나입니다. 적지 않은 섹션과 항목은 기본값입니다."""

    path: Path
    client: ClientSettings
    coordinator: CoordinatorSettings
    agent: AgentSettings
    hpcpack: HpcPackSettings


#: 섹션의 이름과 그 설정입니다.
SECTIONS = {
    "client": ClientSettings,
    "coordinator": CoordinatorSettings,
    "agent": AgentSettings,
    "hpcpack": HpcPackSettings,
}


# =============================================================================
# 파일 찾기와 읽기
# =============================================================================


def user_config_dir() -> Path:
    """사용자마다의 설정 폴더입니다."""
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "ujucluster"
    return Path.home() / ".config" / "ujucluster"


def find_config(app_dir: str | Path | None = None) -> Path | None:
    """설정 파일을 찾습니다.

    `app_dir` 을 주면 그 폴더에서만, 아니면 현재 폴더부터 위로 찾고 사용자 설정 폴더에서 찾습니다.
    """
    if app_dir is not None:
        folders = [Path(app_dir)]
    else:
        here = Path.cwd()
        folders = [here, *here.parents, user_config_dir()]
    return next((folder / CONFIG_NAME for folder in folders if (folder / CONFIG_NAME).is_file()), None)


def load(app_dir: str | Path | None = None) -> Settings:
    """설정 파일을 찾아 읽습니다. 없거나 틀린 값이 있으면 `SettingsError` 입니다."""
    path = find_config(app_dir)
    if path is None:
        raise _not_found(app_dir)
    try:
        # `uju.toml` 과 같은 함수로 읽어 잘못 저장한 인코딩과 큰따옴표로 적은 경로에 같은 안내를 합니다.
        document = parse_config(path, read_config_text(path))
    except ValueError as error:
        raise SettingsError(str(error)) from None
    return parse(document, path)


def _not_found(app_dir: str | Path | None) -> SettingsError:
    if app_dir is None:
        where = f"from the current folder upward, then {user_config_dir()}"
    else:
        where = str(Path(app_dir) / CONFIG_NAME)
    hint = "Create it with `ujucluster config init`."
    if app_dir is not None and (Path(app_dir) / UJU_CONFIG_NAME).is_file():
        # `uju -C WORK_DIR` 처럼 작업 폴더를 주었습니다. 작업 폴더에 조정자 설정을 만들게 하지 않습니다.
        hint = (
            "This folder is a work folder that holds uju.toml. Give -C the folder that holds ujucluster.toml, and give "
            "the work folder as the positional argument of `ujucluster submit WORK_DIR`."
        )
    return SettingsError(f"{CONFIG_NAME} not found: {where}\n  → {hint}")


def write_template(app_dir: str | Path, *, force: bool = False) -> Path:
    """설정 파일의 견본을 씁니다. 이미 있는 파일은 `force` 일 때만 덮어씁니다."""
    path = Path(app_dir) / CONFIG_NAME
    if path.exists() and not force:
        raise SettingsError(f"{path} already exists.\n  → Pass --force to overwrite.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(_TEMPLATE_PATH.read_bytes())
    return path


# =============================================================================
# 값 검사
# =============================================================================


def parse(document: dict, path: Path) -> Settings:
    """TOML 문서를 설정으로 바꾸고 값을 검사합니다."""
    version = document.get("format_version")
    if version != FORMAT_VERSION:
        raise SettingsError(
            f"format_version is {version}. This ujucluster reads {FORMAT_VERSION}.\n"
            "  → Create a new one with `ujucluster config init --force`."
        )
    unknown = sorted(document.keys() - SECTIONS.keys() - {"format_version"})
    if unknown:
        raise SettingsError(f"Unknown sections: {', '.join(unknown)}")
    settings = Settings(path, **{name: _section(document.get(name, {}), name) for name in SECTIONS})
    _check_coordinator(settings.coordinator)
    _check_hpcpack(settings.hpcpack)
    return settings


def _section(values: object, name: str) -> object:
    """섹션 하나를 읽습니다. 모르는 항목과 자료형이 틀린 값은 `SettingsError` 입니다."""
    if not isinstance(values, dict):
        raise SettingsError(f"[{name}] is not a table.")
    section = SECTIONS[name]
    known = {option.name: option for option in fields(section)}
    unknown = sorted(values.keys() - known.keys())
    if unknown:
        raise SettingsError(f"[{name}] has unknown keys: {', '.join(unknown)}")
    types = typing.get_type_hints(section)
    for key, value in values.items():
        fits, expected = _TYPES[types[key]]
        if not fits(value):
            raise SettingsError(f"[{name}] {key} must be {expected}: {value!r}")
        choices = known[key].metadata.get("choices", (value,))
        if value not in choices:
            raise SettingsError(f"[{name}] {key} must be one of {', '.join(choices)}: {value}")
    return section(**values)


#: 항목의 자료형마다 값이 맞는지 확인하는 함수와 오류에 적을 설명입니다. 파이썬에서 `True` 는 정수이기도 하므로 수에서는
#: 뺍니다.
_TYPES = {
    bool: (lambda value: isinstance(value, bool), "true or false without quotes"),
    int: (lambda value: isinstance(value, int) and not isinstance(value, bool), "an integer"),
    float: (lambda value: isinstance(value, (int, float)) and not isinstance(value, bool), "a number"),
    str: (lambda value: isinstance(value, str), "a string"),
    list[str]: (
        lambda value: isinstance(value, list) and all(isinstance(item, str) for item in value),
        "a list of strings",
    ),
}


def _check_coordinator(coordinator: CoordinatorSettings) -> None:
    if coordinator.host not in LOOPBACK_HOSTS:
        raise SettingsError(
            f"[coordinator] host must be 127.0.0.1: {coordinator.host}\n"
            "  → The coordinator trusts the account header nginx passes, so other PCs must not connect directly. Other "
            "PCs come in through /ujucluster/ of nginx."
        )
    if coordinator.dev and coordinator.proxy_key_file:
        raise SettingsError(
            "[coordinator] has both dev = true and proxy_key_file.\n"
            "  → On a production server, delete dev. dev lets any program make up an account and come in. On a PC that "
            "tests without nginx, delete proxy_key_file."
        )
    if not re.fullmatch(r"[A-Za-z0-9-]+", coordinator.proxy_key_header):
        raise SettingsError(
            "[coordinator] proxy_key_header must be an HTTP header name (letters, digits and -): "
            f"{coordinator.proxy_key_header!r}"
        )
    if coordinator.smtp_host and not (coordinator.mail_from and coordinator.mail_domain):
        raise SettingsError("[coordinator] smtp_host also requires mail_from and mail_domain.")


def _check_hpcpack(hpcpack: HpcPackSettings) -> None:
    """이름의 형식은 섹션을 켜지 않아도 검사합니다. 이름은 PowerShell 로 넘어갑니다."""
    if hpcpack.scheduler and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", hpcpack.scheduler):
        raise SettingsError(
            f"[hpcpack] scheduler may hold only letters, digits, `.`, `-` and `_`: {hpcpack.scheduler!r}"
        )
    for name in hpcpack.nodes:
        # 조정자와 HPC Pack 이 함께 쓰는 이름은 NetBIOS 이름이므로 점을 받지 않습니다.
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,14}", name):
            raise SettingsError(
                "Names in [hpcpack] nodes are computer names of at most 15 characters (letters, digits, `-`, `_`): "
                f"{name!r}\n"
                "  → Write the name shown in `ujucluster nodes` (NODE01), not the FQDN (node01.corp.example)."
            )
    if not math.isfinite(hpcpack.idle_minutes) or hpcpack.idle_minutes < 0:
        raise SettingsError(f"[hpcpack] idle_minutes must be a number of 0 or above: {hpcpack.idle_minutes}")
    if hpcpack.enabled and not hpcpack.scheduler:
        raise SettingsError("[hpcpack] enabled = true requires scheduler (the name of the HPC Pack head node).")
    if hpcpack.enabled and not hpcpack.nodes:
        raise SettingsError("[hpcpack] enabled = true requires nodes (the nodes shared with HPC Pack).")
