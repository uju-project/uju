"""`uju compare` 입니다. 두 산출물 폴더의 값을 비교합니다. 비교하는 규칙은 :mod:`uju.run.compare` 에 있습니다.

샤드 기록에 적힌 빌드와 모델도 나란히 출력하지만, 다르다고 실패로 판정하지는 않습니다.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from uju.plural import counted
from uju.run import compare
from uju.run.compare import AGGREGATE_RTOL, OutputResult
from uju.run.manifest import MANIFEST_FILENAME, Manifest, manifest_format_problem, read_manifest

from . import args as cli_args
from . import output as cli_output

#: 기록의 항목을 나란히 출력할 때 값 하나의 최대 길이입니다.
SHOW_WIDTH = 72


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "compare",
        help="Compare two output folders with a tolerance rule per output (value gate)",
        description=(
            "Compares by_policy, by_scenario and by_month of two output roots per run_id and policy file. By default "
            "by_policy must be byte-identical and by_scenario and by_month, which sum across policies, use a "
            "relative tolerance; when index, columns or row count differ, the outputs differ before values are "
            "read. The identity fields of the two shard.json files (build, model, widths, ranges, failed policy "
            "count) are printed side by side but are not part of the verdict; when ranges, scenario count or "
            "aggregation groups differ, the outputs share no coordinates and the comparison stops. Exit code 0 "
            "when everything is within the rule, otherwise 1. Neither the config nor the model is opened."
        ),
    )
    parser.add_argument(
        "a",
        metavar="OUT_DIR",
        help="Output root A to compare (out_dir of uju run or merge, where shard.json is)",
    )
    parser.add_argument(
        "b",
        metavar="OUT_DIR",
        help="Reference output root B; the relative tolerance is a ratio of B's values",
    )
    parser.add_argument(
        "--rtol",
        type=_tolerance,
        default=None,
        metavar="R",
        help=(
            "Relative tolerance: cells are equal when |A - B| <= atol + rtol x |B| (the meaning of numpy "
            "assert_allclose). When given, all three outputs use this rule. Default: 0 with --atol. With "
            "neither, each output uses its own rule: by_policy must be byte-identical, by_scenario and by_month "
            f"are within relative {AGGREGATE_RTOL:g}."
        ),
    )
    parser.add_argument(
        "--atol",
        type=_tolerance,
        default=None,
        metavar="A",
        help=(
            "Absolute tolerance: atol in the formula above. Use it for aggregates whose sum is near 0, where the "
            "relative ratio grows. When given, all three outputs use this rule. Default: 0 with --rtol."
        ),
    )
    cli_args.add_json_argument(
        parser,
        "the identity fields of the two shard records and, per output, the rule, largest difference, pass or fail and "
        "the row and column of the largest difference",
    )


def _tolerance(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"Not a number: {text!r}") from None
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError(f"Must be a finite number of 0 or more: {text!r}")
    return value


def run(args: argparse.Namespace) -> int:
    """두 폴더를 비교하고 종료 코드를 반환합니다. 규칙을 벗어난 산출물이 있거나 비교할 수 없으면 1 입니다."""
    a_dir = Path(args.a).expanduser().resolve()
    b_dir = Path(args.b).expanduser().resolve()
    a, b = _read_record("A", a_dir), _read_record("B", b_dir)
    print(f"A: {a_dir}")
    print(f"B: {b_dir}")
    differ = _report_records(a, b)
    if blocked := [name for name in compare.ALIGNMENT_FIELDS if name in differ]:
        reasons = "; ".join(f"{name} A {_show(differ[name][0])} / B {_show(differ[name][1])}" for name in blocked)
        raise ValueError(f"The outputs do not share coordinates to compare, so values are not read: {reasons}")

    results = compare.compare_dirs(a_dir, b_dir, a, b, rtol=args.rtol, atol=args.atol)
    if not results:
        raise ValueError("There are no outputs to compare: the two shard records share no policy file and run_id")
    for result in results:
        _report_result(result)
    failed = [result for result in results if not result.passed]
    code = 1 if failed else 0
    if failed:
        cli_output.fail(f"{len(failed)} of {len(results)} outputs are outside the rule")
    else:
        cli_output.done(f"All {len(results)} outputs are within the rule")
    if args.json:
        fields_a, fields_b = compare.identity(a), compare.identity(b)
        cli_output.emit_json(
            {
                "passed": not failed,
                "exit_code": code,
                "a": str(a_dir),
                "b": str(b_dir),
                "manifest": {name: [fields_a[name], fields_b[name]] for name in fields_a},
                "manifest_diff": differ,
                "outputs": [result.as_dict() for result in results],
            }
        )
    return code


def _read_record(label: str, folder: Path) -> Manifest:
    """산출물 폴더의 샤드 기록을 읽습니다. 다른 버전의 uju 가 쓴 기록도 읽습니다. 값은 parquet 에 있기 때문입니다."""
    if problem := manifest_format_problem(folder):
        cli_output.info(f"The shard record of {label} has an old format: {problem}. Values are compared as they are")
    try:
        return read_manifest(folder, strict=False)
    except ValueError as error:
        raise ValueError(f"Cannot read the shard record of {label}, so nothing is compared: {error}") from error
    except KeyError as error:
        raise ValueError(
            f"The shard record of {label} has no {error} entry, so nothing is compared: {folder / MANIFEST_FILENAME}\n"
            "  → Check that the `uju run` that made the output ran to the end; if not, run again with the current uju."
        ) from error


def _report_records(a: Manifest, b: Manifest) -> dict[str, list[object]]:
    """두 샤드 기록을 나란히 출력하고, 다른 항목을 `{이름: [A, B]}` 로 반환합니다."""
    fields = compare.identity(a)
    differ = compare.identity_diff(a, b)
    width = max(map(len, fields))
    print("Shard records (A, B); not part of the verdict:")
    for name, value in fields.items():
        if name in differ:
            print(f"  {name:<{width}}  differs  {' / '.join(map(_show, differ[name]))}")
        else:
            print(f"  {name:<{width}}  same  {_show(value)}")
    if differ:
        cli_output.info(f"{len(differ)} identity fields differ ({', '.join(differ)}); not part of the value verdict")
    only_a, only_b = compare.uneven_outputs(a, b)
    if only_a or only_b:
        cli_output.info(
            "Outputs in only one record are not compared. "
            f"Only in A: {', '.join(only_a) or 'none'}; only in B: {', '.join(only_b) or 'none'}"
        )
    return differ


def _show(value: object) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= SHOW_WIDTH else text[: SHOW_WIDTH - 1] + "…"


def _report_result(result: OutputResult) -> None:
    """산출물 하나의 결과를 한 줄로 출력합니다. 규칙을 벗어났으면 차이가 큰 셀도 출력합니다."""
    outcome = result.comparison
    if outcome.problem is not None:
        cli_output.error(f"{result.label} {outcome.detail}")
        return
    if result.rule.exact:
        pieces = ["byte-identical" if outcome.passed else f"{outcome.cells_outside} cells differ in bytes"]
    else:
        pieces = [
            f"max relative {outcome.max_rel:.1e}, max absolute {outcome.max_abs:.1e}",
            f"rule {result.rule.describe()}",
        ]
        if not outcome.passed:
            pieces.append(f"{outcome.cells_outside} cells outside")
    if outcome.nan_mismatches:
        pieces.append(f"{outcome.nan_mismatches} cells are NaN on one side only")
    shape = f"{counted(outcome.rows, 'row')} x {counted(outcome.columns, 'column')}"
    message = f"{result.label} {'; '.join(pieces)} ({shape})"
    if outcome.passed:
        cli_output.ok(message)
        return
    cli_output.error(message)
    if result.rounding_only:
        print(
            f"    → All differing cells are within relative {AGGREGATE_RTOL:g}. For outputs merged from runs split by "
            f"scenario, a row is a sum of shards and differs by rounding. Compare with --rtol {AGGREGATE_RTOL:g} "
            f"then. --rtol applies to all three outputs, and by_month of a run with many scenarios can need a wider "
            f"one.",
            file=sys.stderr,
        )
    for cell in outcome.worst:
        # 이름이 없는 인덱스는 값만 적습니다.
        where = ", ".join(
            str(value) if name is None else f"{name}={value}" for name, value in zip(outcome.index_names, cell.index)
        )
        print(
            f"    row ({where}), {cell.column}: A {cell.a!r}, B {cell.b!r} "
            f"(absolute {cell.abs_diff:.1e}, relative {cell.rel_diff:.1e})",
            file=sys.stderr,
        )
