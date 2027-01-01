"""`uju index` 입니다. 모델 구조의 색인만 만듭니다. 엔진을 컴파일하지 않아 `uju build` 보다 빠릅니다."""

from __future__ import annotations

import argparse

from ..config import CONFIG_FILENAME, resolve_build_dir
from . import args as cli_args
from . import output as cli_output
from .build_cmd import builder_narration


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "index",
        help="Build only the model structure index (no code generation, no coordinates)",
        epilog=(
            "For consumers that need only the index. The engine is not compiled, so it is much faster than `build`. "
            "The board (`ujuboard`) makes coordinates separately in its own copy of the model."
        ),
    )
    parser.add_argument(
        "path",
        nargs="?",
        metavar="BUILD_DIR",
        help=(f"Folder to build the index in (written to index/ under it). Default: [build] dir in {CONFIG_FILENAME}"),
    )
    parser.add_argument(
        "--products",
        default=None,
        metavar="NAME[,NAME]",
        help=("Products to index. Default: [build] products; the same name rules as `build`."),
    )


def run(args: argparse.Namespace) -> int:
    from uju.modelload import load_model

    from . import gate, target

    package_dir = target.resolve_package_dir(None, "index")
    _module, model_cls = gate.import_checked(lambda: load_model(package_dir.name, package_dir.parent))
    return index(model_cls, args)


def index(model_cls: type, args: argparse.Namespace) -> int:
    """임포트한 모델의 색인을 만듭니다."""
    from uju.build import builder, layout
    from uju.build.target import resolve_products

    from . import gate

    build_dir = resolve_build_dir(args.path, "index", "index folder path")
    products = resolve_products(cli_args.split_names(args.products))
    # 상품을 선언한 모델이면 상품을 고르지 않아도 됩니다. 모든 상품의 정의를 합친 색인이 됩니다.
    if problem := gate.undeclared_products(model_cls, products):
        raise ValueError(problem)
    with builder_narration():
        builder.index(model_cls, build_dir, products=products)
    cli_output.done(f"Built the index: {build_dir / layout.INDEX_DIRNAME}")
    return 0
