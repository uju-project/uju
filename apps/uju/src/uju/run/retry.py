"""`uju retry` 가 쓰는 폴더와 기록을 다룹니다.

다시 계산한 결과(패치)는 대상 폴더의 `retry/` 에 쓰고, 반영한 뒤 지웁니다.
"""

from __future__ import annotations

import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from uju import config
from uju.axes import resolve_axes
from uju.build.layout import BuildFacts
from uju.params import resolve_params

from .groups import GroupTable
from .manifest import MANIFEST_FILENAME, Manifest
from .outputs import clear_owned, declared_outputs, output_path
from .slices import plan_shares, policy_files, policy_row_counts

#: 대상 폴더 아래에서 패치를 쓰는 폴더의 이름입니다.
RETRY_DIRNAME = "retry"
RETRY_LOG_FILENAME = "retry.log"


def expected_manifest(job: Mapping[str, Any], facts: BuildFacts, target: Manifest) -> Manifest:
    """이번 재시도가 남길 샤드 기록을 실행하기 전에 만듭니다. 대상의 기록과 비교해 실행 입력과 빌드가 같은지 봅니다."""
    groups = GroupTable.from_job(job)
    return Manifest(
        num_scenarios=job["num_scenarios"],
        projection_months=job["projection_months"],
        run_ids=tuple(job["run_ids"]),
        policies=target.policies,
        scenarios=target.scenarios,
        files=plan_shares(policy_row_counts(policy_files(job["policy_dir"])), target.policies),
        valuation_year=job["valuation_year"],
        valuation_month=job["valuation_month"],
        table_content_digest=job["table_content_digest"],
        policy_digests=tuple(sorted(job["policy_digests"].items())),
        build_digest=facts.build_digest,
        model_version=facts.build_info["model_version"],
        model_digest=facts.build_info["model_digest"],
        vars=tuple(job["vars"]),
        axes=tuple(sorted(resolve_axes(job["axes"], facts.axes_defaults).items())),
        params=tuple(sorted(resolve_params(job["params"], facts.params_defaults).items())),
        group_by=groups.columns,
        groups=groups.rows,
        path=config.config_path(),
    )


def copy_outputs(target_dir: Path, manifest: Manifest, out_dir: Path) -> int:
    """대상 폴더의 샤드 기록과 산출물을 복사하고 복사한 파일의 수를 반환합니다. 로그와 다른 파일은 복사하지 않습니다."""
    sources = [output_path(target_dir, *output) for output in declared_outputs(manifest)]
    if missing := [source for source in sources if not source.is_file()]:
        raise FileNotFoundError(
            f"The target folder has no outputs: {missing[0]}\n  → The files listed in the record must exist to repair "
            "a copy."
        )
    sources.append(target_dir / MANIFEST_FILENAME)
    for source in sources:
        copy = out_dir / source.relative_to(target_dir)
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, copy)
    return len(sources)


def clear_retry(patch_dir: Path) -> None:
    """이전 재시도의 패치 폴더를 지웁니다."""
    clear_owned(patch_dir, _is_retry_output, "The retry folder")


def _is_retry_output(child: Path) -> bool:
    if child.is_dir():
        return child.name.isdigit()
    return child.name in (MANIFEST_FILENAME, "run.log")


def keep_retry_log(patch_dir: Path, folder: Path, run_id: int | None = None) -> None:
    """패치의 로그를 대상 폴더에 남깁니다. run_id 를 주면 이름에 넣어 run_id 마다 따로 남깁니다."""
    name = RETRY_LOG_FILENAME if run_id is None else f"retry.{run_id}.log"
    shutil.move(patch_dir / "run.log", folder / name)
