"""`uju check` 가 모델을 임포트하기 전에 하는 점검들입니다. 설정과 폴더와 parquet 메타데이터만 봅니다."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from uju import config, modelpackage, publish
from uju.build import vars as build_vars
from uju.plural import counted
from uju.run import job as runjob
from uju.run.groups import GroupTable
from uju.run.preflight import GroupMemory
from uju.tables import files as tablefiles

from .. import gate
from .. import output as cli_output
from .lines import emit


@dataclass(frozen=True)
class RunInputs:
    """작업 폴더의 `[run]` 과 기록 변수입니다. 점검마다 다시 읽지 않도록 한 번 읽어 넘깁니다."""

    #: 작업 폴더의 `[run]`. 읽지 못했으면 비어 있습니다.
    job: dict[str, Any]
    #: `[run]` 을 읽었는지. 읽지 못한 이유는 설정 파일 점검이 이미 보고했습니다.
    job_read: bool
    #: 기록 변수 `(이름, 저장 시점)`. `[[run.vars]]` 가 틀렸으면 비어 있습니다.
    outputs: tuple[tuple[str, int], ...]
    #: `[[run.vars]]` 가 없거나 틀렸으면 그 이유.
    vars_problem: str | None

    @classmethod
    def read(cls) -> RunInputs:
        job: dict[str, Any] = {}
        job_read = False
        try:
            job, job_read = runjob.root_job(), True
        except Exception:
            pass
        outputs: tuple[tuple[str, int], ...] = ()
        problem = None
        try:
            outputs = tuple(build_vars.configured_vars())
        except ValueError as error:
            problem = str(error).splitlines()[0]
        return cls(job, job_read, outputs, problem)

    @property
    def names(self) -> tuple[str, ...]:
        """기록 변수의 이름들입니다."""
        return tuple(build_vars.record_names(self.outputs))


def report_publication(package_dir: Path) -> bool:
    """발행한 모델이면 폴더가 발행한 그대로인지 봅니다. 발행 명세가 없는 개발 폴더에서는 출력하지 않습니다."""
    model_root = package_dir.parent
    manifest = model_root / publish.MANIFEST_FILENAME
    try:
        publication = publish.verify(model_root, package_dir, modelpackage.hash_sources(package_dir))
    except publish.PublishError as error:
        cli_output.error(str(error), path=str(manifest))
        return False
    if publication is not None:
        emit("ok", f"{publication.describe()}  ({manifest})", prefix="", path=str(manifest))
    return True


def report_missing_inputs(inputs: RunInputs) -> bool:
    """`uju run` 을 실행하기에 부족한 실행 입력을 보고합니다.

    `uju init` 을 막 실행한 사용자에게는 할 일의 목록입니다.
    """
    path = config.config_path()
    if not path.is_file() or not inputs.job_read:
        return True
    try:
        has_vars = bool(config.run_vars())
    except ValueError:
        return True
    with cli_output.check_section("run_inputs"):
        return gate.report_run_inputs(inputs.job, has_vars, path)


def report_inputs(inputs: RunInputs) -> bool:
    """기록 변수의 문법, 표의 중복 키, 집계 그룹을 봅니다."""
    with cli_output.check_section("build_vars"):
        report_build_vars(inputs)
    with cli_output.check_section("table_keys"):
        report_table_keys(inputs.job)
    with cli_output.check_section("group_by"):
        return _report_group_by(inputs)


def report_build_vars(inputs: RunInputs) -> None:
    """`[[run.vars]]` 의 문법을 봅니다. 적지 않은 것은 :func:`report_missing_inputs` 가 보고합니다."""
    if inputs.outputs:
        cli_output.ok(
            f"[[run.vars]] {counted(len(inputs.names), 'recorded variable')} at "
            f"{counted(len(inputs.outputs), 'save point')}",
            variables=len(inputs.names),
            outputs=len(inputs.outputs),
        )
    elif config.run_vars():
        cli_output.error(inputs.vars_problem)


def report_table_keys(job: dict[str, Any]) -> None:
    """같은 키가 여러 행에 있는 표를 알립니다. 어느 경로로 계산하든 첫 행을 읽으므로 오류는 아닙니다."""
    dirs = [folder for folder in job.get("table_dirs", []) if Path(folder).is_dir()]
    if not dirs:
        return
    counts = tablefiles.duplicate_key_counts(dirs)
    for name, count in sorted(counts.items()):
        cli_output.info(
            f"Table {name!r} has {count} duplicate keys; the first row is read", table=name, duplicates=count
        )
    if not counts:
        # 앞 폴더가 가린 파일은 실행이 읽지 않는 파일이라 세지 않습니다.
        cli_output.ok(f"{counted(len(tablefiles.first_table_files(dirs)), 'table')}, no duplicate keys")


def _report_group_by(inputs: RunInputs) -> bool:
    """`[run] group_by` 의 컬럼이 계약 파일에 있고, 집계 배열이 메모리에 들어가는지 봅니다."""
    job = inputs.job
    columns = job.get("group_by")
    if not columns:
        return True
    if "policy_dir" not in job:
        cli_output.info(
            "There is no policy_dir to compare [run] group_by with. `uju run` checks it in the build folder."
        )
        return True
    try:
        groups = GroupTable.build(columns, runjob.job_policy_files(job))
    except ValueError as error:
        cli_output.error(str(error))
        return False
    return gate.report_groups(
        GroupMemory(groups, job.get("num_scenarios", 1), job.get("projection_months", 0), inputs.outputs)
    )
