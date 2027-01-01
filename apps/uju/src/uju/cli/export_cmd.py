"""`uju export` 입니다. 산출물을 Excel 이나 CSV 로 저장합니다.

샤드 기록에 적힌 산출물만 저장합니다. 같은 폴더에 남아 있는 이전 실행의 파일은 저장하지 않습니다.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

from uju.plural import counted
from uju.run.manifest import read_manifest
from uju.run.outputs import declared_outputs, output_path, output_stems

from . import args as cli_args
from . import output as cli_output

if TYPE_CHECKING:
    import pandas as pd

EXCEL_SUFFIX = ".xlsx"
CSV_SUFFIX = ".csv"

#: Excel 시트 이름의 최대 길이와, 시트 이름에 쓸 수 없는 문자입니다.
SHEET_NAME_LIMIT = 31
_SHEET_FORBIDDEN = re.compile(r"[\[\]:*?/\\]")

#: 한국어 Windows 의 Excel 은 BOM 이 있어야 CSV 를 UTF-8 로 읽습니다.
CSV_ENCODING = "utf-8-sig"


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "export",
        help="Export outputs to CSV/Excel (run outputs, not variable values of the board)",
        description=(
            "Writes by_policy, by_scenario and by_month of an output root in the form the extension of --out FILE "
            "chooses: .xlsx is one workbook with a sheet per output (<run_id>.<policy file>.<output>), .csv is "
            "one file per output. Only outputs listed in the shard record (shard.json) are written, old parquet "
            "files outside the record are ignored, and the index (aggregation groups, policy_id, scenario_id, "
            "month) becomes columns. Existing files are not overwritten without --force. Neither the config nor "
            "the model is opened. It shares a name with `ujuboard export` but has another target: the board "
            "exports variable values computed again on the Python path, this command exports run outputs."
        ),
    )
    parser.add_argument(
        "out_dir",
        metavar="OUT_DIR",
        help=(
            "Output root to export (out_dir of uju run or merge, where shard.json is). Only outputs listed in the "
            "record are exported"
        ),
    )
    parser.add_argument(
        "--out",
        required=True,
        metavar="FILE",
        help=(
            f"File to write. The extension chooses the form: {EXCEL_SUFFIX} is one workbook with a sheet per output "
            f"(<run_id>.<policy file>.<output>), {CSV_SUFFIX} is one file per output, "
            f"<stem>.<run_id>.<policy file>.<output>.csv (in the same folder). Other extensions are not accepted"
        ),
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite files that already exist. Default: stop without writing anything if any exists",
    )


class Output(NamedTuple):
    """저장할 산출물 하나입니다."""

    #: 시트와 CSV 파일의 이름에 쓰는 `<run_id>.<계약 파일>.<종류>` 입니다.
    label: str
    source: Path

    def read(self) -> pd.DataFrame:
        """산출물을 읽고 인덱스를 컬럼으로 바꿉니다."""
        # pandas 를 임포트하는 모듈이라 `--help` 가 느려지지 않게 여기서 임포트합니다.
        from uju.tables.files import read_parquet_frame

        return read_parquet_frame(self.source).reset_index()


def run(args: argparse.Namespace) -> int:
    out_dir = Path(args.out_dir).expanduser().resolve()
    out_file = Path(args.out).expanduser().resolve()
    suffix = out_file.suffix.lower()
    if suffix not in (EXCEL_SUFFIX, CSV_SUFFIX):
        raise ValueError(
            f"The extension of --out must be {EXCEL_SUFFIX} or {CSV_SUFFIX}: {out_file.name!r}. "
            f"{EXCEL_SUFFIX} is one workbook, {CSV_SUFFIX} is one file per output"
        )
    try:
        manifest = read_manifest(out_dir)
    except ValueError as error:
        raise ValueError(f"Cannot read the shard record, so nothing is exported: {error}") from error
    outputs = [
        Output(f"{run_id}.{stem}.{part}", output_path(out_dir, run_id, stem, part))
        for run_id, stem, part in declared_outputs(manifest)
    ]
    if not outputs:
        raise ValueError("There are no outputs to export: the shard record lists no policy files")
    if missing := [str(output.source) for output in outputs if not output.source.is_file()]:
        raise ValueError(
            f"{len(missing)} outputs listed in the shard record are missing; the run stopped before it finished or "
            f"files were moved: {', '.join(missing)}"
        )
    if suffix == EXCEL_SUFFIX:
        destinations = [out_file]
    else:
        destinations = [out_file.with_name(f"{out_file.stem}.{output.label}{CSV_SUFFIX}") for output in outputs]
    cli_args.refuse_overwrite(destinations, force=args.force)

    print(f"Outputs: {out_dir}")
    print(
        f"Shard record: run_id {list(manifest.run_ids)}, policy files {list(output_stems(manifest))}, {len(outputs)} "
        f"outputs"
    )
    if manifest.failed:
        cli_output.info(f"{len(manifest.failed)} failed policies; their rows in by_policy are empty (NaN)")
    out_file.parent.mkdir(parents=True, exist_ok=True)
    if suffix == EXCEL_SUFFIX:
        _write_workbook(outputs, out_file)
        cli_output.done(f"1 file: {out_file}")
    else:
        _write_csv_files(outputs, destinations)
        cli_output.done(f"{counted(len(destinations), 'file')}: {out_file.parent}")
    return 0


def _write_workbook(outputs: list[Output], out_file: Path) -> None:
    import pandas as pd

    names = sheet_names([output.label for output in outputs])
    with pd.ExcelWriter(out_file, engine="openpyxl") as writer:
        for output in outputs:
            frame = output.read()
            sheet = names[output.label]
            frame.to_excel(writer, sheet_name=sheet, index=False)
            renamed = "" if sheet == output.label else f" (sheet name {sheet!r})"
            cli_output.narrate(f"  {output.label}: {_shape(frame)}{renamed}")
    for label, sheet in names.items():
        if sheet != label:
            cli_output.info(
                f"Sheet name {label!r} breaks Excel's rules (31 characters, no []:*?/\\), so it was shortened to "
                f"{sheet!r}"
            )


def _write_csv_files(outputs: list[Output], destinations: list[Path]) -> None:
    for output, path in zip(outputs, destinations):
        frame = output.read()
        frame.to_csv(path, index=False, encoding=CSV_ENCODING)
        cli_output.narrate(f"  {output.label}: {_shape(frame)} → {path.name}")


def _shape(frame: pd.DataFrame) -> str:
    return f"{counted(len(frame), 'row')} x {counted(len(frame.columns), 'column')}"


def sheet_names(labels: list[str]) -> dict[str, str]:
    """산출물 이름마다 Excel 시트의 이름을 정합니다. 쓸 수 없는 문자는 `_` 로 바꾸고, 줄여서 겹치면 번호를 붙입니다."""
    names: dict[str, str] = {}
    for label in labels:
        base = _SHEET_FORBIDDEN.sub("_", label)[:SHEET_NAME_LIMIT]
        name, counter = base, 2
        while name in names.values():
            suffix = f"~{counter}"
            name, counter = base[: SHEET_NAME_LIMIT - len(suffix)] + suffix, counter + 1
        names[label] = name
    return names
