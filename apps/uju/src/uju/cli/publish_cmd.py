"""`uju publish` 입니다. 모델 패키지를 검사하고 버전 폴더에 복사합니다. 복사와 명세는 :mod:`uju.publish` 가 합니다.

`uju build` 가 거부하는 모델은 여기서도 거부합니다. 빌드할 때 어느 상품을 고르더라도 통과하도록 모델이 선언한 상품을
모두 검사합니다. 표는 작업 폴더의 설정이 정하므로 검사하지 않습니다.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from uju import modelload, modelpackage, publish
from uju.build import cache as buildcache
from uju.modelpackage import VERSION_ATTRIBUTE
from uju.plural import counted
from uju.publish import Publication
from uju.spec import model_spec
from uju.timeaxis import describe_span

from . import output as cli_output


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "publish",
        help="Put the model package in a version folder (immutable copy + publish.json)",
        description=(
            "Copies the package of a model project (--model, or the work folder when omitted) to "
            "<__version__>/<package>/ under --out and writes publish.json with a fingerprint per file. uju.toml "
            "is not read and nothing is compiled; the first run builds once. The version is __version__ in the "
            "package's __init__.py and publishing does not stamp it: raise it, commit, then publish. [model] "
            "path in the uju.toml of a run folder points to that version folder."
        ),
    )
    parser.add_argument(
        "--out",
        required=True,
        metavar="MODEL_ROOT",
        help=(
            f"Publish root. <version>/<package>/ and <version>/{publish.MANIFEST_FILENAME} are created under it. "
            "The <version> folder may already exist, and other files in it are not touched. It stops if any of "
            "the package, notes or manifest already exists. There is no --force."
        ),
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help=(
            "Check only, without writing. Runs every gate and prints what would be written where. Default: really copy."
        ),
    )


def run(args: argparse.Namespace) -> int:
    from . import target

    package_dir = target.resolve_project_dir("publish")
    version = publish.read_version(package_dir)
    # 마지막에 출력하는 `[model] path` 는 다른 작업 폴더의 uju.toml 에 붙여 넣는 값이라 절대 경로로 만듭니다.
    out_root = Path(os.path.abspath(Path(args.out).expanduser()))
    final = publish.target_dir(out_root, version)

    cli_output.narrate("=" * 60)
    cli_output.narrate("uju model publish")
    cli_output.narrate("=" * 60)
    cli_output.narrate(f"  Package: {package_dir.name}  ({package_dir})")
    cli_output.narrate(f"  Version: {version}  ({VERSION_ATTRIBUTE})")
    cli_output.narrate(f"  Target: {final}")

    # 모델을 임포트하기 전에 금방 끝나는 검사를 먼저 합니다.
    publish.check_target(final, package_dir.name)
    if final.is_dir():
        kept = sum(1 for _ in final.iterdir())
        cli_output.narrate(f"  The version folder already exists. The {kept} other entries in it are not touched.")
    notes = publish.read_release_notes(package_dir.parent, version)
    lines = notes.splitlines()
    cli_output.narrate(f'  Notes: "{lines[0]}" in {publish.CHANGELOG_FILENAME} ({counted(len(lines), "line")})')

    _stage("[1/3] Checking the model...")
    _check_model(package_dir, version)

    _stage("[2/3] Computing fingerprints...")
    sources = modelpackage.hash_sources(package_dir)
    manifest = publish.make_publication(package_dir, version, sources, buildcache.uju_source_digest(), notes)
    cli_output.narrate(f"  {counted(len(sources), 'file')}, fingerprint {manifest.digest}")
    _report_git(manifest)

    _stage("[3/3] Copying...")
    if args.check:
        cli_output.skip(f"--check, so nothing is written. Output path: {final}")
        return 0
    placed = publish.place(package_dir, out_root, manifest, notes)
    cli_output.narrate("")
    cli_output.done(f"Published: {placed}")
    print("  Value to write in the uju.toml of a work folder:")
    print("    [model]")
    print(f"    path = '{placed}'")
    return 0


def _stage(title: str) -> None:
    cli_output.narrate("")
    cli_output.narrate(title)
    cli_output.narrate("-" * 40)


def _check_model(package_dir: Path, version: str) -> None:
    """모델을 임포트해 빌드와 같은 검사를 합니다. 규칙을 어긴 모델이면 중단합니다."""
    from uju.build import contract

    from . import gate

    # uju.toml 을 읽지 않으므로 축의 폭은 모델이 선언한 기본값입니다.
    module, model_cls = gate.import_checked(lambda: modelload.import_model(package_dir.name, package_dir.parent))
    # 버전을 두 번 대입한 패키지는 파일에서 읽은 버전과 임포트한 버전이 다릅니다.
    imported = getattr(module, VERSION_ATTRIBUTE, None)
    if imported != version:
        raise ValueError(
            f"{VERSION_ATTRIBUTE} differs between the file ({version!r}) and the import result ({imported!r})."
        )
    spec = model_spec(model_cls)
    views = contract.analyzers(model_cls, spec.products or (None,))
    names = set().union(*(view.attributes for view in views))
    products = f", {counted(len(spec.products), 'product')}" if spec.products else ""
    cli_output.narrate(f"  Model attributes: {len(names)}{products}")
    contract.validate_span(model_cls, views)
    if spec.origin_point is not None or spec.end_point is not None:
        cli_output.narrate(
            f"  Computation range: {describe_span(spec.origin_point, spec.end_point)}, "
            f"time axis length {spec.calc_end_max or 'projection_months'}"
        )


def _report_git(manifest: Publication) -> None:
    if not manifest.git_commit:
        cli_output.narrate("  git: none (outside a repository, or git is not installed)")
        return
    dirty = "  (uncommitted changes)" if manifest.git_dirty else ""
    cli_output.narrate(f"  git: {manifest.git_commit[:12]}{dirty}")
    if manifest.git_dirty:
        cli_output.warn(
            "The package folder has uncommitted changes, so this release matches no commit. The manifest records "
            "it as dirty."
        )
