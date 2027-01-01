"""`uju data` 입니다. CSV 와 xlsx 를 키가 있는 parquet 으로 바꾸고, parquet 의 키와 컬럼을 보여 줍니다.

uju 는 parquet 의 pandas 인덱스를 표의 키로 읽습니다(:func:`uju.tables.files.parquet_keys`).
"""

from __future__ import annotations

import argparse
import re
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from uju.plural import counted

from . import args as cli_args
from . import output as cli_output

if TYPE_CHECKING:
    import pandas as pd

CSV_SUFFIXES = (".csv",)
EXCEL_SUFFIXES = (".xlsx", ".xlsm")

#: UTF-8 이고, BOM 이 있어도 읽습니다.
DEFAULT_ENCODING = "utf-8-sig"


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "data",
        help=(
            "Input data: convert CSV or xlsx to parquet with declared keys (convert), show keys, columns and dtypes of "
            "parquet (show)"
        ),
        description=(
            "The tables and policies uju reads are parquet with declared keys (keys = columns written as the pandas "
            "index). convert turns CSV or xlsx into parquet with the --keys columns as the index (without --keys "
            "for policy files), and show prints key levels, value columns, dtypes, row count and duplicate key "
            "count of parquet files as a table. Neither opens the config or the model."
        ),
    )
    actions = parser.add_subparsers(dest="action", required=True, metavar="ACTION")
    convert = actions.add_parser(
        "convert",
        help="Convert CSV or xlsx to parquet with declared keys (the --keys columns become the index)",
        description=(
            "Reads CSV or xlsx files and writes TABLE_DIR/<stem>.parquet with the --keys columns as the index (key "
            "levels). uju reads the keys of a table from the pandas metadata of the parquet file (index_columns). "
            "Without --keys the table has no keys (the form of a policy file). Values are read by the default "
            "rules of pandas, and three kinds of value that may not be what the source means are counted as "
            '[warning] and written as they were read: numeric strings that were not read as numbers ("1,000.0"), '
            'values that lost their leading zeros ("007" read as 7) and words read as empty values (NA, NULL). '
            "Existing files are not overwritten without --force. Neither the config nor the model is opened."
        ),
    )
    convert.add_argument(
        "files",
        metavar="FILE[,FILE]",
        help=(
            f"Comma-separated files to convert; extensions {', '.join(CSV_SUFFIXES + EXCEL_SUFFIXES)}. The file stem "
            "is the table name"
        ),
    )
    convert.add_argument(
        "--out",
        required=True,
        metavar="TABLE_DIR",
        help=(
            "Folder to write the parquet files to (created if missing); the folder listed in [run] table_dirs or "
            "policy_dir of uju.toml"
        ),
    )
    convert.add_argument(
        "--keys",
        default=None,
        metavar="NAME[,NAME]",
        help=(
            "Comma-separated columns that become key levels (in the key order of the table; table_lookup takes keys in "
            "this order). Names are matched case-insensitively. Default: a table without keys; omit it for "
            "policy files"
        ),
    )
    convert.add_argument(
        "--sheet",
        default=None,
        metavar="NAME",
        help="Sheet name to read from xlsx. Default: the first sheet. Not used for CSV",
    )
    convert.add_argument(
        "--encoding",
        default=DEFAULT_ENCODING,
        metavar="NAME",
        help=(
            f"Encoding of the CSV (for example cp949). Default: {DEFAULT_ENCODING} (UTF-8, BOM allowed). Not used for "
            "xlsx"
        ),
    )
    convert.add_argument(
        "--force",
        action="store_true",
        help="Overwrite parquet files that already exist. Default: stop without writing anything if any exists",
    )
    show = actions.add_parser(
        "show",
        help=(
            "Show key levels, value columns, dtypes, row count and duplicate key count of parquet files (always exits "
            "0)"
        ),
        description=(
            "Shows the keys, columns and dtypes of one parquet file (or every parquet file in a folder) as a table. "
            "Keys are read from the pandas metadata index_columns, and duplicate keys are counted by reading only the "
            "key columns (when several rows share a key, table_lookup reads the first). This is the command's answer, "
            "so it is printed with -q too, and the exit code is always 0 (1 only for an unreadable file)."
        ),
    )
    show.add_argument(
        "path",
        metavar="PATH",
        help="A parquet file, or a folder of parquet files (every *.parquet in it)",
    )
    cli_args.add_json_argument(
        show, "the path, row count, key levels, value columns (name and dtype) and duplicate key count of each file"
    )


def run(args: argparse.Namespace) -> int:
    return convert(args) if args.action == "convert" else show(args)


# =============================================================================
# convert
# =============================================================================
@dataclass(frozen=True)
class Conversion:
    """파일 하나를 변환한 표입니다."""

    source: Path
    destination: Path
    #: 키 컬럼을 인덱스로 만든 표입니다.
    frame: pd.DataFrame
    keys: list[str]
    #: 숫자로 읽지 못한 숫자 문자열입니다(:func:`numeric_strings`).
    numeric_strings: dict[str, tuple[int, str]]
    #: 빈 값으로 읽은 낱말입니다(:func:`emptied_words`).
    emptied_words: Counted
    #: 앞의 0 을 잃고 수가 된 값입니다(:func:`zero_led_numbers`).
    zero_led_numbers: Counted
    duplicate_keys: int


def convert(args: argparse.Namespace) -> int:
    sources = [Path(item).expanduser().resolve() for item in cli_args.split_names(args.files)]
    _require_convertible(sources)
    out_dir = Path(args.out).expanduser().resolve()
    destinations = [out_dir / f"{source.stem}.parquet" for source in sources]
    cli_args.refuse_overwrite(destinations, force=args.force)
    if args.sheet and any(source.suffix.lower() in CSV_SUFFIXES for source in sources):
        cli_output.info("--sheet applies to xlsx only; CSV has no sheets, so it is ignored")

    keys = cli_args.split_names(args.keys)
    # 파일을 모두 변환한 뒤에 씁니다. 하나라도 틀리면 아무것도 쓰지 않습니다.
    conversions = [
        _convert_file(source, destination, keys, sheet=args.sheet, encoding=args.encoding)
        for source, destination in zip(sources, destinations)
    ]
    out_dir.mkdir(parents=True, exist_ok=True)
    for item in conversions:
        _write(item)
    cli_output.done(f"{counted(len(conversions), 'file')}: {out_dir}")
    return 0


def _require_convertible(sources: list[Path]) -> None:
    from uju.tables.strings import fold_text

    if not sources:
        raise ValueError("No files to convert; write them as FILE[,FILE] (for example rates.csv,lapse.xlsx)")
    if missing := [str(path) for path in sources if not path.is_file()]:
        raise ValueError(f"File not found: {', '.join(missing)}")
    accepted = CSV_SUFFIXES + EXCEL_SUFFIXES
    if unsupported := [path.name for path in sources if path.suffix.lower() not in accepted]:
        raise ValueError(f"Accepted extensions are {', '.join(accepted)}: {', '.join(unsupported)}")
    # 표 이름은 대소문자를 가리지 않습니다. 대소문자를 가리지 않는 파일 시스템에서는 뒤 파일이 앞 파일을 덮어씁니다.
    by_name: dict[str, Path] = {}
    for path in sources:
        if (other := by_name.setdefault(fold_text(path.stem), path)) is not path:
            raise ValueError(f"Two files become the same table name {path.stem!r}: {other}, {path}")


def _convert_file(source: Path, destination: Path, keys: list[str], *, sheet: str | None, encoding: str) -> Conversion:
    from uju.tables.files import duplicate_key_rows

    try:
        frame = _read_source(source, sheet=sheet, encoding=encoding)
        columns = match_keys([str(column) for column in frame.columns], keys)
        emptied, zero_led = _read_differently(frame, source, sheet=sheet, encoding=encoding)
    except ValueError as error:
        raise ValueError(f"{source.name}: {error}") from error
    return Conversion(
        source,
        destination,
        frame.set_index(columns) if columns else frame,
        columns,
        numeric_strings(frame),
        emptied,
        zero_led,
        duplicate_key_rows(frame[columns]) if columns else 0,
    )


def _read_source(path: Path, *, sheet: str | None, encoding: str) -> pd.DataFrame:
    # `--help` 가 느려지지 않게 여기서 임포트합니다.
    import pandas as pd

    if path.suffix.lower() in EXCEL_SUFFIXES:
        try:
            return pd.read_excel(path, sheet_name=sheet or 0)
        except ValueError as error:
            names = ", ".join(map(str, pd.ExcelFile(path).sheet_names))
            raise ValueError(f"{error}; sheets in this file: {names}") from error
    try:
        return pd.read_csv(path, encoding=encoding)
    except UnicodeDecodeError as error:
        raise ValueError(
            f"Cannot read as {encoding}; pass the file's encoding with --encoding (CSV files from Korean Windows are "
            f"usually cp949)"
        ) from error
    except pd.errors.EmptyDataError as error:
        raise ValueError("The file is empty; it has no header row") from error


#: 원본을 글자 그대로 다시 읽을 때 한 번에 읽는 행 수입니다. 글자로 읽은 표는 수로 읽은 표보다 몇 배 큽니다.
_WRITTEN_ROWS = 200_000

#: 컬럼 이름마다 `(개수, 첫 값)` 입니다.
type Counted = dict[str, tuple[int, str]]


def _read_differently(frame: pd.DataFrame, path: Path, *, sheet: str | None, encoding: str) -> tuple[Counted, Counted]:
    """읽으면서 원본의 글자와 달라진 값을 셉니다. 빈 값으로 읽은 낱말과, 앞의 0 을 잃고 수가 된 값입니다.

    같은 원본을 글자 그대로 한 번 더 읽어 행의 순서대로 견줍니다. 견줄 컬럼(빈 값이 있는 컬럼과 수 컬럼)이 없으면 다시
    읽지 않습니다.
    """
    emptied: Counted = {}
    zero_led: Counted = {}
    if not frame.isna().any().any() and not any(_is_number_column(frame, at) for at in range(frame.shape[1])):
        return emptied, zero_led
    start = 0
    for written in _written_parts(path, sheet=sheet, encoding=encoding):
        part = frame.iloc[start : start + len(written)]
        start += len(written)
        if len(part) != len(written) or list(part.columns) != list(written.columns):
            # 두 번 읽은 표의 모양이 다르면 행을 짝지을 수 없습니다. 값은 처음 읽은 대로 쓰므로 세지 않고 넘어갑니다.
            return {}, {}
        _add_counts(emptied, emptied_words(part, written))
        _add_counts(zero_led, zero_led_numbers(part, written))
    return emptied, zero_led


def _written_parts(path: Path, *, sheet: str | None, encoding: str) -> Iterator[pd.DataFrame]:
    """원본을 글자 그대로 읽은 표를 앞에서부터 나누어 반환합니다. 빈 값은 빈 문자입니다."""
    import pandas as pd

    if path.suffix.lower() in EXCEL_SUFFIXES:
        yield pd.read_excel(path, sheet_name=sheet or 0, dtype=str, keep_default_na=False).fillna("")
        return
    with pd.read_csv(path, encoding=encoding, dtype=str, keep_default_na=False, chunksize=_WRITTEN_ROWS) as parts:
        for part in parts:
            yield part.fillna("")


def _add_counts(found: Counted, more: Counted) -> None:
    for column, (count, example) in more.items():
        seen, first = found.get(column, (0, example))
        found[column] = (seen + count, first)


def _is_number_column(frame: pd.DataFrame, at: int) -> bool:
    return frame.dtypes.iloc[at].kind in "iuf"


def match_keys(columns: list[str], keys: list[str]) -> list[str]:
    """`--keys` 의 이름에 맞는 컬럼을 찾습니다. 정확히 같은 컬럼이 없으면 대소문자를 구분하지 않고 찾습니다."""
    found: list[str] = []
    for key in keys:
        matches = [key] if key in columns else [name for name in columns if name.casefold() == key.casefold()]
        if len(matches) != 1:
            problem = "matches more than one column" if matches else "is missing"
            raise ValueError(f"Column {key!r} of --keys {problem}; columns in this file: {', '.join(columns)}")
        if matches[0] in found:
            raise ValueError(f"--keys lists {matches[0]!r} twice")
        found += matches
    return found


def numeric_strings(frame: pd.DataFrame) -> dict[str, tuple[int, str]]:
    """쉼표나 공백 때문에 숫자로 읽지 못한 값을 컬럼마다 `(개수, 첫 값)` 으로 셉니다."""
    found: dict[str, tuple[int, str]] = {}
    for column in frame.select_dtypes(exclude=["number", "bool"]).columns:
        texts = [value for value in frame[column] if isinstance(value, str) and _is_formatted_number(value)]
        if texts:
            found[str(column)] = (len(texts), texts[0])
    return found


def emptied_words(frame: pd.DataFrame, written: pd.DataFrame) -> Counted:
    """빈 값으로 읽은 낱말을 컬럼마다 셉니다. ``written`` 은 같은 행을 글자 그대로 읽은 표입니다.

    pandas 는 `NA`, `NULL`, `None`, `nan` 같은 낱말을 빈 값으로 읽습니다. 상품 부호가 `NA` 이면 그 계약의 필드가 빈 문자가
    됩니다. 두 표는 행과 컬럼의 순서로 짝짓습니다. 인덱스는 읽는 방법에 따라 다를 수 있습니다.
    """
    found: Counted = {}
    for at, column in enumerate(frame.columns):
        texts = written.iloc[:, at]
        words = texts[frame.iloc[:, at].isna().to_numpy() & (texts.str.strip() != "").to_numpy()]
        if len(words):
            found[str(column)] = (len(words), words.iloc[0])
    return found


#: 앞에 0 을 적은 정수입니다. `007`, `-01` 이 그렇고 `0` 과 `0.5` 는 아닙니다.
_ZERO_LED = re.compile(r"\s*[+-]?0\d+\s*")


def zero_led_numbers(frame: pd.DataFrame, written: pd.DataFrame) -> Counted:
    """앞에 적은 0 을 잃고 수가 된 값을 컬럼마다 셉니다. `007` 을 7 로 읽은 값입니다."""
    found: Counted = {}
    for at, column in enumerate(frame.columns):
        if not _is_number_column(frame, at):
            continue
        texts = written.iloc[:, at]
        digits = texts[texts.str.fullmatch(_ZERO_LED).to_numpy()]
        if len(digits):
            found[str(column)] = (len(digits), digits.iloc[0])
    return found


def _is_formatted_number(text: str) -> bool:
    """쉼표와 앞뒤 공백을 지워야 숫자가 되는 문자열인지입니다. `"1,000.0"` 이 그렇습니다."""
    digits = text.replace(",", "").strip()
    if digits == text:
        return False
    try:
        float(digits)
    except ValueError:
        return False
    return True


def _write(item: Conversion) -> None:
    """변환한 표를 저장하고 사용자가 확인해야 할 값을 알립니다."""
    for column, (count, example) in item.numeric_strings.items():
        cli_output.warn(
            f"{item.source.name} column {column!r}: {count} numeric strings not read as numbers (for example "
            f"{example!r}) were left as they are. If they must be numbers, remove separators and spaces in the source"
        )
    for column, (count, example) in item.emptied_words.items():
        cli_output.warn(
            f"{item.source.name} column {column!r}: {counted(count, 'value was', 'values were')} read as empty (for "
            f"example {example!r}). Words such as NA, NULL, None and nan are read as empty values. If they are codes, "
            "write them another way in the source"
        )
    for column, (count, example) in item.zero_led_numbers.items():
        cli_output.warn(
            f"{item.source.name} column {column!r}: "
            f"{counted(count, 'value with leading zeros was', 'values with leading zeros were')} read as "
            f"{'a number' if count == 1 else 'numbers'} (for example {example!r} as {int(example)}). If they are "
            "codes, the zeros are lost; to keep them as text, write the parquet file with pandas (reading that "
            "column with dtype=str)"
        )
    _warn_duplicate_keys(item.source.name, item.duplicate_keys)
    item.frame.to_parquet(item.destination)
    cli_output.narrate(
        f"  {item.source.name} → {item.destination.name}: {counted(len(item.frame), 'row')}, "
        f"keys {', '.join(item.keys) or 'none'}, {counted(len(item.frame.columns), 'value column')}"
    )


def _warn_duplicate_keys(name: str, count: int) -> None:
    if count:
        cli_output.warn(f"{name}: {counted(count, 'row shares', 'rows share')} a key; table_lookup reads the first row")


# =============================================================================
# show
# =============================================================================
@dataclass(frozen=True)
class TableShape:
    """parquet 파일의 행 수와 컬럼입니다. 컬럼은 `(이름, 자료형)` 입니다."""

    path: Path
    rows: int
    keys: list[tuple[str, str]]
    columns: list[tuple[str, str]]
    duplicate_keys: int

    @classmethod
    def read(cls, path: Path) -> TableShape:
        from pyarrow import parquet

        from uju.tables.files import duplicate_key_rows, parquet_keys

        schema = parquet.read_schema(path)
        declared = parquet_keys(schema)
        types = {name: str(schema.field(name).type) for name in schema.names}
        if declared.numbers is not None:
            # 컬럼 없이 적은 정수 키입니다.
            keys, duplicates = [(declared.names[0], "int64")], 0
        else:
            keys = [(label, types[field]) for label, field in zip(declared.names, declared.fields)]
            # pandas 메타데이터를 무시하고 읽어야 키가 인덱스가 아니라 컬럼이 됩니다.
            frame = parquet.read_table(path, columns=list(declared.fields)).to_pandas(ignore_metadata=True)
            duplicates = duplicate_key_rows(frame) if keys else 0
        columns = [(name, types[name]) for name in declared.value_fields]
        return cls(path, parquet.read_metadata(path).num_rows, keys, columns, duplicates)

    def as_dict(self) -> dict[str, object]:
        return {
            "path": str(self.path),
            "rows": self.rows,
            "keys": [{"name": name, "dtype": dtype} for name, dtype in self.keys],
            "columns": [{"name": name, "dtype": dtype} for name, dtype in self.columns],
            "duplicate_keys": self.duplicate_keys,
        }


def show(args: argparse.Namespace) -> int:
    path = Path(args.path).expanduser().resolve()
    if not path.exists():
        raise ValueError(f"Not found: {path}")
    files = sorted(path.glob("*.parquet")) if path.is_dir() else [path]
    if not files:
        raise ValueError(f"The folder has no parquet files: {path}")
    shapes = [_read_shape(file) for file in files]
    for shape in shapes:
        _print_shape(shape)
    if args.json:
        cli_output.emit_json({"files": [shape.as_dict() for shape in shapes]})
    return 0


def _read_shape(path: Path) -> TableShape:
    from pyarrow import ArrowInvalid

    try:
        return TableShape.read(path)
    except (ArrowInvalid, OSError) as error:
        raise ValueError(f"{path}: cannot read as parquet: {error}") from error


def _print_shape(shape: TableShape) -> None:
    print(shape.path)
    print(
        f"  {counted(shape.rows, 'row')}, {counted(len(shape.keys), 'key')}, "
        f"{counted(len(shape.columns), 'value column')}, {counted(shape.duplicate_keys, 'duplicate key')}"
    )
    if not shape.keys:
        print(
            "  no keys; this table cannot be looked up by key (policy files have this form). For a table, write the "
            "keys with `uju data convert --keys`"
        )
    width = max((len(name) for name, _dtype in shape.keys + shape.columns), default=0)
    for kind, columns in (("key  ", shape.keys), ("value", shape.columns)):
        for name, dtype in columns:
            print(f"  {kind}  {name:<{width}}  {dtype}")
    _warn_duplicate_keys(shape.path.name, shape.duplicate_keys)
