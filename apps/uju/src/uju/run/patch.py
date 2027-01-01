"""재시도의 결과(패치)를 대상 폴더에 반영합니다.

패치는 실패한 계약만 계산한 산출물입니다. 대상의 `by_policy` 에서는 그 행을 바꾸고 `by_scenario` 와 `by_month` 에는
더합니다. 실패한 계약은 이 두 집계에서 빠져 있었으므로, 더하면 처음부터 모두 성공한 값과 같습니다. 이미 들어 있는 계약을
다시 더하지 않게 패치가 실패한 계약만 계산했는지 :func:`plan_patch` 가 먼저 봅니다.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, replace
from pathlib import Path

import pandas as pd

from uju.plural import counted

from .identity import require_same_build, require_same_run
from .manifest import MANIFEST_FILENAME, FailedPolicy, Manifest
from .merging import read_output, require_same_columns, sum_frames, write_output
from .outputs import BY_POLICY, declared_outputs, output_path
from .slices import format_slice

#: 고친 파일을 대상으로 옮기기 전에 모아 두는 폴더의 이름입니다. 패치 폴더 아래에 만듭니다.
STAGED_DIRNAME = "applied"

_SAME_SETTINGS = (
    "A retry computes with the model, [run] and [build] settings of uju.toml. Make them the same as in the run that "
    "made the shard. If that run took --model, pass the same --model to retry."
)


def failed_rows(manifest: Manifest) -> dict[int, dict[str, tuple[int, ...]]]:
    """다시 계산할 행을 run_id 와 계약 파일마다 모읍니다.

    한 run_id 에서만 실패한 계약을 다른 run_id 에서도 계산하면 이미 더한 값을 한 번 더 더하므로 run_id 마다 나눕니다.
    """
    rows: dict[int, dict[str, set[int]]] = {}
    for item in manifest.failed:
        rows.setdefault(item.run_id, {}).setdefault(item.stem, set()).add(item.policy_id)
    return {
        run_id: {stem: tuple(sorted(found)) for stem, found in sorted(by_stem.items())}
        for run_id, by_stem in sorted(rows.items())
    }


def require_fixable(target: Manifest) -> None:
    """일부 시나리오 구간에서만 실패한 계약이 있으면 `ValueError` 입니다(:attr:`Manifest.partly_failed`)."""
    if not (partly := target.partly_failed):
        return
    shown = ", ".join(f"{policy_id} of {stem}" for stem, policy_id in partly[:5])
    more = " …" if len(partly) > 5 else ""
    raise ValueError(
        f"This is a partial-success output and cannot be repaired: {counted(len(partly), 'policy')} failed in only "
        f"some scenario ranges ({shown}{more}). The share of the ranges that succeeded is already in by_scenario and "
        "by_month, and their by_policy share was overwritten with NaN.\n"
        f"  Record: {target.path}\n"
        "  → Run the whole range that holds those policies again into a new folder: "
        f"`uju run --policies {format_slice(target.policies)} --out <new folder>`"
    )


def require_same_computation(target: Manifest, retry: Manifest) -> None:
    """재시도의 실행 입력, 모델, 빌드가 대상의 기록과 같은지 봅니다. 아니면 `ValueError` 입니다."""
    require_same_run(target, retry, "The run inputs of the retry differ from the shard record", _SAME_SETTINGS)
    require_same_build([target, retry], _SAME_SETTINGS)


@dataclass(frozen=True)
class PatchPlan:
    patch: Manifest
    #: 반영한 뒤 대상 폴더에 쓸 기록.
    manifest: Manifest
    #: 다시 계산한 계약과, 그중 성공한 계약의 수. 계약은 run_id 마다 셉니다.
    retried: int
    succeeded: int


def plan_patch(target: Manifest, patch: Manifest) -> PatchPlan:
    """패치를 대상에 반영해도 되는지 보고 반영한 뒤의 기록을 만듭니다. 안 되면 `ValueError` 입니다."""
    if target.patch:
        raise ValueError(f"The target is a patch record, not a shard record to apply to: {target.path}")
    if not patch.patch:
        raise ValueError(f"Not a patch record; it has no policy_rows: {patch.path}")
    require_fixable(target)
    # 패치는 실패한 계약이 있는 run_id 만 계산합니다. 그 run_id 가 대상에 있는지는 아래에서 계약과 함께 봅니다.
    require_same_computation(replace(target, run_ids=patch.run_ids), patch)
    if (patch.policies, patch.scenarios) != (target.policies, target.scenarios):
        raise ValueError(
            f"The policy or scenario range of the patch differs from the target: {patch.path}\n"
            f"  target: policies {format_slice(target.policies)}, scenarios {format_slice(target.scenarios)}\n"
            f"  patch: policies {format_slice(patch.policies)}, scenarios {format_slice(patch.scenarios)}"
        )

    failed = {item.coordinate for item in target.failed}
    retried = {(stem, row, run_id) for stem, rows in patch.policy_rows for row in rows for run_id in patch.run_ids}
    refailed = {item.coordinate for item in patch.failed}
    if unexpected := retried - failed:
        raise ValueError(
            f"The patch covers a policy that did not fail: {_describe(min(unexpected))}. Its value is already in the "
            f"aggregates, so applying it would add it twice ({patch.path})"
        )
    if unexpected := refailed - retried:
        raise ValueError(
            f"The patch lists a failed policy it did not compute: {_describe(min(unexpected))} ({patch.path})"
        )
    remaining: list[FailedPolicy] = [item for item in target.failed if item.coordinate not in retried]
    manifest = replace(
        target,
        failed=tuple(sorted([*remaining, *patch.failed], key=lambda item: item.sort_key)),
        # 실패한 계약은 대상에서 세지 않았으므로 더합니다.
        horizon_cut=target.horizon_cut + patch.horizon_cut,
        axis_cut=target.axis_cut + patch.axis_cut,
        nonfinite_policies=target.nonfinite_policies + patch.nonfinite_policies,
        tables_read=tuple(sorted({*target.tables_read, *patch.tables_read})),
    )
    return PatchPlan(patch, manifest, len(retried), len(retried) - len(refailed))


def _describe(coordinate: tuple[str, int, int]) -> str:
    stem, policy_id, run_id = coordinate
    return f"{policy_id} of {stem} (run_id {run_id})"


# =============================================================================
# 반영
# =============================================================================
def apply_patch(target_dir: Path, patch_dir: Path, plan: PatchPlan) -> int:
    """패치를 대상 폴더에 반영하고 고친 파일의 수를 반환합니다.

    고친 파일을 모두 만든 뒤에 옮기고 기록은 마지막에 옮깁니다. 도중에 중단하면 :func:`finish_patch` 가 이어서 옮깁니다.
    """
    staged = patch_dir / STAGED_DIRNAME
    shutil.rmtree(staged, ignore_errors=True)
    outputs = declared_outputs(plan.patch)
    for run_id, stem, part in outputs:
        label = f"{stem}.{part}"
        current = read_output(target_dir, run_id, stem, part)
        fixed = read_output(patch_dir, run_id, stem, part)
        frame = _replace_rows(current, fixed, label) if part == BY_POLICY else sum_frames([current, fixed], label)
        write_output(frame, output_path(staged, run_id, stem, part))
    plan.manifest.write(staged)
    finish_patch(target_dir, patch_dir)
    return len(outputs)


def finish_patch(target_dir: Path, patch_dir: Path) -> bool:
    """모아 둔 파일을 대상 폴더로 옮깁니다. 옮길 것이 있었으면 참입니다.

    기록이 없으면 파일을 만들다 중단한 것이라 옮기지 않고 지웁니다. 일부만 옮기면 다음 재시도가 같은 값을 한 번 더
    더합니다.
    """
    staged = patch_dir / STAGED_DIRNAME
    complete = (staged / MANIFEST_FILENAME).is_file()
    if complete:
        files = [path for path in staged.rglob("*") if path.is_file()]
        for path in sorted(files, key=lambda path: path.name == MANIFEST_FILENAME):
            destination = target_dir / path.relative_to(staged)
            destination.parent.mkdir(parents=True, exist_ok=True)
            os.replace(path, destination)
    shutil.rmtree(staged, ignore_errors=True)
    return complete


def _replace_rows(current: pd.DataFrame, fixed: pd.DataFrame, label: str) -> pd.DataFrame:
    """`current` 에서 `fixed` 와 인덱스가 같은 행을 바꿉니다."""
    require_same_columns(current, fixed, label)
    rows = current.index.get_indexer(fixed.index)
    if (rows < 0).any():
        missing = ", ".join(map(str, fixed.index[rows < 0][:5]))
        raise ValueError(
            f"{label} lacks policies the patch repairs: {missing}; they are not outputs of the same policy file."
        )
    replaced = current.copy()
    # 컬럼마다 넣어야 컬럼의 자료형이 바뀌지 않습니다.
    for column in range(len(replaced.columns)):
        replaced.iloc[rows, column] = fixed.iloc[:, column].to_numpy()
    return replaced
