r"""`plan` 태스크입니다. 작업을 구간으로 나누고, 실행 태스크들이 함께 쓸 빌드를 준비합니다.

작업 폴더의 `uju.toml` 과 계약 파일은 `uju run` 과 같은 함수로 읽으므로, 상대 경로의 기준, 오류의 문구, 구간을 나누는
규칙이 `uju -C <작업 폴더> run` 과 같습니다. 사용자의 신원으로 실행해야 작업 폴더를 읽고 산출물 폴더에 쓸 수 있습니다.

빌드는 이 노드의 로컬 캐시에서 찾고, 없으면 거기에 빌드합니다. 그런 다음 산출물 폴더의 `build\` 로 복사합니다. 모든
노드가 그 폴더를 `uju run --build-dir` 로 쓰므로 노드마다 빌드하지 않습니다.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from uju import config
from uju.build.target import resolve_model_source
from uju.cli import output
from uju.cli.target import job_build
from uju.configcheck import require_known_entries
from uju.plural import counted, listed
from uju.run import slices
from uju.run.job import root_job

from .. import paths
from ..errors import ClusterError
from .buildfolder import DIRNAME, BuildFolder

#: `plan` 의 출력을 적는 파일의 이름입니다. 실행 래퍼가 먼저 만들므로 산출물 폴더가 비어 있는지 볼 때 뺍니다.
_LOG_NAME = paths.task_log("", "plan", 0)


def plan(work_dir: Path, out_dir: Path, *, pieces: int, job_id: int, force: bool) -> dict:
    """작업 폴더의 실행 설정으로 구간을 나누고, 조정자에 보고할 결과를 반환합니다.

    결과의 모양은 :class:`ujucluster.coordinator.progress.Plan` 입니다. 나눌 수 없으면 이유를 담은 예외를 발생시킵니다.
    `force` 가 아니면 비어 있지 않은 산출물 폴더에 쓰지 않습니다.
    """
    _open_work_dir(work_dir)
    job = root_job()
    total = _policy_count(job.get("policy_dir"))
    policies = slices.resolve_slice(job.get("policies"), total, "policies")
    scenarios = slices.resolve_slice(job.get("scenarios"), job.get("num_scenarios", 1), "scenarios")
    axis, spans = slices.plan_axis(policies, scenarios, pieces)
    build_dir = _build_into(_claim_out_dir(out_dir, job_id, force=force))
    output.done(f"{counted(len(spans), 'piece')} ({axis} axis), {counted(total, 'policy')}")
    output.narrate(f"  Run tasks use the build of this job: {build_dir}")
    return {
        "axis": axis,
        "slices": [list(span) for span in spans],
        "policies": list(policies),
        "scenarios": list(scenarios),
        "build_dir": str(build_dir),
    }


def _open_work_dir(work_dir: Path) -> None:
    """작업 폴더의 설정을 읽게 하고, `uju run` 이 거절할 설정이면 빌드하기 전에 중단합니다.

    여기서 중단하면 작업의 빌드와 구간이 정해지지 않으므로, 설정을 고친 뒤 `requeue` 하면 `plan` 부터 다시 실행합니다.
    정의에 없는 항목을 지나치면 `plan` 은 기본값으로 빌드해 성공하고, 실행 태스크만 계속 실패합니다.
    """
    config_path = work_dir / config.CONFIG_FILENAME
    try:
        config_path.open("rb").close()
    except FileNotFoundError:
        raise ClusterError(f"The work folder has no {config_path.name}: {config_path}") from None
    except PermissionError:
        raise ClusterError(f"No permission to read {config_path.name}: {config_path}") from None
    config.set_app_root(work_dir)
    require_known_entries()
    if resolve_model_source() is None:
        raise ClusterError(
            f"No model found to run: {config_path}\n"
            "  → Set [model] path to the model folder, or put the model package directly under the work folder."
        )


def _policy_count(policy_dir: str | None) -> int:
    """계약 폴더에 있는 계약의 수입니다."""
    if policy_dir is None or not Path(policy_dir).is_dir():
        raise ClusterError(f"[run] policy_dir is missing or not a folder: {policy_dir}")
    total = slices.total_rows(slices.policy_row_counts(slices.policy_files(policy_dir)))
    if not total:
        raise ClusterError(f"The policy files hold no policies: {policy_dir}")
    return total


def _claim_out_dir(out_dir: Path, job_id: int, *, force: bool) -> Path:
    """산출물 폴더를 이 작업의 것으로 만들고, 빌드를 복사할 폴더를 반환합니다. 다른 결과가 있으면 중단합니다."""
    build = BuildFolder(out_dir, job_id)
    reusable = build.is_usable()
    expected = {_LOG_NAME, DIRNAME} if reusable else {_LOG_NAME}
    leftovers = sorted(path.name for path in out_dir.iterdir() if path.name not in expected) if out_dir.exists() else []
    if not force and leftovers:
        raise _not_empty(out_dir, leftovers)
    if not build.claim(force=force):
        raise _not_empty(out_dir, [DIRNAME])
    if reusable:
        build.remove_staging()
    return build.path


def _not_empty(out_dir: Path, leftovers: list[str]) -> ClusterError:
    return ClusterError(
        f"The output folder is not empty: {out_dir} ({listed(leftovers)})\n"
        "  → Give another output folder, or submit with --force to overwrite."
    )


def _build_into(folder: Path) -> Path:
    """이 작업의 빌드를 `folder` 에 복사하고 그 폴더를 반환합니다."""
    try:
        return job_build(str(folder))
    except shutil.Error as error:
        raise ClusterError(_describe_copy_failure(error)) from error


def _describe_copy_failure(error: shutil.Error) -> str:
    """복사하지 못한 첫 파일과 나머지의 수입니다. `shutil.Error` 의 문구는 파일마다 이유를 담아 수천 자가 됩니다."""
    [(_source, target, reason), *others] = error.args[0]
    more = f" and {len(others)} more" if others else ""
    return f"Cannot copy a file: {target} ({reason}){more}"
