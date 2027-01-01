"""`uju format` 입니다. 모델 소스의 정의를 알파벳순으로 정렬합니다.

믹스인의 메서드와 프로퍼티, 표준 파일 `records.py`, `enums.py`, `sizes.py` 의 상수와 클래스를 정렬합니다. 줄을 옮기기만
하고 고치지는 않습니다(:mod:`uju.analysis.sourcesort`).
"""

from __future__ import annotations

import argparse
import inspect
from pathlib import Path
from types import ModuleType

from uju import modelload
from uju.modelpackage import RECORDS_FILE, STANDARD_MODEL_MODULE_FILES, standard_module_note
from uju.plural import counted

from . import output as cli_output


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "format",
        help="Sort the model source (rewrites files)",
        description=(
            "Rewrites the methods and properties of mixins and the definitions in records.py/enums.py/sizes.py in "
            "alphabetical order. Unlike the read-only `uju check`, it rewrites model source files."
        ),
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help=(
            "Check only, without writing: if files need sorting, list them and exit with 1, otherwise 0. "
            "Default: rewrite the files."
        ),
    )


def run(args: argparse.Namespace) -> int:
    from . import gate, target

    package_dir = target.resolve_project_dir("format")
    module, model_cls = gate.import_checked(lambda: modelload.import_model(package_dir.name, package_dir.parent))
    return sort_model(module, model_cls, check=args.check)


def sort_model(module: ModuleType, model_cls: type, *, check: bool = False) -> int:
    """모델 소스를 정렬하고 종료 코드를 반환합니다. `check` 이면 쓰지 않고, 정렬할 파일이 있을 때 1 을 반환합니다."""
    cli_output.narrate("=" * 60)
    cli_output.narrate("uju model sort check (--check, nothing is written)" if check else "uju model sorter")
    cli_output.narrate("=" * 60)
    package_dir = Path(inspect.getfile(module)).parent
    verb = "Checking" if check else "Sorting"
    _stage(f"[1/2] {verb} Mixin modules...")
    mixins = _apply(_sorted_mixins(model_cls, package_dir), check=check)
    _stage(f"[2/2] {verb} standard files...")
    standard = _apply(_sorted_standard_files(package_dir), check=check)
    cli_output.narrate("")

    if not check:
        cli_output.done(f"Sorted: changed {len(mixins)} Mixin files and {len(standard)} standard files: {package_dir}")
        return 0
    pending = mixins + standard
    if not pending:
        cli_output.ok(f"No files need sorting: {package_dir}")
        return 0
    for path in pending:
        cli_output.error(f"Needs sorting: {path}")
    cli_output.fail(f"{counted(len(pending), 'file needs', 'files need')} sorting; fix with `uju format`.")
    return 1


def _stage(title: str) -> None:
    cli_output.narrate("")
    cli_output.narrate(title)
    cli_output.narrate("-" * 40)


def _sorted_mixins(model_cls: type, package_dir: Path) -> dict[Path, str]:
    """모델이 상속하는 클래스를 정렬한 파일마다의 소스입니다. 모델 패키지 밖의 파일은 넣지 않습니다."""
    from uju.analysis.modelclasses import own_classes
    from uju.analysis.sourcesort import sort_class

    sources: dict[Path, str] = {}
    for cls in own_classes(model_cls):
        path = Path(inspect.getfile(cls))
        if path.resolve().is_relative_to(package_dir.resolve()):
            # 한 파일에 클래스가 여럿이면 앞 클래스를 정렬한 소스에서 다음 클래스를 정렬합니다.
            source = sources[path] if path in sources else path.read_text(encoding="utf-8")
            sources[path] = sort_class(source, cls.__name__)
    return sources


def _sorted_standard_files(package_dir: Path) -> dict[Path, str]:
    """표준 파일마다 정렬한 소스입니다. 없는 파일은 건너뜁니다."""
    from uju.analysis.sourcesort import sort_standard_file

    sources: dict[Path, str] = {}
    for name in STANDARD_MODEL_MODULE_FILES:
        path = package_dir / name
        if path.exists():
            sources[path] = sort_standard_file(path.read_text(encoding="utf-8"), sort_fields=name == RECORDS_FILE)
        else:
            cli_output.skip(standard_module_note(package_dir.name, name), file=name)
    return sources


def _apply(sources: dict[Path, str], *, check: bool) -> list[Path]:
    """정렬해서 달라지는 파일을 반환합니다. `check` 가 아니면 그 파일을 고쳐 씁니다."""
    changed = [path for path, source in sources.items() if path.read_text(encoding="utf-8") != source]
    for path in changed:
        if not check:
            path.write_text(sources[path], encoding="utf-8", newline="\n")
        cli_output.narrate(f"  {'needs sorting' if check else 'changed'}: {path.name}")
    if not changed:
        cli_output.narrate("  → no changes")
    return changed
