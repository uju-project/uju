"""`serve` 와 `export` 가 여는 대상입니다.

보기 파일을 주면 그 파일의 모델을, 주지 않으면 `uju` 와 같은 모델을 엽니다.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from uju.cli.output import narrate
from uju.configcheck import require_known_entries

from ..errors import BoardError
from ..runtime import snapshot, viewfile


def add_target_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "view",
        nargs="?",
        metavar="FILE",
        help=(
            f"View file (*{viewfile.SUFFIX}) to open. The board opens with the model folder and run inputs written in "
            "it. Default: the model folder of --model, or else [model] path in the work folder's uju.toml, or else "
            "the model package directly under the work folder (same order as uju)."
        ),
    )


def open_target(view_path: str | None) -> tuple[snapshot.ModelSnapshot, viewfile.ViewFile | None]:
    """모델 사본과 보기 파일입니다. 사본의 색인은 보드가 모델을 import 할 때와 같은 시나리오 폭과 축으로 만듭니다.

    `uju.toml` 에 모르는 항목이 있거나, 상품이 있는 모델인데 `[build] products` 가 없으면 사본을 만들기 전에
    `ValueError` 입니다. 큰 모델의 사본을 만드는 데 수십 초가 걸립니다.
    """
    from uju.cli.gate import require_products

    view = _read_view(view_path) if view_path else None
    if view is None:
        require_known_entries()
    model_dir = view.model if view else snapshot.resolve_model_folder()

    def announce(entry: Path) -> None:
        narrate(f"Copying the model and building its index (once per model): {model_dir} → {entry}")

    run_inputs = view.inputs if view else None
    return snapshot.prepare(model_dir, run_inputs=run_inputs, check_model=require_products, on_build=announce), view


def _read_view(path: str) -> viewfile.ViewFile:
    if not viewfile.is_view_file(path):
        raise BoardError(
            f"Not a view file (*{viewfile.SUFFIX}): {path}\n  → Pass a model folder with `--model <folder>`."
        )
    return viewfile.read(path)
