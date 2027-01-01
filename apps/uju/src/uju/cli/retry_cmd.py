"""`uju retry` 입니다. 산출물 폴더의 실패한 계약만 다시 계산해 그 폴더에 반영합니다.

실패한 계약의 목록은 샤드 기록의 `failed_policies` 에서 읽고, 빌드는 작업 폴더의 설정으로 고릅니다. run_id 마다 한 번씩
차례로 실행합니다. 한 run_id 에서만 실패한 계약을 다른 run_id 에서도 계산하면 이미 더한 값을 한 번 더 더하기 때문입니다.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path
from typing import Any

from uju.build.layout import BuildFacts
from uju.config import require_config_file
from uju.configcheck import require_known_entries
from uju.plural import counted
from uju.run.job import assemble_job
from uju.run.manifest import EXIT_PARTIAL, MANIFEST_FILENAME, FailedPolicy, Manifest, read_manifest

from . import args as cli_args
from . import output as cli_output
from .report import report_manifest
from .run_cmd import launch_runner, runner_script


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "retry",
        help="Rerun only the failed policies and repair the output folder",
        description=(
            "Computes again only the policies listed under failed_policies in the output folder (where shard.json is) "
            "and repairs that folder in place: NaN rows of by_policy get values, by_scenario and by_month get the "
            "share of those policies, and policies that succeed leave the record. The build is chosen from the "
            "cache by a fingerprint of the model (--model > [model] path > the model package directly under the "
            "work folder), the recorded variables in shard.json of the folder, and [build]; the model and config "
            "must match the run that made the shard to pass the build comparison in the record. The run inputs "
            "come from [run] as in `uju run`, but nothing starts if they differ from the record in scenario "
            "count, horizon, axes, parameters, aggregation groups, build or model. The record decides the "
            "policies, and it runs as one serial process. "
            f"Exit code: 0 when all succeed, {EXIT_PARTIAL} when some policies fail again."
        ),
    )
    parser.add_argument(
        "out_dir",
        metavar="OUT_DIR",
        help="Output folder to repair (where shard.json is; a shard folder or a merged folder).",
    )
    parser.add_argument(
        "--out",
        metavar="OUT_DIR",
        default=None,
        help=(
            "Leave the target folder as it is and repair a copy written to this folder. Default: repair the target "
            "folder in place."
        ),
    )
    cli_args.add_cache_dir_argument(parser)
    cli_args.add_no_build_argument(parser)


def run(args: argparse.Namespace) -> int:
    from . import target

    require_config_file()
    require_known_entries()
    chosen = target.resolve_retry_target(args)
    return retry(chosen.build_dir, args.out_dir, args.out)


def retry(build_dir: str | Path, target: str, out_dir: str | None = None) -> int:
    """실패한 계약을 다시 계산합니다. `out_dir` 을 주면 대상 폴더를 두고 그 사본을 고칩니다.

    종료 코드는 모두 성공하면 0, 다시 실패한 계약이 있으면 :data:`uju.run.manifest.EXIT_PARTIAL` 입니다.
    """
    # 파서가 이 모듈을 임포트하므로, numpy 를 임포트하는 모듈은 실행할 때 임포트합니다.
    from uju.run.patch import apply_patch, failed_rows, plan_patch, require_fixable
    from uju.run.retry import RETRY_DIRNAME, clear_retry, keep_retry_log

    folder = Path(target).expanduser().resolve()
    manifest = _read_target(folder)
    require_fixable(manifest)
    if out_dir is not None and out_dir.strip():
        folder = _copy_target(folder, manifest, Path(out_dir).expanduser().resolve())
        manifest = read_manifest(folder)
    rows_by_run = failed_rows(manifest)
    if not rows_by_run:
        cli_output.skip(f"There are no failed policies to rerun: {manifest.path}")
        return 0
    count = sum(len(found) for rows in rows_by_run.values() for found in rows.values())
    files = {stem for rows in rows_by_run.values() for stem in rows}
    cli_output.narrate(
        f"Retry: {count} failed coordinates (run_id {list(rows_by_run)}, {len(files)} files): {manifest.path}"
    )

    script = runner_script(build_dir)
    patch_dir = folder / RETRY_DIRNAME
    clear_retry(patch_dir)
    job = _prepare_job(build_dir, manifest, patch_dir)
    retried = succeeded = written = 0
    refailed: list[FailedPolicy] = []
    for run_id, rows in rows_by_run.items():
        if len(rows_by_run) > 1:
            cli_output.narrate(f"  run_id {run_id}: {counted(sum(map(len, rows.values())), 'policy')}")
        code = launch_runner(script, {**job, "run_ids": [run_id], "policy_rows": rows})
        if code not in (0, EXIT_PARTIAL):
            cli_output.fail(
                f"The retry run ended with code {code}; nothing is applied and the patch folder is kept: {patch_dir}"
            )
            return code
        try:
            plan = plan_patch(manifest, read_manifest(patch_dir))
            written += apply_patch(folder, patch_dir, plan)
        except (ValueError, FileNotFoundError) as error:
            raise ValueError(f"{error}\n  → Nothing was applied. The patch folder is kept: {patch_dir}") from error
        retried += plan.retried
        succeeded += plan.succeeded
        refailed += plan.patch.failed
        # run_id 하나를 반영할 때마다 기록도 고치므로, 도중에 중단해도 폴더의 산출물과 기록은 서로 맞습니다.
        manifest = plan.manifest
        keep_retry_log(patch_dir, folder, run_id if len(rows_by_run) > 1 else None)
        shutil.rmtree(patch_dir, ignore_errors=True)

    cli_output.done(
        f"Retried {retried}: {succeeded} succeeded, {len(refailed)} failed again ({counted(written, 'file')} repaired) "
        f"→ {folder}"
    )
    report_manifest(
        manifest,
        folder,
        failed=(
            f"{counted(len(refailed), 'policy')} failed again; their coordinates are still NaN in by_policy and left "
            f"out of the aggregates. List: failed_policies in {folder / MANIFEST_FILENAME} (exit code {EXIT_PARTIAL})"
        ),
    )
    for item in refailed:
        print(f"  {item.stem} policy_id={item.policy_id}: {item.detail or item.error}", file=sys.stderr)
    return EXIT_PARTIAL if refailed else 0


def _read_target(folder: Path) -> Manifest:
    """대상 폴더의 기록을 읽습니다. 이전 재시도가 고친 파일을 옮기다 중단했으면 먼저 마저 옮깁니다."""
    from uju.run.patch import finish_patch
    from uju.run.retry import RETRY_DIRNAME

    manifest = read_manifest(folder)
    if manifest.patch:
        raise ValueError(f"This is a patch record, not an output folder to repair: {manifest.path}")
    if finish_patch(folder, folder / RETRY_DIRNAME):
        cli_output.info(f"Finished moving the files the last retry left half moved: {folder}")
        return read_manifest(folder)
    return manifest


def _copy_target(folder: Path, manifest: Manifest, copy: Path) -> Path:
    from uju.run.retry import copy_outputs

    if copy.is_relative_to(folder):
        raise ValueError(
            f"--out is the folder to repair or is inside it: {copy}\n"
            "  → Pass another folder, or drop --out to repair in place."
        )
    copied = copy_outputs(folder, manifest, copy)
    cli_output.narrate(f"Copy: {folder} → {copy} ({counted(copied, 'file')})")
    return copy


def _prepare_job(build_dir: str | Path, manifest: Manifest, patch_dir: Path) -> dict[str, Any]:
    """대상과 같은 구간과 기록 변수로 실행 입력을 만들고 점검합니다. 빌드나 실행 입력이 대상의 기록과 다르면
    `ValueError` 입니다.

    결과를 반영할 때도 같은 비교를 하지만(:func:`uju.run.patch.plan_patch`) 그때는 이미 계산이 끝난 뒤입니다.
    """
    from uju.run.patch import require_same_computation
    from uju.run.retry import expected_manifest

    from . import gate

    overrides = {
        "policies": manifest.policies,
        "scenarios": manifest.scenarios,
        "vars": manifest.vars,
        "out_dir": str(patch_dir),
    }
    job = assemble_job(build_dir, overrides) | {"quiet": cli_output.is_quiet()}
    facts = BuildFacts.of(build_dir)
    gate.gate(job, facts)
    require_same_computation(manifest, expected_manifest(job, facts, manifest))
    cli_output.ok("the run inputs, build and model match the shard record")
    return job
