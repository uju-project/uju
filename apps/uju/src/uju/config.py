"""작업 폴더의 설정 파일 `uju.toml` 을 읽습니다.

작업 폴더는 `uju.toml` 이 있는 폴더입니다. 실행 위치에서 위로 올라가며 찾고, `uju -C <폴더>` 로 직접 정할 수도 있습니다.
설정에 적은 상대 경로는 작업 폴더 기준이고(:func:`resolve_path`), 명령의 인자로 받은 상대 경로는 실행 위치 기준입니다.

값은 명령의 인자, `uju.toml`, 코드의 기본값 순으로 정합니다. 항목의 목록은 :data:`OPTIONS` 입니다. 정의에 없는 항목을
찾는 일은 :mod:`uju.configcheck`, 파일을 새 구조로 다시 쓰는 일은 :mod:`uju.configfile` 과 :mod:`uju.configmigrate` 가
합니다.
"""

from __future__ import annotations

import codecs
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import tomllib

from .configfile import Key
from .lanes import DEFAULT_LANES
from .params import ParamValue, kind_of
from .valueforms import is_identifier, is_positive_int, table_name

CONFIG_FILENAME = "uju.toml"

#: 이름과 개수를 사용자나 모델이 정하는 표들입니다. :data:`OPTIONS` 에 넣지 않고 따로 읽습니다.
VARS_KEY = "vars"
AXES_KEY = "axes"
PARAMS_KEY = "params"

_config_path_override: Path | None = None
_model_dir_override: Path | None = None


# =============================================================================
# 작업 폴더와 모델 폴더
# =============================================================================
def find_app_root(working_dir: Path | None = None) -> Path:
    """실행 위치에서 위로 올라가며 처음 만나는 `uju.toml` 의 폴더입니다. 없으면 실행 위치입니다."""
    start = (working_dir or Path.cwd()).resolve()
    for folder in (start, *start.parents):
        if (folder / CONFIG_FILENAME).is_file():
            return folder
    return start


def set_config_path(path: str | Path | None) -> None:
    """이 프로세스가 읽을 설정 파일을 정합니다. ``None`` 이면 다시 실행 위치에서 찾습니다."""
    global _config_path_override
    _config_path_override = Path(path).expanduser().resolve() if path is not None else None
    reload()


def set_app_root(directory: str | Path | None) -> None:
    """작업 폴더를 정합니다(``uju -C <폴더>``)."""
    if directory is None:
        set_config_path(None)
        return
    folder = Path(directory).expanduser()
    if not folder.is_dir():
        raise SystemExit(f"Work folder not found: {folder}")
    set_config_path(folder / CONFIG_FILENAME)


def set_model_dir(directory: str | Path | None) -> None:
    """모델 폴더를 정합니다(``uju --model <폴더>``). ``None`` 이면 정하지 않은 상태로 되돌립니다.

    모델 폴더를 고르는 순서는 :func:`uju.build.target.resolve_model_source` 가 정합니다.
    """
    global _model_dir_override
    if directory is None:
        _model_dir_override = None
        return
    folder = Path(directory).expanduser().resolve()
    if not folder.is_dir():
        raise SystemExit(f"--model folder not found: {folder}")
    _model_dir_override = folder


def model_dir_override() -> Path | None:
    """`--model` 로 정한 모델 폴더입니다."""
    return _model_dir_override


def config_path() -> Path:
    """설정 파일의 경로입니다. 파일이 없어도 반환합니다."""
    return _config_path_override or find_app_root() / CONFIG_FILENAME


def app_root() -> Path:
    return config_path().parent


def resolve_path(value: str | Path) -> Path:
    """설정에 적은 경로를 절대 경로로 바꿉니다. 상대 경로는 작업 폴더 기준입니다."""
    path = Path(value).expanduser()
    return path if path.is_absolute() else (app_root() / path).resolve()


def require_config_file() -> Path:
    """설정 파일의 경로를 반환합니다. 파일이 없으면 어디를 찾았는지 적고 중단합니다."""
    path = config_path()
    if path.is_file():
        return path
    if _config_path_override is not None:
        where = f"{CONFIG_FILENAME} not found: {path} (the folder given with `-C`)"
    else:
        start = Path.cwd().resolve()
        where = f"{CONFIG_FILENAME} not found, searching upward from {start} to {start.anchor}"
    raise SystemExit(
        f"{where}\n  → Point to the folder with the config using `-C WORK_DIR`, or create one with `uju config init`."
    )


# =============================================================================
# 파일 읽기
# =============================================================================
PATH_QUOTE_HINT = (
    "Write path values in single quotes: policy_dir = 'C:\\data\\policies' (double quotes read \\ as an escape)"
)
UTF8_SAVE_HINT = (
    'Save it again as UTF-8 without BOM (Notepad: Save As → Encoding "UTF-8", '
    "PowerShell 7: `Set-Content -Encoding utf8NoBOM`)"
)

#: 큰따옴표로 적은 Windows 경로에서 TOML 파서가 내는 오류입니다. `"data\policies"` 는 앞의 것, `"C:\Users"` 는 `\U` 를
#: 유니코드 이스케이프로 읽어 뒤의 것이 납니다.
_BACKSLASH_ERRORS = ("Unescaped '\\'", "Invalid hex value")

#: UTF-8 이 아닌 파일의 첫 바이트들입니다. UTF-32 LE 의 표식은 UTF-16 LE 의 표식으로 시작하므로 먼저 비교합니다.
_BOMS = (
    (codecs.BOM_UTF8, "the config file starts with a UTF-8 BOM"),
    (codecs.BOM_UTF32_LE, "the config file is encoded in UTF-32"),
    (codecs.BOM_UTF32_BE, "the config file is encoded in UTF-32"),
    (codecs.BOM_UTF16_LE, "the config file is encoded in UTF-16"),
    (codecs.BOM_UTF16_BE, "the config file is encoded in UTF-16"),
)


def read_config_text(path: Path) -> str:
    """설정 파일을 읽습니다. 줄바꿈은 ``\\n`` 으로 바꿉니다. BOM 없는 UTF-8 이 아니면 `ValueError` 로 중단합니다."""
    data = path.read_bytes()
    for bom, reason in _BOMS:
        if data.startswith(bom):
            raise ValueError(f"Not read because {reason} ({path})\n  → {UTF8_SAVE_HINT}")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ValueError(f"The config file is not UTF-8 ({path}): {error}\n  → {UTF8_SAVE_HINT}") from error
    return text.replace("\r\n", "\n").replace("\r", "\n")


def parse_config(path: Path, text: str) -> dict[str, Any]:
    """설정 파일의 내용을 TOML 로 읽습니다. 읽을 수 없으면 `ValueError` 로 중단합니다."""
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        hint = f"\n  → {PATH_QUOTE_HINT}" if any(mark in str(error) for mark in _BACKSLASH_ERRORS) else ""
        raise ValueError(f"Cannot read the config file ({path}): {error}{hint}") from error


@lru_cache(maxsize=1)
def load_config() -> dict[str, Any]:
    """설정 파일의 내용입니다. 파일이 없으면 비어 있습니다."""
    path = config_path()
    return parse_config(path, read_config_text(path)) if path.is_file() else {}


def reload() -> None:
    """읽어 둔 설정을 버립니다. 파일을 고친 뒤에 부릅니다."""
    load_config.cache_clear()
    get_settings.cache_clear()


# =============================================================================
# 항목 읽기
# =============================================================================
def split_key(path: str) -> Key:
    """``"섹션.키"`` 를 섹션과 키로 나눕니다."""
    section, _, key = path.rpartition(".")
    return section, key


def table_at(document: dict[str, Any], section: str) -> dict[str, Any]:
    """섹션의 표입니다. 섹션이 없거나 표가 아니면 비어 있습니다."""
    table: Any = document
    for part in section.split("."):
        table = table.get(part) if isinstance(table, dict) else None
    return table if isinstance(table, dict) else {}


def _raw(path: str) -> Any:
    section, key = split_key(path)
    return table_at(load_config(), section).get(key)


def is_set_in_file(path: str) -> bool:
    """설정 파일에 값을 적었는지입니다. 빈 문자열은 적지 않은 것으로 봅니다."""
    value = _raw(path)
    return value is not None and not (isinstance(value, str) and not value.strip())


def _invalid(path: str, value: Any, expected: str) -> ValueError:
    section, key = split_key(path)
    return ValueError(
        f"Invalid value for config [{section}] {key}: {value!r} (expected {expected}). File: {config_path()}"
    )


def _text(path: str) -> str:
    value = _raw(path)
    return "" if value is None else str(value).strip()


def _table_name(path: str) -> str:
    """표의 이름입니다. 폴더가 든 값과 경로는 모델이 받지 않으므로(`Uju.global_table_name`) 설정을 읽을 때 거절합니다."""
    value = _text(path)
    if value and table_name(value) is None:
        raise _invalid(path, value, "a table name, not a folder or a path")
    return value


def _is_integer(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _integer(path: str) -> int | None:
    if not is_set_in_file(path):
        return None
    value = _raw(path)
    if not _is_integer(value):
        raise _invalid(path, value, "an integer")
    return value


def _array(path: str, expected: str) -> list[Any]:
    value = _raw(path)
    if value is None:
        return []
    if not isinstance(value, list):
        raise _invalid(path, value, expected)
    return value


def _texts(path: str) -> tuple[str, ...]:
    """문자 배열입니다. 빈 값은 빼고, 같은 값은 한 번만 남깁니다."""
    items = _array(path, "an array of strings (['...'])")
    for item in items:
        if not isinstance(item, str):
            raise _invalid(path, item, "a string")
    return tuple(dict.fromkeys(item.strip() for item in items if item.strip()))


def _integers(path: str) -> tuple[int, ...]:
    """정수 배열입니다. 같은 값은 한 번만 남깁니다."""
    items = _array(path, "an array of integers ([1, 2])")
    for item in items:
        if not _is_integer(item):
            raise _invalid(path, item, "an integer")
    return tuple(dict.fromkeys(items))


def _month(path: str) -> int | None:
    value = _integer(path)
    if value is not None and not 1 <= value <= 12:
        raise _invalid(path, value, "an integer from 1 to 12")
    return value


def _positive(path: str) -> int | None:
    value = _integer(path)
    if value is not None and value < 1:
        raise _invalid(path, value, "an integer of 1 or more")
    return value


def _run_ids(path: str) -> tuple[int, ...]:
    values = _integers(path)
    for value in values:
        if value < 1:
            raise _invalid(path, value, "an integer of 1 or more")
    return values


def _slice(path: str) -> tuple[int, ...]:
    """구간 `[start, stop)` 입니다. 적지 않았으면 비어 있습니다."""
    values = _integers(path)
    if values and not (len(values) == 2 and 0 <= values[0] < values[1]):
        raise _invalid(path, list(values), "two integers [start, stop] with 0 <= start < stop")
    return values


# =============================================================================
# 항목의 정의
# =============================================================================
@dataclass(frozen=True)
class Option:
    """설정 항목 하나입니다."""

    #: 값을 읽고 검사하는 함수입니다.
    read: Callable[[str], Any]
    #: 값을 저장하는 :class:`Settings` 의 필드입니다.
    attr: str
    #: 값이 없을 때 `uju config show` 가 보여 주는 문구입니다.
    unset: str = "(not set)"


#: ``"섹션.키"`` 마다의 항목입니다. `config_template.toml` 의 항목과 순서까지 같아야 합니다.
OPTIONS: dict[str, Option] = {
    "model.path": Option(_text, "model_path", unset="(found under the work folder)"),
    "build.dir": Option(_text, "build_dir"),
    "build.products": Option(_texts, "build_products", unset="(model without products)"),
    "run.valuation_year": Option(_positive, "run_valuation_year"),
    "run.valuation_month": Option(_month, "run_valuation_month"),
    "run.projection_months": Option(_positive, "run_projection_months"),
    "run.global_table_name": Option(_table_name, "run_global_table_name"),
    "run.table_dirs": Option(_texts, "run_table_dirs"),
    "run.run_ids": Option(_run_ids, "run_run_ids"),
    "run.num_scenarios": Option(_positive, "run_num_scenarios"),
    "run.policy_dir": Option(_text, "run_policy_dir"),
    "run.out_dir": Option(_text, "run_out_dir"),
    "run.group_by": Option(_texts, "run_group_by", unset="(none; one unit per file)"),
    "run.policies": Option(_slice, "run_policies", unset="(all)"),
    "run.scenarios": Option(_slice, "run_scenarios", unset="(all)"),
}


@dataclass(frozen=True)
class Settings:
    """설정 파일의 값입니다. 적지 않은 항목은 None 이거나 비어 있습니다."""

    #: 배포한 모델의 폴더입니다. `--model` 이 먼저입니다.
    model_path: str
    build_dir: str
    #: 상품마다 정의가 다른 모델에서 빌드할 상품입니다.
    build_products: tuple[str, ...]

    # 실행 입력입니다. 기본값을 채우고 경로를 바꾸는 일은 `uju.run.job` 이 합니다.
    run_valuation_year: int | None
    run_valuation_month: int | None
    run_projection_months: int | None
    run_global_table_name: str
    run_table_dirs: tuple[str, ...]
    run_run_ids: tuple[int, ...]
    run_num_scenarios: int | None
    run_policy_dir: str
    run_out_dir: str
    #: 계약을 묶어 집계할 계약 파일의 컬럼입니다.
    run_group_by: tuple[str, ...]
    #: 이 실행이 계산할 계약과 시나리오의 구간 `[start, stop)` 입니다.
    run_policies: tuple[int, ...]
    run_scenarios: tuple[int, ...]


@lru_cache(maxsize=1)
def option_keys() -> frozenset[Key]:
    return frozenset(split_key(path) for path in OPTIONS)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """설정 파일의 값입니다. 자료형이나 범위가 틀린 값이 있으면 `ValueError` 로 중단합니다."""
    return Settings(**{option.attr: option.read(path) for path, option in OPTIONS.items()})


def settings_problem() -> str | None:
    """설정 값의 자료형이나 범위가 틀렸으면 그 문제를 설명한 문구입니다. TOML 로 읽을 수 없는 파일이면 중단합니다."""
    load_config()
    try:
        get_settings()
    except ValueError as error:
        return str(error)
    return None


# =============================================================================
# 이름과 개수가 정해지지 않은 표
# =============================================================================
def run_vars() -> list[Any]:
    """`[[run.vars]]` 의 항목입니다. 항목의 내용은 :mod:`uju.build.vars` 가 검사합니다."""
    document = load_config()
    if VARS_KEY in table_at(document, "build"):
        raise ValueError(
            f"[[build.vars]] in {config_path()} was renamed to [[run.vars]].\n"
            "  → Change every block header `[[build.vars]]` to `[[run.vars]]` (entry contents stay the same). "
            "`uju config migrate` rewrites it."
        )
    entries = table_at(document, "run").get(VARS_KEY)
    return list(entries) if isinstance(entries, list) else []


def run_axes() -> dict[str, int]:
    """`[run.axes]` 의 축 이름과 폭입니다. 모델이 선언한 축인지는 확인하지 않습니다."""
    values = _named_values(AXES_KEY, "An axis name", "a table of axis name -> width ([run.axes])")
    for name, value in values.items():
        if not is_positive_int(value):
            raise _invalid(f"run.{AXES_KEY}.{name}", value, "an integer of 1 or more")
    return values


def run_params() -> dict[str, ParamValue]:
    """`[run.params]` 의 매개변수 이름과 값입니다. 모델이 선언한 매개변수인지는 확인하지 않습니다."""
    values = _named_values(PARAMS_KEY, "A name", "a table of name -> value ([run.params])")
    for name, value in values.items():
        if kind_of(value) is None:
            raise _invalid(f"run.{PARAMS_KEY}.{name}", value, "one integer, float or string")
    return values


def _named_values(key: str, subject: str, expected: str) -> dict[str, Any]:
    """`[run]` 아래에 있는 표 하나를 읽습니다. 표가 아니거나 이름이 식별자가 아니면 중단합니다."""
    table = table_at(load_config(), "run").get(key)
    if table is None:
        return {}
    if not isinstance(table, dict):
        raise _invalid(f"run.{key}", table, expected)
    for name in table:
        if not is_identifier(name):
            raise ValueError(f"{subject} in config [run.{key}] is not an identifier: {name!r}. File: {config_path()}")
    return dict(table)


def run_num_scenarios() -> int:
    """실행의 전체 시나리오 수입니다. 적지 않았으면 1 입니다."""
    value = get_settings().run_num_scenarios
    return DEFAULT_LANES if value is None else value


def resolve_build_dir(given: str | None, command: str, label: str = "build folder path") -> Path:
    """명령의 위치 인자나 `[build] dir` 로 정한 폴더입니다. 둘 다 없으면 중단합니다."""
    if given is not None and given.strip():
        return Path(given.strip()).expanduser().resolve()
    if default := get_settings().build_dir:
        return resolve_path(default)
    path = config_path()
    message = (
        f"Specify the {label} for `uju {command}`.\n"
        f"  → Pass it as a positional argument (`uju {command} <folder>`) or write it under [build] dir in {path}."
    )
    if not path.is_file():
        message += "\n  → There is no config file. `uv run uju init` creates a project with [build] dir filled in."
    raise SystemExit(message)
