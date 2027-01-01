"""`uju build` 입니다. 모델을 실행할 수 있는 빌드 폴더를 만듭니다."""

from __future__ import annotations

import argparse
import contextlib
import os
from collections.abc import Iterator
from types import ModuleType

from ..config import CONFIG_FILENAME, resolve_build_dir
from . import args as cli_args
from . import output as cli_output


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "build",
        help="Build the artifacts that run the model",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=f"""\
Output variables are defined in [[run.vars]] of {CONFIG_FILENAME} in the work
folder. The build folder is created if missing, so there is nothing to prepare.

  Example {CONFIG_FILENAME}:
    [[run.vars]]
    name = "reserve"
    range = {{ start = 0, end = 10, step = 1 }}

    [[run.vars]]
    name = "pv_benefits"
    times = [0, 3, 6, 9, 12]""",
    )
    parser.add_argument(
        "path",
        nargs="?",
        metavar="BUILD_DIR",
        help=(
            f"Folder to write the build to (for example data/model; created if missing). Default: [build] dir in "
            f"{CONFIG_FILENAME}"
        ),
    )
    parser.add_argument(
        "--products",
        default=None,
        metavar="NAME[,NAME]",
        help=(
            "For a model whose definitions differ per product (@case), which products to build. Names are the ones "
            "the model declares in products of uju_spec; case is ignored, and with several, comma-separated, "
            "the script chooses per policy. Default: [build] products. A model that uses products must have "
            "them in the CLI option or the config entry, because a graph that overlays all products gives a "
            "program that no policy actually follows."
        ),
    )
    cli_args.add_vars_argument(parser)


def run(args: argparse.Namespace) -> int:
    from uju.modelload import load_model

    from . import gate, target

    package_dir = target.resolve_package_dir(None, "build")
    return build(*gate.import_checked(lambda: load_model(package_dir.name, package_dir.parent)), args)


def build(module: ModuleType, model_cls: type, args: argparse.Namespace) -> int:
    """임포트한 모델을 빌드합니다."""
    # 파서가 이 모듈을 임포트하므로, 분석기와 numpy 를 임포트하는 모듈은 실행할 때 임포트합니다.
    from uju.build import builder, vars
    from uju.build.target import resolve_products

    from . import gate

    build_dir = resolve_build_dir(args.path, "build")
    products = resolve_products(cli_args.split_names(args.products))
    gate.require_products(model_cls, products)
    # 빌드에는 이름만 필요합니다. 모델이 출력 목록을 선언했으면 기록 변수가 없어도 빌드합니다.
    outputs = vars.record_names(vars.configured_vars(args.vars, required=False))
    with builder_narration():
        builder.run(
            module, model_cls, build_dir, outputs=outputs, products=products, vars_source=vars.vars_source(args.vars)
        )
    cli_output.done(f"Created the build folder: {build_dir}")
    return 0


@contextlib.contextmanager
def builder_narration() -> Iterator[None]:
    """`-q` 면 이 블록에서 빌드 모듈이 출력하는 진행 상황을 없앱니다. 빌드 모듈은 진행 상황만 stdout 으로 출력합니다."""
    if not cli_output.is_quiet():
        yield
        return
    with open(os.devnull, "w", encoding="utf-8") as sink, contextlib.redirect_stdout(sink):
        yield
