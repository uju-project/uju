"""`uju init` 이 만드는 파일들입니다.

내용은 `project_template` 폴더의 템플릿에 있고, `${이름}` 을 값으로 바꿔 만듭니다.
"""

from __future__ import annotations

import json
from importlib import metadata
from pathlib import Path
from string import Template
from urllib.parse import urlparse
from urllib.request import url2pathname

from .config_cmd import render_config

TEMPLATE_DIR = Path(__file__).with_name("project_template")

#: 입력 파일을 넣는 폴더입니다. 사람이 구분하기 쉽게 나눈 것이고, uju 는 `table_dirs` 에 적은 폴더를 똑같이 읽습니다.
DATA_FOLDERS = ("data/tables", "data/scenarios", "data/policies")


def project_files(project: str, package: str) -> dict[str, str]:
    """만들 파일의 경로와 내용입니다. `project` 는 폴더의 이름이고 `package` 는 모델 패키지의 이름입니다."""
    return {
        "uju.toml": render_config(),
        "pyproject.toml": template("pyproject.toml").substitute(package=package, **_dependencies()),
        ".gitignore": template("gitignore").template,
        "README.md": template("README.md").substitute(project=project, package=package),
        "CHANGELOG.md": template("CHANGELOG.md").template,
        f"{package}/__init__.py": template("model/__init__.py").substitute(package=package),
        f"{package}/records.py": template("model/records.py").template,
        f"{package}/enums.py": template("model/enums.py").template,
        f"{package}/sizes.py": template("model/sizes.py").template,
        # git 은 빈 폴더를 저장하지 않으므로 빈 파일을 하나 둡니다.
        **{f"{folder}/.gitkeep": "" for folder in DATA_FOLDERS},
    }


def template(name: str) -> Template:
    return Template((TEMPLATE_DIR / f"{name}.template").read_text(encoding="utf-8"))


def _dependencies() -> dict[str, str]:
    """`pyproject.toml` 의 의존성입니다. 이 명령을 실행한 uju 의 버전을 하한으로 적습니다.

    더 오래된 버전에는 만들어 준 모델 코드가 쓰는 이름이 없을 수 있습니다. 편집 가능 설치면 버전이 같아도 코드가 다를 수
    있으므로 그 경로도 적습니다.
    """
    requirements: dict[str, str] = {}
    sources = ""
    for name in ("uju", "ujuboard"):
        version, path = installed_distribution(name)
        requirements[name] = f"{name}>={version}" if version else name
        if path is not None:
            sources += f"{name} = {{ path = '{path.as_posix()}', editable = true }}\n"
    if sources:
        sources = (
            "\n"
            "# The uju that created this project is a working tree (editable install), so `uv sync` uses that\n"
            "# tree too. The code can differ even when the version number is the same. Delete this section to\n"
            "# use a release.\n"
            f"[tool.uv.sources]\n{sources}"
        )
    return {**requirements, "sources": sources}


def installed_distribution(name: str) -> tuple[str | None, Path | None]:
    """설치된 배포판의 버전과, 편집 가능 설치면 그 소스의 경로를 반환합니다. 설치되지 않았으면 둘 다 ``None`` 입니다."""
    try:
        distribution = metadata.distribution(name)
    except metadata.PackageNotFoundError:
        return None, None
    # PEP 610 의 설치 기록입니다. 편집 가능 설치는 `{"url": "file:///…", "dir_info": {"editable": true}}` 입니다.
    record = json.loads(distribution.read_text("direct_url.json") or "{}")
    if not record.get("dir_info", {}).get("editable"):
        return distribution.version, None
    return distribution.version, Path(url2pathname(urlparse(record["url"]).path))
