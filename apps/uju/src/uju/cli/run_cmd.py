"""`uju run` 입니다. 실행 입력을 만들어 점검하고, 빌드 폴더의 `main.py` 를 하위 프로세스로 실행합니다.

`--jobs` 를 주면 샤드로 나눠 워커 여럿이 계산합니다(:mod:`uju.run.parallel`). 주지 않으면 프로세스 하나로 계산합니다.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from uju.build import layout
from uju.config import CONFIG_FILENAME, app_root, require_config_file
from uju.configcheck import require_known_entries
from uju.plural import counted
from uju.run.job import assemble_job, slice_overrides
from uju.run.launch import run_script
from uju.run.manifest import EXIT_PARTIAL, read_manifest

from . import args as cli_args
from . import output as cli_output
from .report import report_manifest, tables_read_note


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "run",
        help=(
            "Compute the model and write outputs; the model is found in the cache by fingerprint (built if missing), "
            "or --build-dir names a build folder to run as it is"
        ),
        description=(
            f"Takes [run] of {CONFIG_FILENAME} in the work folder, applies the arguments of this run on top to get "
            "the run inputs, and runs main.py of the build folder, feeding them through stdin. The run inputs "
            "never become a file, so the build folder holds only generated files. The model is looked up as "
            "--model > [model] path > the model package directly under the work folder, and a combination that "
            "runs for the first time is built once and cached."
        ),
    )
    parser.add_argument(
        "--build-dir",
        dest="build_dir",
        metavar="BUILD_DIR",
        default=None,
        help=(
            "Run a build folder made by `uju build` as it is. It skips the cache and takes precedence over --model "
            "and [model] path. Default: find the model and choose from the cache."
        ),
    )
    cli_args.add_vars_argument(parser)
    cli_args.add_cache_dir_argument(parser)
    cli_args.add_no_build_argument(parser)
    parser.add_argument(
        "--policies",
        metavar="START:STOP",
        default=None,
        help=(
            "Policy range this run takes (0-based, half-open, for example 0:10000). Policy numbers are global "
            "numbers over the parquet files of policy_dir joined in file name order. "
            "An empty side is an open end (10000: / :10000). "
            f"Default: [run] policies in {CONFIG_FILENAME}, or else everything."
        ),
    )
    parser.add_argument(
        "--scenarios",
        metavar="START:STOP",
        default=None,
        help=(
            "Scenario range this run takes (0-based, half-open, for example 0:100). "
            f"Default: [run] scenarios in {CONFIG_FILENAME}, or else everything."
        ),
    )
    parser.add_argument(
        "--out",
        metavar="OUT_DIR",
        default=None,
        help=(
            "Output root folder. Each shard must be written to its own folder to be merged later with `uju merge`. "
            f"Default: [run] out_dir in {CONFIG_FILENAME}."
        ),
    )
    cli_args.add_jobs_argument(
        parser,
        "Cuts the range into small shards, hands them one at a time to N long-lived workers and merges the result "
        "itself (policy axis first, scenario axis when there are too few policies). A slow worker gets fewer shards, "
        "and once no shards are left, a shard that still runs long is also given to an idle worker. Without N it is "
        "min(cores, available memory x 0.9 / estimate per worker), where the estimate per worker is a base of about "
        "0.7 GiB plus the size of one policy's data in this run (proportional to the scenario count, taken from the "
        "build facts). The chosen number and the reason are reported. Default: nothing is split and the run is one "
        "serial process.",
    )
    parser.add_argument(
        "--keep-parts",
        action="store_true",
        help=(
            "Keep the shard folders of --jobs (parts/) after the merge (default: delete). The per-policy worker logs "
            "stay in worker-logs/<worker>.log either way."
        ),
    )
    parser.add_argument(
        "--chunk-size",
        dest="chunk_size",
        type=int,
        default=None,
        metavar="N",
        help=(
            "Size of the shard --jobs hands to a worker at a time: the number of items on the split axis (policies "
            "on the policy axis). Default: the range divided by workers x 12 on the policy axis (at least 1), one "
            "per worker on the scenario axis. Values are not affected: only the summation order of by_scenario "
            "and by_month changes, so those totals differ by rounding that grows with the number of values added "
            "(compare with uju compare --rtol)."
        ),
    )


def run(args: argparse.Namespace) -> int:
    from . import target

    require_config_file()
    require_known_entries()
    chosen = target.resolve_run_target(args)
    return run_build(
        chosen.build_dir,
        overrides={**slice_overrides(args.policies, args.scenarios, args.out), "vars": chosen.variables},
        jobs=args.jobs,
        keep_parts=args.keep_parts,
        chunk_size=args.chunk_size,
        rerun=rerun_words(args),
    )


def rerun_words(args: argparse.Namespace) -> tuple[str, ...]:
    """이번 실행과 같은 빌드와 설정으로 다시 실행할 명령의 앞부분입니다. 구간과 `--out` 은 넣지 않습니다.

    모델이나 설정이 다르면 다시 계산한 샤드를 `uju merge` 가 받지 않습니다. 경로는 절대 경로로 적어 어느 폴더에서 붙여
    넣어도 됩니다.
    """
    words = ["uv", "run", "uju", "-C", str(app_root())]
    if args.model_dir:
        words += ["--model", str(Path(args.model_dir).expanduser().resolve())]
    words.append("run")
    if args.build_dir:
        words += ["--build-dir", str(Path(args.build_dir).expanduser().resolve())]
    if args.vars:
        words += ["--vars", args.vars]
    if args.cache_dir:
        words += ["--cache-dir", str(Path(args.cache_dir).expanduser().resolve())]
    return tuple(words)


def run_build(
    build_dir: str | Path,
    overrides: Mapping[str, object] | None = None,
    jobs: int | None = None,
    keep_parts: bool = False,
    chunk_size: int | None = None,
    rerun: Sequence[str] = ("uv", "run", "uju", "run"),
) -> int:
    """빌드 폴더를 실행하고 종료 코드를 반환합니다. `rerun` 은 :func:`rerun_words` 입니다."""
    # 파서가 이 모듈을 임포트하므로, numpy 를 임포트하는 모듈은 실행할 때 임포트합니다.
    from uju.run import preflight

    from . import gate

    started = time.perf_counter()
    script = runner_script(build_dir)
    job = assemble_job(build_dir, overrides) | {"quiet": cli_output.is_quiet()}
    facts = layout.BuildFacts.of(build_dir)
    gate.gate(job, facts)
    # 실행기가 로그를 열기 전에 만듭니다. 만들 수 없는 자리면 여기서 멈춰 `[failed]` 한 줄이 됩니다.
    Path(job["out_dir"]).mkdir(parents=True, exist_ok=True)
    code = None
    if jobs is not None and (workers := cli_args.resolve_jobs(jobs, preflight.worker_bytes(job, facts))) > 1:
        from uju.run.parallel import run_parallel

        code = run_parallel(
            script, workers, job, keep_parts=keep_parts, chunk_size=chunk_size, narrate=_narrate_now, rerun=rerun
        )
    if code is None:
        code = launch_runner(script, job)
    if code in (0, EXIT_PARTIAL):
        _report_outputs(Path(job["out_dir"]), job["table_dirs"], started)
    return code


def runner_script(build_dir: str | Path) -> Path:
    """빌드 폴더의 `main.py` 입니다. 이 uju 로 실행할 수 없는 폴더면 이유를 출력하고 종료합니다."""
    if reason := layout.rejection(build_dir):
        raise SystemExit(reason)
    return Path(build_dir) / layout.RUNNER_FILENAME


def launch_runner(script: Path, job: Mapping[str, Any]) -> int:
    """`main.py` 를 실행하고 종료 코드를 반환합니다."""
    _narrate_now(f"Running: {script}")
    return run_script(script, job)


def _narrate_now(text: str) -> None:
    """버퍼에 두지 않고 바로 출력합니다. 하위 프로세스의 출력과 순서가 바뀌지 않게 합니다."""
    cli_output.narrate(text)
    sys.stdout.flush()


def _report_outputs(out_dir: Path, table_dirs: Sequence[str], started: float) -> None:
    """산출물의 문제를 알리고 결과를 한 줄로 출력합니다. 수는 샤드 기록에서 읽습니다."""
    manifest = read_manifest(out_dir)
    report_manifest(manifest, out_dir)
    cli_output.info(tables_read_note(manifest, table_dirs))
    cli_output.done(
        f"{counted(sum(share.count for share in manifest.files), 'policy')}, {len(manifest.failed)} failed, "
        f"outputs {out_dir}, {time.perf_counter() - started:.1f}s"
    )
