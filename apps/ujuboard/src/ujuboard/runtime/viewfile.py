"""보기 파일(`*.ujuview`)을 쓰고 읽습니다. 계산 한 건의 설정을 다른 사람에게 줄 때 쓰는 TOML 파일입니다.

모델을 구별하는 값(모델 폴더, 패키지, 버전, 소스 다이제스트), 실행 입력, 고른 변수를 적습니다. 계산 결과와 고친 표는
적지 않습니다. 받은 사람이 열면 다시 계산합니다. 보기 파일의 값은 `uju.toml` 에 쓰지 않습니다.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import tomllib

from ..errors import BoardError

#: 보기 파일의 확장자입니다.
SUFFIX = ".ujuview"
#: 보기 파일의 형식 번호입니다. 번호가 다른 파일은 열지 않습니다.
FORMAT = 1
#: 값이 경로인 실행 입력입니다.
_PATH_KEYS = ("policy_dir", "policy_filepath", "table_dirs")

_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")


@dataclass(frozen=True)
class ViewFile:
    """보기 파일 하나의 내용입니다."""

    #: 저장한 사람이 연 모델 폴더입니다. 모델 패키지가 있는 폴더입니다.
    model: Path
    package: str
    #: 모델 소스의 다이제스트입니다. 받은 사람의 모델이 같은 모델인지 확인합니다.
    digest: str
    version: str | None
    #: 실행 입력입니다. 키는 `runtime/inputs.py` 의 `RUN_TAB_KEYS` 와 `EXTRA_KEYS` 입니다.
    inputs: dict[str, Any] = field(default_factory=dict)
    #: 화면에 보이던 상품입니다. 상품이 없는 모델이면 `None` 입니다.
    product: str | None = None
    #: 고른 변수입니다.
    variable: str | None = None


# =============================================================================
# 경로
# =============================================================================
def absolute_inputs(inputs: Mapping[str, Any]) -> dict[str, Any]:
    """경로를 절대 경로로 바꾼 실행 입력입니다. 값이 `None` 인 입력은 뺍니다.

    상대 경로는 보드를 시작한 폴더를 기준으로 합니다.
    """
    given = {key: value for key, value in inputs.items() if value is not None}
    for key in _PATH_KEYS:
        if key in given:
            value = given[key]
            given[key] = [_absolute(item) for item in value] if isinstance(value, list) else _absolute(value)
    return given


def _absolute(path: str | Path) -> str:
    return str(Path(path).expanduser().resolve())


def missing_paths(inputs: Mapping[str, Any]) -> list[str]:
    """이 PC 에 없는 경로를 `입력: 경로` 로 적은 목록입니다."""
    missing = []
    for key in _PATH_KEYS:
        value = inputs.get(key) or []
        missing += [f"{key}: {path}" for path in (value if isinstance(value, list) else [value]) if not _exists(path)]
    return missing


def _exists(path: str) -> bool:
    return Path(path).exists()


# =============================================================================
# 쓰기
# =============================================================================
def render(view: ViewFile) -> str:
    """보기 파일의 내용입니다."""
    lines = [
        "# ujuboard view file. Open it with `ujuboard serve <this file>` or drop it on a running board to",
        "# compute again with these run inputs and show the variables below. Computed results are not included.",
        f"format = {FORMAT}",
    ]
    tables = {
        "model": {
            "folder": str(view.model),
            "package": view.package,
            "version": view.version,
            "digest": view.digest,
        },
        "run": view.inputs,
        "view": {"product": view.product, "variable": view.variable},
    }
    for name, table in tables.items():
        items = [f"{_toml_key(key)} = {_toml_value(value)}" for key, value in table.items() if value is not None]
        if items or name != "view":
            lines += ["", f"[{name}]", *items]
    return "\n".join(lines) + "\n"


def _toml_key(key: str) -> str:
    return key if _BARE_KEY.fullmatch(key) else _toml_value(key)


def _toml_value(value: Any) -> str:
    match value:
        case bool():
            return str(value).lower()
        case int() | float():
            return repr(value)
        case str():
            # TOML 기본 문자열의 이스케이프는 JSON 과 같습니다.
            return json.dumps(value, ensure_ascii=False)
        case list() | tuple():
            return f"[{', '.join(map(_toml_value, value))}]"
        case Mapping():
            return f"{{ {', '.join(f'{_toml_key(key)} = {_toml_value(item)}' for key, item in value.items())} }}"
    raise TypeError(f"This value cannot be written to a view file: {value!r}")


def filename(view: ViewFile) -> str:
    """내려받을 파일의 이름입니다. 패키지, 계약 번호, 시나리오 번호, 변수를 이어 붙입니다."""
    parts = [view.package]
    parts += [
        f"{letter}{view.inputs[key]}"
        for letter, key in (("p", "policy_id"), ("s", "scenario_id"))
        if view.inputs.get(key) is not None
    ]
    if view.variable:
        parts.append(view.variable)
    return re.sub(r"[^\w.-]+", "_", "-".join(parts)) + SUFFIX


# =============================================================================
# 읽기
# =============================================================================
def is_view_file(path: Path | str) -> bool:
    return Path(path).suffix.lower() == SUFFIX


def read(path: Path | str) -> ViewFile:
    """보기 파일을 읽습니다. 파일이 없거나 형식이 틀리면 `BoardError` 입니다."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise BoardError(f"Could not open the view file: {path} ({error})") from None
    return parse(text, str(path))


def parse(text: str, origin: str = "view file") -> ViewFile:
    """보기 파일의 내용을 읽습니다. 형식이 틀리면 `BoardError` 입니다. `origin` 은 메시지에 적을 이름입니다."""
    try:
        document = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise BoardError(f"Could not read the {origin}: {error}") from None
    if document.get("format") != FORMAT:
        raise BoardError(
            f"The {origin} has a different format: format = {document.get('format')!r} (this board reads {FORMAT})"
        )
    model, run, view = (document.get(name, {}) for name in ("model", "run", "view"))
    if not isinstance(model, dict) or not all(_text(model, key) for key in ("folder", "package", "digest")):
        raise BoardError(f"[model] in the {origin} must have folder, package and digest.")
    if not isinstance(run, dict) or not isinstance(view, dict):
        raise BoardError(f"[run] and [view] in the {origin} must be tables.")
    return ViewFile(
        model=Path(model["folder"]),
        package=model["package"],
        digest=model["digest"],
        version=_text(model, "version"),
        inputs=run,
        product=_text(view, "product"),
        variable=_text(view, "variable"),
    )


def _text(table: Mapping[str, Any], key: str) -> str | None:
    """표의 문자열 항목입니다. 없거나 문자열이 아니면 `None` 입니다."""
    value = table.get(key)
    return value if isinstance(value, str) else None
