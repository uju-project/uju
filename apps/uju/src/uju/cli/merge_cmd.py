"""`uju merge` 입니다. 나눠 실행한 산출물을 하나로 합칩니다.

샤드의 구간은 각 폴더의 샤드 기록에서 읽습니다. 빠진 구간이 있으면 합치지 않습니다. 빠진 채 합치면 합계가 작아졌다는
것을 알 수 없기 때문입니다. 전체의 일부만 합치려면 `--policies` 나 `--scenarios` 로 그 구간을 지정합니다. 합친 폴더의
기록에도 그 구간을 적으므로, 결과를 다시 더 큰 구간으로 합칠 수 있습니다.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from uju.plural import counted
from uju.run.manifest import EXIT_PARTIAL, clear_manifest, read_manifest
from uju.run.outputs import expand_inputs
from uju.run.plan import plan_merge
from uju.run.slices import format_slice, parse_slice

from . import args as cli_args
from . import output as cli_output
from .report import report_manifest


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "merge",
        help="Merge outputs of split runs",
        description=(
            "Merges output folders of runs split with `uju run --policies` / `--scenarios` into one. What to merge and "
            "how is read from shard.json in each folder; when the shards do not cover everything, it stops without "
            "merging."
        ),
    )
    parser.add_argument(
        "inputs",
        nargs="+",
        metavar="OUT_DIR",
        help=(
            "Output root folders to merge (out_dir of uju run, where shard.json is). A folder without shard.json is "
            "searched for folders that have one, and all of them are taken. You can pass the whole parts/ "
            "folder left by `uju run --jobs`."
        ),
    )
    parser.add_argument(
        "--out",
        required=True,
        metavar="OUT_DIR",
        help="Folder to write the merged result to (created if missing)",
    )
    parser.add_argument(
        "--policies",
        metavar="START:STOP",
        default=None,
        help=(
            "Target policy range (0-based, half-open). Declare it when the shards are meant to cover this range "
            "rather than everything. The merge record keeps this range too. Default: everything."
        ),
    )
    parser.add_argument(
        "--scenarios",
        metavar="START:STOP",
        default=None,
        help="Target scenario range (0-based, half-open). Default: everything.",
    )
    cli_args.add_json_argument(parser, "the merged shards, covered ranges, failed policy count and output location")


def run(args: argparse.Namespace) -> int:
    """샤드를 합치고 종료 코드를 반환합니다. 실패한 계약이 있는 샤드를 합쳤으면 `EXIT_PARTIAL` 입니다."""
    # pandas 를 임포트하는 모듈이라 `--help` 가 느려지지 않게 여기서 임포트합니다.
    from uju.run import merging

    inputs = expand_inputs([Path(text).expanduser().resolve() for text in args.inputs])
    out_dir = Path(args.out).expanduser().resolve()
    if out_dir in inputs:
        raise ValueError(f"--out is the same as an input folder: {out_dir}")
    manifests = [read_manifest(folder) for folder in inputs]
    plan = plan_merge(
        manifests,
        policies=parse_slice(args.policies, "--policies") if args.policies else None,
        scenarios=parse_slice(args.scenarios, "--scenarios") if args.scenarios else None,
    )
    cli_output.narrate(f"{counted(len(inputs), 'shard')} → {out_dir}")
    for folder, manifest in zip(inputs, manifests):
        cli_output.narrate(
            f"  {folder}: policies {format_slice(manifest.policies)}, scenarios {format_slice(manifest.scenarios)}"
        )

    # 이전 기록을 먼저 지웁니다. 도중에 중단했을 때 이전 기록이 일부만 덮어쓴 산출물을 가리키지 않게 합니다.
    clear_manifest(out_dir)
    written = merging.merge(inputs, plan, out_dir, cli_output.narrate)
    path = plan.manifest.write(out_dir)
    cli_output.done(f"Saved {counted(written, 'file')}, shard record: {path}")
    report_manifest(plan.manifest, out_dir)

    code = EXIT_PARTIAL if plan.manifest.failed else 0
    if args.json:
        cli_output.emit_json(
            {
                "exit_code": code,
                "out_dir": str(out_dir),
                "manifest": str(path),
                "files_written": written,
                "inputs": [
                    {
                        "path": str(folder),
                        "policies": list(manifest.policies),
                        "scenarios": list(manifest.scenarios),
                        "failed_policy_count": len(manifest.failed),
                    }
                    for folder, manifest in zip(inputs, manifests)
                ],
                "policies": list(plan.manifest.policies),
                "scenarios": list(plan.manifest.scenarios),
                "num_scenarios": plan.manifest.num_scenarios,
                "run_ids": list(plan.manifest.run_ids),
                "failed_policy_count": len(plan.manifest.failed),
                # 일부 좌표에서만 실패한 계약의 수입니다. 0 이 아니면 `uju retry` 로 고칠 수 없습니다.
                "half_aggregate_policy_count": len(plan.manifest.partly_failed),
                "horizon_cut": plan.manifest.horizon_cut,
                "axis_cut": plan.manifest.axis_cut,
                "nonfinite_policies": plan.manifest.nonfinite_policies,
            }
        )
    return code
