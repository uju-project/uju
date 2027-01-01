"""`submit` 명령입니다. 작업 하나를 조정자에 제출합니다(HPC Pack 의 job submit)."""

from __future__ import annotations

import argparse
import time

from uju.cli import output
from uju.cli.args import add_jobs_argument, add_json_argument, split_names
from uju.run.manifest import EXIT_PARTIAL

from ..client import Client
from ..paths import is_same_folder
from ..states import JOB_ENDED, PRIORITY_NAMES, JobState
from .common import client_from, job_summary, with_out_dir

#: `submit --wait` 가 상태를 조회하는 간격(초)입니다.
WAIT_INTERVAL = 10.0

#: 끝난 작업의 상태와 `submit --wait` 의 종료 코드입니다. 일부 계약이 실패한 작업은 `uju run` 과 같은 3 입니다.
EXIT_CODES = {
    JobState.FINISHED: 0,
    JobState.PARTIAL: EXIT_PARTIAL,
    JobState.FAILED: 1,
    JobState.CANCELED: 1,
}


def register(sub: argparse._SubParsersAction) -> None:
    """`submit` 의 서브파서를 만듭니다."""
    submit = sub.add_parser(
        "submit",
        help="Submit a job (job submit in HPC Pack)",
        description=(
            "Runs the computation that uju.toml of the work folder defines, spread over several nodes. Nodes, under "
            "the user's identity, split it into pieces (plan), run the pieces (run) and merge them into the output "
            "root (merge). plan chooses the build once per job (building it if the combination runs for the first "
            "time), puts it in build under the output root, and the nodes use it."
        ),
    )
    submit.add_argument("work_dir", metavar="WORK_DIR", help="Work folder that holds uju.toml (UNC path)")
    submit.add_argument(
        "--out",
        metavar="OUT_DIR",
        default="",
        help="Output root. Default: <WORK_DIR>\\out ([run] out_dir of uju.toml is not used).",
    )
    submit.add_argument("--name", metavar="NAME", default="", help="Job name. Default: the name of the work folder.")
    submit.add_argument(
        "--node-count",
        type=int,
        default=0,
        metavar="N",
        help="Number of nodes to use at once. Default: the number of --nodes; without both, the command stops.",
    )
    submit.add_argument(
        "--nodes",
        metavar="NAME[,NAME]",
        default="",
        help=(
            "Assign only to these nodes. The submission is rejected if a name is not an approved node. Default: any "
            "approved node."
        ),
    )
    submit.add_argument(
        "--pieces", type=int, default=0, metavar="N", help="Number of pieces. Default: the number of nodes."
    )
    add_jobs_argument(
        submit,
        "Number of workers inside a node (uju run -j on the node). Default, also without a value: the node decides.",
    )
    submit.add_argument("--no-merge", action="store_true", help="Do not merge the piece outputs. Default: merge.")
    submit.add_argument("--force", action="store_true", help="Proceed even if the output folder is not empty.")
    submit.add_argument(
        "--priority",
        default="Normal",
        metavar="NAME",
        help=f"Priority ({', '.join(PRIORITY_NAMES)}). Default: Normal.",
    )
    submit.add_argument(
        "--notify",
        action="store_true",
        help="Send a mail when the job ends. The coordinator needs mail settings.",
    )
    submit.add_argument(
        "--wait", action="store_true", help="Wait until the job ends and return the result as the exit code."
    )
    add_json_argument(submit, "the submitted job")


def run(args: argparse.Namespace) -> int:
    """작업을 제출합니다. `--wait` 이면 끝날 때까지 기다리고 작업의 결과를 종료 코드로 반환합니다."""
    client = client_from(args)
    with output.json_output(args.json):
        job = client.post("/api/jobs", _job_spec(args))
        if not args.out:
            _warn_unused_out_dir(args.work_dir, job)
        if job["state"] == JobState.CREDENTIAL_REQUIRED:
            output.warn(f"{job['message']}\n  → Register the credential with `ujucluster creds set`.")
        if args.wait:
            try:
                job = _wait(client, job)
            except KeyboardInterrupt:
                _report_interrupted(job)
                return output.EXIT_INTERRUPTED
        exit_code = EXIT_CODES.get(job["state"], 0)
        if args.json:
            output.emit_json({"job": job, "exit_code": exit_code})
        elif args.wait:
            _report_end(job)
        else:
            output.done(with_out_dir(job))
    return exit_code


def _job_spec(args: argparse.Namespace) -> dict:
    """조정자에 보내는 작업입니다. 모양은 :class:`ujucluster.coordinator.jobs.JobSpec` 입니다."""
    return {
        "work_dir": args.work_dir,
        "out_dir": args.out,
        "name": args.name,
        "node_count": args.node_count,
        "nodes": split_names(args.nodes),
        "pieces": args.pieces,
        "jobs": args.jobs or 0,
        "merge": not args.no_merge,
        "force": args.force,
        "priority": args.priority,
        "notify": args.notify,
    }


def _warn_unused_out_dir(work_dir: str, job: dict) -> None:
    """작업 폴더의 `uju.toml` 에 적힌 `[run] out_dir` 이 이 작업의 산출물 폴더와 다르면 알립니다.

    조정자는 작업 폴더를 읽지 않으므로 산출물 폴더의 기본값은 언제나 `<작업 폴더>\\out` 입니다. 알리지 않으면 `uju run`
    의 결과가 있는 `out_dir` 을 이번 결과로 읽을 수 있습니다.
    """
    configured = _configured_out_dir(work_dir)
    if not configured or is_same_folder(configured, job["out_dir"]):
        return
    output.warn(
        f"Outputs go to {job['out_dir']}. [run] out_dir ({configured}) in uju.toml of the work folder is not used.\n"
        f"  → To write to that folder, run `ujucluster cancel {job['id']}` and submit again with --out '{configured}'."
    )


def _configured_out_dir(work_dir: str) -> str | None:
    """작업 폴더의 `[run] out_dir` 입니다. 설정을 읽지 못하면 `None` 입니다. 그 이유는 `plan` 이 알립니다."""
    from uju import config
    from uju.run.job import root_job

    try:
        config.set_app_root(work_dir)
        return root_job().get("out_dir")
    except (OSError, ValueError, SystemExit):
        return None
    finally:
        config.set_app_root(None)


# =============================================================================
# --wait
# =============================================================================


def _wait(client: Client, job: dict) -> dict:
    """작업이 끝날 때까지 조회합니다. 요약이나 메시지가 바뀌면 출력합니다."""
    summary, message = "", job["message"]
    while job["state"] not in JOB_ENDED:
        if job_summary(job) != summary:
            summary = job_summary(job)
            output.narrate(summary)
        if job["message"] != message:
            message = job["message"]
            if message:
                output.warn(message)
        time.sleep(WAIT_INTERVAL)
        job = client.get(f"/api/jobs/{job['id']}")
    return job


def _report_end(job: dict) -> None:
    """끝난 작업의 결과를 출력합니다. 실패하거나 취소된 작업은 이유를 `[failed]` 로 출력합니다."""
    if job["state"] in (JobState.FAILED, JobState.CANCELED):
        lines = [job_summary(job)]
        if job["message"]:
            lines.append(f"  {job['message']}")
        if job["state"] == JobState.FAILED:
            lines.append(f"  → Check the task output with `ujucluster show {job['id']} --log`.")
        output.fail("\n".join(lines))
        return
    if job["state"] == JobState.PARTIAL:
        output.warn(
            f"Some policies failed in job {job['id']}.\n"
            f"  → Recompute only the failed policies with `ujucluster retry {job['id']}`."
        )
    output.done(with_out_dir(job))


def _report_interrupted(job: dict) -> None:
    """Ctrl-C 로 끝낸 것은 이 명령뿐이라고 알립니다. 작업이 취소된 줄 알고 다시 제출하지 않게 합니다."""
    output.fail(
        "Stopped waiting on Ctrl-C. The job is not canceled and continues on the coordinator.\n"
        f"  Check the state: `ujucluster show {job['id']}`\n"
        f"  Cancel: `ujucluster cancel {job['id']}`"
    )
