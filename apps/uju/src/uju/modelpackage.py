"""모델 패키지의 규칙입니다. 어떤 폴더가 모델 패키지인지, 어떤 파일이 빌드에 들어가는지 정합니다.

모델 패키지는 최상위 이름 ``Model`` 을 공개하는 파이썬 패키지입니다. 빌드 폴더와 발행 폴더로 복사하는 파일
(:func:`model_copy_ignore`)과 소스 지문에 넣는 파일(:func:`hash_sources`)은 같습니다. 모델을 임포트하지 않고 설정도
읽지 않습니다.
"""

from __future__ import annotations

import ast
import hashlib
import json
import sys
from pathlib import Path

#: 파일마다의 `(상대 경로, sha256)` 입니다(:func:`hash_sources`).
Sources = tuple[tuple[str, str], ...]

#: 표준 모듈의 이름입니다. 각각 `Record` 서브클래스, `IntEnum`, 배열 축의 길이를 정의합니다.
#:
#: `uju init` 이 세 파일을 만들고 `uju check`, `uju format`, 색인이 이 파일들을 읽습니다. 계산은 이 이름을 쓰지
#: 않습니다. 파일이 없으면 명령이 그 부분을 `[skip]` 으로 알리고 건너뜁니다.
RECORD_MODULE = "records"
ENUM_MODULE = "enums"
SIZE_MODULE = "sizes"

RECORDS_FILE = f"{RECORD_MODULE}.py"
ENUMS_FILE = f"{ENUM_MODULE}.py"
SIZES_FILE = f"{SIZE_MODULE}.py"
STANDARD_MODEL_MODULE_FILES = (RECORDS_FILE, ENUMS_FILE, SIZES_FILE)

#: 모델 패키지가 최상위에 공개하는 이름입니다.
MODEL_ATTRIBUTE = "Model"

#: 패키지의 버전입니다. `__init__.py` 의 최상위에 문자열로 적습니다(:func:`model_version_literal`).
VERSION_ATTRIBUTE = "__version__"

#: 소스 지문의 16진수 글자 수입니다.
SOURCES_DIGEST_LENGTH = 16

#: 복사와 소스 지문에서 빼는 폴더입니다.
_SKIP_DIRS = ("__pycache__",)


def standard_module_note(package_name: str, filename: str) -> str:
    """표준 모듈 파일이 없어 건너뛸 때 `[skip]` 뒤에 적는 문구입니다."""
    return f"{filename} not found; the standard module file is {package_name}/{filename}"


# =============================================================================
# 모델 패키지 찾기
# =============================================================================
def detect_model_packages(app_root: Path) -> list[str]:
    """폴더 바로 아래에서 ``Model`` 을 공개하는 패키지의 이름을 모두 찾습니다.

    둘 이상이면 부르는 쪽이 그 이름을 보여 주고 중단합니다.
    """
    if not app_root.is_dir():
        return []
    return [folder.name for folder in sorted(app_root.iterdir()) if folder.is_dir() and _exposes_model(folder)]


def package_dir_of_model(model_cls: type) -> Path | None:
    """모델 클래스를 정의한 모델 패키지의 폴더입니다. 모델 패키지 밖에서 정의했으면 None 입니다."""
    top = sys.modules.get(model_cls.__module__.split(".")[0])
    locations = list(getattr(top, "__path__", None) or ())
    if not locations:
        return None
    package_dir = Path(locations[0])
    return package_dir if _exposes_model(package_dir) else None


def _exposes_model(package_dir: Path) -> bool:
    """`__init__.py` 의 최상위에 이름 ``Model`` 이 있는지 확인합니다.

    모델 패키지는 임포트할 때 표를 읽을 수 있으므로 임포트하지 않고 AST 로 확인합니다.
    """
    try:
        tree = ast.parse((package_dir / "__init__.py").read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return False
    return any(MODEL_ATTRIBUTE in _bound_names(node) for node in tree.body)


def _bound_names(node: ast.stmt) -> list[str]:
    """클래스 정의, 임포트, 대입이 만드는 이름입니다."""
    if isinstance(node, ast.ClassDef):
        return [node.name]
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return [alias.asname or alias.name for alias in node.names]
    if isinstance(node, ast.Assign):
        return [target.id for target in node.targets if isinstance(target, ast.Name)]
    return []


def model_version_literal(package_dir: Path) -> str | None:
    """`__init__.py` 의 최상위에 적은 ``__version__`` 을 임포트하지 않고 읽습니다. 적지 않았으면 None 입니다.

    문자열이 아니면 `ValueError` 로 중단합니다. 계산한 버전은 임포트할 때마다 달라질 수 있습니다.
    """
    init_file = Path(package_dir) / "__init__.py"
    for node in ast.parse(init_file.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        if not any(isinstance(target, ast.Name) and target.id == VERSION_ATTRIBUTE for target in targets):
            continue
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            return value.value
        raise ValueError(f"{VERSION_ATTRIBUTE} in {init_file} must be a string literal: {ast.unparse(value)}")
    return None


# =============================================================================
# 빌드에 들어가는 파일과 그 지문
# =============================================================================
def model_copy_ignore(directory: str, names: list[str]) -> set[str]:
    """모델 패키지를 복사할 때 빼는 이름입니다. `shutil.copytree` 의 ``ignore`` 로 씁니다."""
    return {name for name in names if name.endswith(".pyc") or name in _SKIP_DIRS}


def _copied_files(model_src: Path, pattern: str) -> list[Path]:
    """:func:`model_copy_ignore` 로 복사하는 파일 가운데 ``pattern`` 에 맞는 것을 이름순으로 반환합니다."""
    return [
        path
        for path in sorted(model_src.rglob(pattern))
        if path.is_file()
        and path.suffix != ".pyc"
        and not set(path.relative_to(model_src).parts[:-1]).intersection(_SKIP_DIRS)
    ]


def model_python_files(model_src: Path) -> list[Path]:
    """빌드에 들어가는 파이썬 파일입니다."""
    return _copied_files(model_src, "*.py")


def hash_sources(model_src: Path) -> Sources:
    """빌드에 들어가는 모든 파일의 상대 경로와 sha256 입니다. 데이터 파일도 넣습니다.

    경로의 구분자는 `/` 입니다. Windows 와 Linux 에서 같은 지문이 나옵니다.
    """
    return tuple(
        (path.relative_to(model_src).as_posix(), hashlib.sha256(path.read_bytes()).hexdigest())
        for path in _copied_files(model_src, "*")
    )


def sources_digest(sources: Sources) -> str:
    """모델 패키지 하나의 소스 지문입니다.

    발행 명세, 빌드 정보(`BUILD_INFO`), 실행 결과의 매니페스트에 같은 값을 저장합니다. 빌드 지문
    (:class:`uju.build.cache.BuildKey`)은 상품, 기록 변수, uju 의 버전까지 넣어 계산한 다른 값입니다.
    """
    text = json.dumps([list(entry) for entry in sources], separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:SOURCES_DIGEST_LENGTH]


def diff_sources(recorded: Sources, actual: Sources) -> list[str]:
    """두 파일 목록에서 다른 파일을 한 줄에 하나씩 적습니다. 같으면 빈 목록입니다."""
    before, after = dict(recorded), dict(actual)
    lines: list[str] = []
    for name in sorted(before.keys() | after.keys()):
        if name not in after:
            lines.append(f"removed  {name}")
        elif name not in before:
            lines.append(f"new      {name}")
        elif before[name] != after[name]:
            lines.append(f"changed  {name}")
    return lines
