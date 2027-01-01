"""`uju init [APP_DIR]` 입니다. 새 모델 프로젝트를 표준 폴더 구조로 만듭니다.

만드는 파일은 :mod:`uju.cli.projectfiles` 에 있습니다. 모델 패키지의 이름은 폴더 이름에서 만들고 따로 받지 않습니다.
이미 있는 파일은 고치지 않습니다.
"""

from __future__ import annotations

import argparse
import importlib.util
import keyword
import re
import sys
from pathlib import Path

from uju.config import CONFIG_FILENAME

from . import output as cli_output
from .projectfiles import project_files

#: 입력, 빌드, 산출물의 폴더입니다. 만들어 주는 `.gitignore` 에도 있습니다.
LAYOUT_FOLDERS = ("data", "build", "out")

#: 설치돼 있지 않아도 모델 패키지의 이름으로 쓰지 않습니다.
FRAMEWORK_PACKAGES = ("uju", "ujuboard")


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "init",
        help="Create a new model project (folders, config, dependencies, sample code)",
        description=(
            "Creates a model project in the standard layout. The model package name comes from the folder name, so "
            "there is nothing to choose. It can run without installing, as `uvx uju init my-model`."
        ),
    )
    parser.add_argument(
        "path",
        nargs="?",
        default=".",
        metavar="APP_DIR",
        help="Project folder to create (default: the current folder). The folder name becomes the model package name",
    )


def run(args: argparse.Namespace) -> int:
    root = Path(args.path).expanduser().resolve()
    package = package_name_for(root)
    created: list[str] = []
    skipped: list[str] = []
    for name, text in project_files(root.name, package).items():
        path = root / name
        if path.exists():
            skipped.append(name)
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        created.append(name)

    cli_output.done(f"Created the model project: {root}")
    print(f"  Model package: {package}/  (the name comes from the folder name)")
    for name in created:
        print(f"  + {name}")
    for name in skipped:
        print(f"  = {name} (already exists, left as it is)")
    print("\nNext:")
    if root != Path.cwd():
        print(f"  cd {args.path}")
    print(
        "  uv sync\n"
        f"  # put inputs in data/ and fill in the valuation date and output variables in {CONFIG_FILENAME}\n"
        "  # if the axis does not start at the valuation date, write calc_origin and calc_end_max in uju_spec in "
        f"{package}/__init__.py\n"
        "  uv run uju check              # what is missing is the to-do list\n"
        "  uv run uju inspect policy 0   # one policy on the Python path: recorded variables at time 0 and the tables "
        "it asked for (no build)\n"
        "  uv run uju run                # finds this folder's model in the cache by fingerprint, builds it if missing"
    )
    return 0


# =============================================================================
# 모델 패키지의 이름
# =============================================================================
def package_name_for(folder: Path) -> str:
    """폴더 이름을 모델 패키지의 이름으로 바꿉니다(`my-model` → `my_model`). 쓸 수 없는 이름이면 종료합니다."""
    name = re.sub(r"[-. ]+", "_", folder.resolve().name).lower()
    if problem := _name_problem(name, folder):
        raise SystemExit(
            f"Folder name '{folder.name}' cannot become a model package name (got: '{name}').\n"
            f"  → {problem} (for example uju init variable-model). "
            "The package name and [project] name in pyproject.toml use this name."
        )
    return name


def _name_problem(name: str, folder: Path) -> str | None:
    # `pyproject.toml` 의 `[project] name` 도 같은 이름이고 uv 는 ASCII 만 받습니다. `str.isidentifier` 는 한글도
    # 받습니다.
    if not (name.isascii() and name.isidentifier()):
        return "Use a folder name that starts with a letter and has only letters, digits, - and _"
    if keyword.iskeyword(name):
        return f"'{name}' is a Python keyword and cannot be imported. Use another folder name"
    if name in LAYOUT_FOLDERS:
        listed = ", ".join(f"{layout}/" for layout in LAYOUT_FOLDERS)
        return (
            f"'{name}' is the name of a project input or output folder ({listed}), so its path collides with the "
            "model package. Use another folder name"
        )
    if location := _module_location(name, folder):
        return (
            f"A module named '{name}' already exists: {location}. Importing the model package would read that module. "
            "Use another folder name"
        )
    return None


def _module_location(name: str, folder: Path) -> str | None:
    """이미 임포트할 수 있는 모듈의 이름이면 그 위치를 반환합니다. 모듈을 임포트하지는 않습니다.

    만들 프로젝트 폴더 안의 모듈은 세지 않습니다. 같은 폴더에서 `uju init` 을 다시 실행할 때의 모델 패키지입니다.
    """
    if name in FRAMEWORK_PACKAGES:
        return "the uju framework package"
    try:
        spec = importlib.util.find_spec(name)
    except (ImportError, ValueError):
        return None
    if spec is None:
        return None
    if name in sys.builtin_module_names or spec.origin == "frozen":
        return "a Python built-in module"
    paths = [Path(location) for location in ([spec.origin] if spec.origin else spec.submodule_search_locations or [])]
    if not paths or all(path.resolve().is_relative_to(folder.resolve()) for path in paths):
        return None
    return f"installed module {paths[0]}"
