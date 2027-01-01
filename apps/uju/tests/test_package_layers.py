"""uju 패키지의 소스 배치입니다. 배포물에서 빠지는 소스가 없는지, 아래층이 위층을 import 하지 않는지 봅니다.

이 규칙을 어겨도 편집 가능 설치의 테스트는 통과합니다. 다른 환경에 설치했을 때만 드러납니다.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path

import pytest
import tomllib
from sourceimports import layer_of, package_imports

import uju
from uju import console

#: uju 패키지의 폴더(`src/uju`), 프로젝트의 폴더(`apps/uju`), 저장소의 루트입니다.
PACKAGE_DIR = Path(uju.__file__).resolve().parent
PROJECT_DIR = PACKAGE_DIR.parent.parent
REPO_DIR = PROJECT_DIR.parent.parent


def _package_files(pattern: str = "*") -> list[Path]:
    """uju 패키지의 파일입니다. `__pycache__` 는 뺍니다."""
    return sorted(path for path in PACKAGE_DIR.rglob(pattern) if path.is_file() and "__pycache__" not in path.parts)


# =============================================================================
# 배포물에서 빠지는 소스가 없는지
# =============================================================================


@pytest.mark.skipif(shutil.which("git") is None, reason="git 이 없으면 확인할 수 없습니다")
def test_no_package_source_is_ignored_by_git() -> None:
    """`.gitignore` 가 가리는 소스는 커밋되지 않고 hatchling 이 wheel 에서도 뺍니다."""
    git = ["git", "-C", str(PACKAGE_DIR)]
    inside = subprocess.run([*git, "rev-parse", "--is-inside-work-tree"], capture_output=True, check=False)
    if inside.returncode != 0:
        pytest.skip("git 작업 폴더 밖입니다")
    result = subprocess.run(
        [*git, "check-ignore", "--stdin"],
        input="\n".join(map(str, _package_files())),
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    assert result.stdout.strip() == ""


def test_folders_named_like_an_ignored_folder_are_listed_as_wheel_artifacts() -> None:
    """루트 `.gitignore` 의 `build/` 와 이름이 같은 소스 폴더는 `artifacts` 에 적어야 배포물에 들어갑니다.

    hatchling 은 `.gitignore` 를 프로젝트 폴더 기준으로 읽으므로 저장소 루트 기준으로 적은 예외(`!/apps/…`)를 적용하지
    못합니다. 그 폴더를 알림 없이 빼므로, wheel 을 설치한 환경에서만 `ModuleNotFoundError` 가 납니다.
    """
    gitignore = REPO_DIR / ".gitignore"
    if not gitignore.is_file():
        pytest.skip("저장소 밖입니다")
    ignored = set(re.findall(r"^([\w.-]+)/\s*$", gitignore.read_text(encoding="utf-8"), flags=re.MULTILINE))
    folders = {folder for path in _package_files() for folder in path.parents if PACKAGE_DIR in folder.parents}
    expected = {f"/{folder.relative_to(PROJECT_DIR).as_posix()}/" for folder in folders if folder.name in ignored}
    targets = tomllib.loads((PROJECT_DIR / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["hatch"]["build"]
    for target in ("wheel", "sdist"):
        missing = expected - set(targets["targets"][target].get("artifacts", []))
        assert not missing, f"[tool.hatch.build.targets.{target}] artifacts 에 적으세요"


# =============================================================================
# 아래층이 위층을 import 하지 않는지
# =============================================================================


IMPORTS = package_imports(PACKAGE_DIR)


def _importers(package: str, layers: Iterable[str]) -> list[str]:
    """`package` 의 모듈이 `layers` 를 import 하는 곳입니다."""
    return [
        f"{item.module}:{item.line} {item.name}"
        for item in IMPORTS
        if layer_of(item.module, [package]) and layer_of(item.name, layers)
    ]


#: IR 과 컴파일러가 import 하지 않는 층입니다. 모델 소스만 읽으므로 작업 폴더의 설정과 발행도 넣습니다.
ABOVE_THE_COMPILER = (
    "uju.analysis",
    "uju.compute",
    "uju.build",
    "uju.run",
    "uju.cli",
    "uju.config",
    "uju.configfile",
    "uju.doctor",
    "uju.publish",
    "uju.modelload",
)


def test_only_the_entry_point_imports_the_cli() -> None:
    """CLI 는 다른 층의 결과를 출력과 종료 코드로 바꿀 뿐입니다. 보드 앱과 생성한 `main.py` 는 CLI 를 쓰지 않습니다."""
    importers = {item.module for item in IMPORTS if layer_of(item.name, ["uju.cli"])}
    assert {module for module in importers if not layer_of(module, ["uju.cli"])} == {"uju.__main__"}


def test_the_model_ir_does_not_use_the_analyzer() -> None:
    """`test_ir_graph.py` 가 IR 과 분석기의 의존 관계를 비교합니다. IR 이 분석기를 쓰면 비교하는 뜻이 없습니다."""
    assert _importers("uju.ir", [*ABOVE_THE_COMPILER, "uju.compiler"]) == []


def test_the_compiler_reads_only_the_model_ir() -> None:
    assert _importers("uju.compiler", ABOVE_THE_COMPILER) == []


#: 최상위 모듈(`uju/*.py`)이 import 하지 않는 층입니다.
ABOVE_THE_TOP_LEVEL = (
    "uju.analysis",
    "uju.ir",
    "uju.compiler",
    "uju.build",
    "uju.run",
    "uju.cli",
    "uju.compute",
    "uju.doctor",
)

#: 최상위 모듈이지만 위층을 쓰는 모듈입니다.
UPPER_MODULES = {
    "uju.__main__": ("uju.cli",),
    "uju.compute": ("uju.analysis", "uju.ir"),
    "uju.doctor": ("uju.build", "uju.compiler"),
}

#: 함수 안에서만 import 하는 위층입니다. `Uju` 의 메서드가 분석기와 계산을 처음 쓸 때 import 합니다. 모듈 최상위에서
#: import 하면 `from uju import Uju` 가 분석기까지 읽습니다.
IMPORTED_ON_USE = {("uju.core", "uju.analysis"), ("uju.core", "uju.compute")}


def test_top_level_modules_do_not_import_the_layers_above() -> None:
    found: list[str] = []
    imported_on_use: set[tuple[str, str]] = set()
    top_level = {f"uju.{path.stem}" for path in PACKAGE_DIR.glob("*.py")} | {"uju"}
    for item in IMPORTS:
        layer = layer_of(item.name, ABOVE_THE_TOP_LEVEL)
        if item.module not in top_level or layer in (None, item.module, *UPPER_MODULES.get(item.module, ())):
            continue
        if item.in_function:
            imported_on_use.add((item.module, layer))
        else:
            found.append(f"{item.module}:{item.line} {item.name}")
    assert found == []
    assert imported_on_use == IMPORTED_ON_USE


_RESOLVE_TARGET_SCRIPT = """
import json
import sys
from argparse import Namespace
from pathlib import Path

root, cache = Path(sys.argv[1]), Path(sys.argv[2])

from uju import config
from uju.build import cache as buildcache
from uju.build import target as buildtarget
from uju.cli import run_cmd, target  # noqa: F401

config.set_app_root(root)
config.set_model_dir(root)
# 캐시에 완성된 빌드가 있는 것처럼 만듭니다.
key = buildtarget.build_key(root, ["OUT"])
entry = buildcache.entry_path(cache, key.fingerprint())
entry.mkdir(parents=True)
buildcache.write_marker(entry, key, {buildcache.CATALOG_FIELD: []})

def resolve(**given):
    unset = dict(build_dir=None, vars=None, cache_dir=None, no_build=False)
    return target.resolve_run_target(Namespace(**{**unset, **given})).build_dir


hit = resolve(vars="OUT(0)", cache_dir=str(cache), no_build=True)
given = resolve(vars="OUT", build_dir=str(root / "build"))
heavy = sorted({"uju.analysis.analyzer", "uju.compiler.kernel.program", "uju.ir.parse"} & set(sys.modules))
print(json.dumps({"hit": hit == entry, "given": given == root / "build", "heavy": heavy}))
"""


def test_choosing_a_build_to_run_does_not_import_the_compiler(tmp_path, monkeypatch) -> None:
    """이미 있는 빌드를 고를 때는 파일만 읽습니다. 분석기와 컴파일러를 import 하지 않습니다."""
    root = tmp_path / "app"
    (root / "mymodel").mkdir(parents=True)
    (root / "mymodel" / "__init__.py").write_text("class Model:\n    pass\n", encoding="utf-8")
    (root / "uju.toml").write_text("", encoding="utf-8")
    monkeypatch.delenv("UJU_CACHE_DIR", raising=False)
    completed = subprocess.run(
        [sys.executable, "-c", _RESOLVE_TARGET_SCRIPT, str(root), str(tmp_path / "cache")],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        env=console.child_io_env(),
        cwd=root,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout.splitlines()[-1]) == {"hit": True, "given": True, "heavy": []}
