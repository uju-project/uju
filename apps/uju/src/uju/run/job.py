"""`uju run` 이 생성 `main.py` 에 넘기는 실행 입력(job)을 만듭니다.

값은 명령 인자, 작업 폴더 `uju.toml` 의 `[run]`, 기본값의 순서로 정합니다. 실행 입력은 stdin 으로 넘기고 파일로 남기지
않습니다. 빌드 폴더에 남기면 이번에만 준 구간이나 출력 폴더가 다음 실행의 기본값이 됩니다. 이번에 계산한 범위는 샤드
기록(`shard.json`)에 남습니다.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

from uju import config
from uju.build import cache as buildcache

from .slices import (
    Slice,
    parse_slice,
    plan_shares,
    policy_files,
    policy_row_counts,
    resolve_slice,
    total_rows,
)

#: `[run]` 의 키들입니다.
JOB_KEYS: tuple[str, ...] = tuple(path.removeprefix("run.") for path in config.OPTIONS if path.startswith("run."))

#: 값이 경로인 키입니다. 작업 폴더를 기준으로 절대 경로로 바꿉니다.
PATH_KEYS: frozenset[str] = frozenset({"table_dirs", "policy_dir", "out_dir"})

#: 모델 생성자의 인자가 되는 키입니다.
CTOR_KEYS: tuple[str, ...] = (
    "valuation_year",
    "valuation_month",
    "projection_months",
    "global_table_name",
    "run_id",
    "table_dirs",
)

#: 반드시 적어야 하는 키의 (이름, 예시 값, 뜻)입니다.
REQUIRED_SCALARS: tuple[tuple[str, str, str], ...] = (
    ("valuation_year", "2026", "valuation year"),
    ("valuation_month", "1", "valuation month"),
    ("projection_months", "12", "projection months from the valuation date"),
)


def root_job() -> dict[str, Any]:
    """작업 폴더의 `[run]` 에 적힌 값만 읽습니다. 적지 않은 키는 결과에 없습니다."""
    settings = config.get_settings()
    job: dict[str, Any] = {}
    for key in JOB_KEYS:
        value = getattr(settings, f"run_{key}")
        if value is None or value in ("", ()):
            continue
        if isinstance(value, tuple):
            value = list(value)
        if key in PATH_KEYS:
            value = (
                [str(config.resolve_path(item)) for item in value]
                if isinstance(value, list)
                else str(config.resolve_path(value))
            )
        job[key] = value
    if axes := config.run_axes():
        job["axes"] = dict(axes)
    if params := config.run_params():
        job["params"] = dict(params)
    return job


def slice_overrides(policies: str | None, scenarios: str | None, out_dir: str | None) -> dict[str, object]:
    """구간과 출력 폴더의 명령 인자를 실행 입력의 항목으로 바꿉니다.

    상대 경로는 명령을 실행한 폴더를 기준으로 합니다.
    """
    values: dict[str, object] = {}
    if policies is not None:
        values["policies"] = parse_slice(policies, "--policies")
    if scenarios is not None:
        values["scenarios"] = parse_slice(scenarios, "--scenarios")
    if out_dir is not None and out_dir.strip():
        values["out_dir"] = str(Path(out_dir).expanduser().resolve())
    return values


def assemble_job(build_dir: str | Path, overrides: Mapping[str, object] | None = None) -> dict[str, Any]:
    """기본값까지 모두 채운 실행 입력을 만듭니다. 실행할 수 없는 입력이면 `ValueError` 입니다.

    표와 계약 파일의 지문, 집계 그룹의 표도 여기서 한 번 만듭니다. 워커마다 만들면 공유 폴더의 같은 파일을 워커 수만큼
    읽습니다.
    """
    config.require_config_file()
    given = {**root_job(), **(overrides or {})}
    if missing := [key for key, _example, _meaning in REQUIRED_SCALARS if key not in given]:
        raise ValueError(
            f"Run inputs are missing: {', '.join(missing)}\n  → Set the values under [run] in {config.config_path()}."
        )
    folder = Path(build_dir).resolve()
    if "out_dir" not in given and buildcache.is_entry(folder):
        raise ValueError(_no_out_dir_message(folder))
    tables = config.resolve_path("tables")
    job: dict[str, Any] = {
        "run_ids": [1],
        "num_scenarios": 1,
        "table_dirs": [str(tables)] if tables.is_dir() else [],
        "policy_dir": str(folder),
        "out_dir": str(folder),
        "axes": {},
        "params": {},
        **given,
    }
    paths = policy_files(job["policy_dir"])
    if not paths:
        raise ValueError(
            f"There are no policy files (*.parquet) to run: {job['policy_dir']}\n"
            f"  → Set [run] policy_dir in {config.config_path()} to the folder with the policy parquet files."
        )
    counts = policy_row_counts(paths)
    job["policies"] = resolve_slice(job.get("policies"), total_rows(counts), "policies")
    job["scenarios"] = resolve_slice(job.get("scenarios"), job["num_scenarios"], "scenarios")
    _attach_digests(job, paths, counts, job["policies"])
    if job.get("group_by"):
        from .groups import GroupTable

        job |= GroupTable.build(job["group_by"], paths).to_job()
    return job


def _attach_digests(job: dict[str, Any], paths: list[Path], counts: list[tuple[str, int]], policies: Slice) -> None:
    """표와 계약 파일의 지문을 실행 입력에 넣습니다. 계약 파일은 이번에 계산할 것만 셉니다.

    `table_digest` 는 표 풀의 캐시를 찾는 값이고, `table_content_digest` 와 `policy_digests` 는 샤드 기록에 적는
    값입니다.
    """
    from uju.tables import poolcache

    covered = {share.stem for share in plan_shares(counts, policies) if not share.empty}
    signatures = poolcache.current_file_signatures([path for path in paths if path.stem in covered])
    job["table_digest"], job["table_content_digest"] = poolcache.current_table_digests(job["table_dirs"])
    job["policy_digests"] = {path.stem: signature for path, signature in sorted(signatures.items())}


def _no_out_dir_message(entry: Path) -> str:
    """캐시 항목을 실행하는데 출력 폴더를 적지 않았을 때의 메시지입니다.

    출력 폴더의 기본값은 빌드 폴더인데, 캐시 항목은 `uju cache prune` 이 통째로 지우므로 산출물을 쓰면 안 됩니다.
    """
    return (
        f"[run] out_dir is not set, and this target is a build cache entry, so nothing is written inside it: {entry}\n"
        f"  Config: {config.config_path()}\n"
        "  → Give a place to write to:\n"
        f"    [run] out_dir = 'out' in {config.CONFIG_FILENAME}   a standing location\n"
        "    uju run --out OUT_DIR                     for this run only\n"
        "  A cache entry is immutable and `uju cache prune` deletes it whole; outputs in it would go too."
    )


def job_policy_files(job: Mapping[str, Any]) -> list[Path]:
    """실행 입력의 계약 파일들입니다. 계약 폴더를 적지 않았으면 비어 있습니다."""
    return policy_files(job["policy_dir"]) if "policy_dir" in job else []
