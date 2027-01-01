"""`ujuboard export` 입니다. 서버를 시작하지 않고 모델을 계산해 변수의 값을 CSV 로 씁니다."""

from __future__ import annotations

import argparse
from pathlib import Path

from uju.build.vars import VARS_FROM_CLI, VARS_FROM_CONFIG
from uju.cli.args import split_names
from uju.cli.output import done, info, narrate
from uju.plural import counted

from ..errors import BoardError
from . import target


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "export",
        help="Export variable values to CSV (does not start the server)",
        description=(
            "Compute the model and write variable values to CSV without starting the server. The inputs come from "
            "the view file, or else from [run] in the work folder's uju.toml, and the tables are the originals: "
            "tables edited on the board and Run tab values the board remembers are not used."
        ),
    )
    target.add_target_argument(parser)
    parser.add_argument(
        "--out",
        required=True,
        metavar="FILE",
        help=(
            "CSV path to write. The file is long-format (variable,field,t,index,value), so it can be joined with "
            "other tables that use the same columns to compare numbers."
        ),
    )
    parser.add_argument(
        "--vars",
        default=None,
        metavar="NAME[,NAME]",
        help=(
            "Variables to compute and export (comma-separated). Variables they depend on are computed too, so list "
            "only the ones to check. Default: compute_vars in the view file, or else [[run.vars]] in the work "
            "folder's uju.toml; with neither, everything is computed."
        ),
    )


def _note_what_is_left_out(edited: list[str], remembered: list[str], *, from_view: bool) -> None:
    """보드의 「계산」과 값이 달라지는 까닭을 알립니다. 보기 파일로 연 보드도 기억한 값은 쓰지 않습니다."""
    if edited:
        info(
            f"The export computes with the original tables, not with the {counted(len(edited), 'table')} edited on "
            f"the board: {', '.join(edited)}. To export with the edits, apply them to the originals on the board first."
        )
    if remembered and not from_view:
        info(
            f"The export reads the inputs from [run] in uju.toml, not the Run tab values the board remembers: "
            f"{', '.join(remembered)}."
        )


def run(args: argparse.Namespace) -> int:
    """보기 파일이나 `uju.toml` 의 실행 입력과 원본 표로 계산합니다. 보드가 이 PC 에 둔 고친 표와 기억한 값은 쓰지 않습니다.

    모델이 모르는 변수 이름이 있으면 계산하지 않고 `BoardError` 입니다.
    """
    from ..graph.export import write_values_csv
    from ..runtime.board import BoardRuntime, kept_on_this_pc

    model, view = target.open_target(args.view)
    narrate(f"Model: {model.model_dir} ({model.version or 'no version'})")
    board = BoardRuntime(model, view=view)
    _note_what_is_left_out(*kept_on_this_pc(model), from_view=view is not None)
    board.check_run_inputs()
    given = split_names(args.vars)
    if unknown := board.unknown_names(given) if given else board.unknown_compute_vars():
        source = VARS_FROM_CLI if given else "compute_vars in the view file" if view is not None else VARS_FROM_CONFIG
        raise BoardError(f"{source} has variable names the model does not know: {', '.join(unknown)}")
    if given:
        board.save_inputs({"compute_vars": given})
    names = board.compute_names()
    if names == []:
        raise BoardError(
            "There are no variables to compute, or none is in the graph of the current product (--vars, compute_vars "
            "in the view file, or [[run.vars]] in uju.toml).\n"
            "  → Pass the variables to export with `--vars NAME[,NAME]`."
        )
    if names is None:
        narrate("No variables to compute are set, so everything is computed. Pass --vars to export only some.")
    else:
        narrate(f"{counted(len(names), 'variable')} to compute: {', '.join(names)}")
    board.compute()
    count = write_values_csv(Path(args.out), board.computed_values(names), names)
    done(f"Saved {counted(count, 'row')} to {args.out}.")
    return 0
