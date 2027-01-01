"""샤드 기록에서 알릴 내용을 출력합니다. `uju run`, `uju merge`, `uju retry` 가 끝에 같은 순서와 문구로 씁니다."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from uju.plural import counted
from uju.run.manifest import EXIT_PARTIAL, MANIFEST_FILENAME, Manifest
from uju.run.outputs import stale_outputs

from . import output as cli_output

#: 기록에 없는 산출물 가운데 이름을 적는 파일의 수.
STALE_SHOWN = 3


def report_manifest(manifest: Manifest, out_dir: Path, *, failed: str | None = None) -> None:
    """기록이 있는 폴더 `out_dir` 의 경고와 안내를 출력합니다.

    `failed` 를 주면 실패한 계약의 문구를 그것으로 바꿉니다.
    """
    if manifest.horizon_cut:
        cli_output.info(horizon_cut_note(manifest))
    if manifest.axis_cut:
        cli_output.warn(axis_cut_note(manifest))
    if manifest.nonfinite_policies:
        cli_output.warn(nonfinite_note(manifest))
    if stale := stale_outputs(out_dir, manifest):
        cli_output.warn(stale_note(stale, out_dir))
    if manifest.failed:
        cli_output.warn(failed or failed_note(manifest, out_dir / MANIFEST_FILENAME))


def horizon_cut_note(manifest: Manifest) -> str:
    return (
        f"For {counted(manifest.horizon_cut, 'policy')} the projection horizon (valuation date + projection_months = "
        f"{manifest.projection_months}) is before maturity; for those policies the recorded variables that "
        "`uju check` lists as horizon-dependent can differ from the values computed to maturity. To compute all the "
        "way to maturity, set projection_months to at least uju_spec.calc_end_max of the model."
    )


def axis_cut_note(manifest: Manifest) -> str:
    """지평선과 달리 모델이 선언한 배열 길이가 모자란 것이라, 설정이 아니라 모델을 고쳐야 합니다."""
    return (
        f"For {counted(manifest.axis_cut, 'policy')} the computation end (uju_spec.calc_end) or a save time "
        "(calc_origin + k) exceeds the time array length (uju_spec.calc_end_max, or projection_months without it). "
        "Cells outside the array are uncomputed zeros, so the values of those policies are off. Set calc_end_max in "
        "the model to a value no policy exceeds and run again."
    )


def nonfinite_note(manifest: Manifest) -> str:
    return (
        f"{counted(manifest.nonfinite_policies, 'policy has', 'policies have')} non-finite values (inf, nan) in the "
        "outputs. The engine computes float division by zero, overflow and math functions outside their domain as inf "
        "or nan without an exception (IEEE 754), so they stay as values rather than failures, and aggregates that "
        "include those policies (by_scenario, by_month) are non-finite too. The Python path either stops with an "
        "exception in the same computation (ZeroDivisionError for float division by zero, ValueError or OverflowError "
        "from `math` functions) or gives inf or nan (numpy arithmetic, overflow in multiplication). To find the "
        "policies, pick the non-finite rows in by_policy and compare with the Python path using "
        "`uju inspect policy POLICY`. The policy_id of by_policy is the row within its file; POLICY counts over "
        "all policy files in file name order, so add the rows of the files before it."
    )


def stale_note(paths: Sequence[Path], folder: Path) -> str:
    shown = ", ".join(str(path.relative_to(folder)) for path in paths[:STALE_SHOWN])
    more = f" … ({len(paths)} in total)" if len(paths) > STALE_SHOWN else ""
    return (
        f"{len(paths)} outputs not in this record remain in the folder ({shown}{more}). They are left over from a run "
        "into the same --out with other policy files or run_ids. They were not deleted: readers (uju merge, "
        "compare, export) look only at outputs listed in the shard record. To avoid the mix, empty the folder "
        "and run again."
    )


def failed_note(manifest: Manifest, path: Path) -> str:
    """일부 시나리오 구간에서만 실패한 계약이 있으면 집계가 맞지 않고 재시도로 고칠 수 없다는 것도 적습니다."""
    total = len({item.coordinate for item in manifest.failed})
    listed = f"List: failed_policies in {path} (exit code {EXIT_PARTIAL})"
    if not (partly := len(manifest.partly_failed)):
        return (
            f"{total} failed policies are left out of the outputs "
            f"(NaN in by_policy, excluded from aggregates). {listed}"
        )
    return (
        f"{total} failed policies are left out of the outputs; {partly} of them **failed at only some coordinates**, "
        "so the aggregates are partial: by_policy is NaN, but by_scenario and by_month hold the share of the "
        f"coordinates that succeeded. {listed}\n"
        "  → Those policies cannot be repaired with `uju retry` (the by_policy share of the successful shards was "
        "overwritten with NaN). Run the whole range that holds them again into a new folder with `uju run --policies`."
    )


def tables_read_note(manifest: Manifest, table_dirs: Sequence[str | Path]) -> str:
    """읽은 표의 수와 표 폴더의 표의 수입니다. 아무것도 읽지 않는 표가 표 폴더에 남아 있는지 알 수 있습니다."""
    from uju.tables.files import first_table_files

    total = len(first_table_files([Path(folder) for folder in table_dirs]))
    return (
        f"{counted(len(manifest.tables_read), 'table')} read / {counted(total, 'table')} in the table folders; the "
        f"list is tables_read in {MANIFEST_FILENAME}"
    )
