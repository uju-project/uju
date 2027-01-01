"""실행 입력이 갖춰졌는지, 저장 시점이 시간 축 안인지 판정합니다."""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from uju.configcheck import escaped_path_hint, has_escaped_controls
from uju.plural import counted

from ..job import REQUIRED_SCALARS
from ..slices import policy_files


@dataclass(frozen=True)
class InputProblem:
    """실행 입력에서 빠지거나 틀린 항목 하나입니다."""

    #: 설정 키(`run.valuation_year`, `run.table_dirs`, `run.vars`).
    key: str
    #: 무엇이 빠졌고 무엇을 적어야 하는지 설명한 문구.
    message: str
    #: 폴더가 없거나 비었으면 그 경로.
    path: str | None = None


def _shown(folder: str) -> str:
    """메시지에 적을 경로입니다. 경로에 탭이나 줄바꿈이 있으면 메시지가 여러 줄로 갈리므로 `repr` 로 적습니다."""
    return repr(folder) if has_escaped_controls(folder) else folder


def missing_table_dirs(job: Mapping[str, object]) -> Iterator[InputProblem]:
    """`[run] table_dirs` 에 적었지만 없는 폴더들입니다.

    대개 경로 오타입니다. 그대로 실행하면 그 폴더를 건너뛰고 뒤 폴더의 표로 계산하므로 실행하기 전에 중단합니다. 빈
    폴더는 이번 달에 바꿀 표가 없다는 뜻일 수 있어 문제로 보지 않습니다.
    """
    for folder in map(str, job.get("table_dirs") or ()):
        if not Path(folder).is_dir():
            yield InputProblem(
                "run.table_dirs",
                f"A folder of [run] table_dirs does not exist: {_shown(folder)}; put the table parquet files there or "
                f"fix [run] table_dirs{escaped_path_hint(folder)}",
                folder,
            )


def blocked_out_dir(job: Mapping[str, object]) -> Iterator[InputProblem]:
    """출력 폴더의 자리나 그 위의 경로에 파일이 있으면 그 문제입니다. 폴더를 만들 수 없어 실행을 시작하지 못합니다.

    실행이 쓰는 폴더의 문제라서 :func:`missing_inputs` 에 넣지 않습니다. 그 목록은 출력 폴더를 쓰지 않는 보드도 읽습니다.
    """
    if not job.get("out_dir"):
        return
    folder = Path(str(job["out_dir"]))
    nearest = next((path for path in (folder, *folder.parents) if path.exists()), None)
    if nearest is not None and not nearest.is_dir():
        yield InputProblem(
            "run.out_dir",
            f"The output folder cannot be created because this path is a file: {_shown(str(nearest))}; give another "
            "folder in [run] out_dir or with --out",
            str(folder),
        )


def missing_inputs(job: Mapping[str, object], has_vars: bool, config_path: Path) -> Iterator[InputProblem]:
    """`uju run` 을 실행하기에 부족한 실행 입력들입니다. 설정과 폴더만 봅니다.

    `uju init` 으로 만든 작업 폴더에서는 이 목록이 사용자가 채울 항목의 목록이 됩니다. ``job`` 은 설정된 항목만 담은
    실행 입력입니다(:func:`uju.run.job.root_job`).
    """
    where = f"under [run] in {config_path}"
    for key, example, meaning in REQUIRED_SCALARS:
        if job.get(key) is None:
            yield InputProblem(
                f"run.{key}", f"[run] {key} is not set; write it {where}, as in `{key} = {example}` ({meaning})"
            )
    if not job.get("table_dirs"):
        yield InputProblem(
            "run.table_dirs",
            f"[run] table_dirs is not set; write it {where}, as in `table_dirs = ['data/tables']` "
            "(a list of folders with table parquet files, relative to the work folder)",
        )
    yield from missing_table_dirs(job)
    if problem := _policy_dir_problem(job.get("policy_dir"), where):
        yield problem
    if not has_vars:
        yield InputProblem(
            "run.vars",
            f"[[run.vars]] is not set; write a recorded variable block in {config_path}: "
            '`[[run.vars]]`, `name = "reserve"`, `times = [0]`',
        )


def _policy_dir_problem(value: object, where: str) -> InputProblem | None:
    """계약 폴더를 적지 않았거나, 그 폴더가 없거나, 그 안에 계약 파일이 없으면 그 문제입니다."""
    key = "run.policy_dir"
    if not value:
        return InputProblem(
            key,
            f"[run] policy_dir is not set; write it {where}, as in `policy_dir = 'data/policies'` "
            "(the folder with policy parquet files, relative to the work folder)",
        )
    folder = str(value)
    if not Path(folder).is_dir():
        return InputProblem(
            key,
            f"The folder of [run] policy_dir does not exist: {_shown(folder)}; put the policy parquet files there or "
            f"fix [run] policy_dir{escaped_path_hint(folder)}",
            folder,
        )
    if not policy_files(folder):
        return InputProblem(
            key,
            f"[run] policy_dir has no policy files (*.parquet): {folder}; put the policy parquet files there",
            folder,
        )
    return None


def output_time_problem(
    outputs: Sequence[tuple[str, int]], projection_months: int | None, axis_length: int | None
) -> str | None:
    """저장 시점이 계산 범위 밖이면 그 문제입니다.

    계산은 평가 시점부터 ``projection_months`` 달을 돌고, 시간 배열의 길이는 모델의 `calc_end_max` 인 ``axis_length``
    입니다. 둘 가운데 작은 값부터는 계산하지 않은 0 이 저장됩니다. 모르는 값은 `None` 으로 받아 비교에서 뺍니다.
    """
    bounds = [value for value in (projection_months, axis_length) if value is not None]
    late = [(name, time) for name, time in outputs if bounds and time >= min(bounds)]
    if not late:
        return None
    names = ", ".join(sorted({name for name, _ in late}))
    latest = max(time for _, time in late)
    if projection_months == min(bounds):
        return (
            f"Save times of recorded variables {names} (up to time = {latest}) are outside the projection horizon: "
            f"[run] projection_months = {projection_months} computes only {counted(projection_months, 'month')} from "
            f"the valuation date (time = 0 to {projection_months - 1}). Raise projection_months to {latest + 1} or "
            "more, or lower the save times."
        )
    return (
        f"Save times of recorded variables {names} (up to time = {latest}) are outside the time axis: arrays have the "
        f"model's uju_spec.calc_end_max = {axis_length} cells, so that part of the axis (from time = {axis_length}) "
        f"holds uncomputed zeros. Raise calc_end_max to {latest + 1} or more, or lower the save times."
    )
