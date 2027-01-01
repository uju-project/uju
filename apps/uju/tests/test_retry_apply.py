"""재시도의 결과를 대상 폴더에 반영합니다(`uju.run.patch`).

산출물 parquet 셋과 기록만 있으면 되므로 계산하지 않고 만들어 씁니다. `by_policy` 는 행을 바꾸고 `by_scenario` 와
`by_month` 는 더합니다.
"""

from __future__ import annotations

import os
from argparse import Namespace
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from uju.cli import merge_cmd
from uju.run.manifest import EXIT_PARTIAL, MANIFEST_FILENAME, FailedPolicy, Manifest, read_manifest
from uju.run.patch import STAGED_DIRNAME, apply_patch, finish_patch, plan_patch
from uju.run.slices import plan_shares

STEM = "P"
ROWS = 6
SCENARIOS = 2
MONTHS = 3
RUN_ID = 7
#: 이 기록의 실행이 계산한 범위입니다. run_id 하나, 시나리오 전체입니다.
HERE = {"run_id": RUN_ID, "scenarios": (0, SCENARIOS)}


def _manifest(failed=(), policy_rows=(), **overrides) -> Manifest:
    base = {
        "num_scenarios": SCENARIOS,
        "projection_months": MONTHS,
        "run_ids": (RUN_ID,),
        "policies": (0, ROWS),
        "scenarios": (0, SCENARIOS),
        "files": plan_shares([(STEM, ROWS)], (0, ROWS)),
        "build_digest": "abc",
        "failed": tuple(failed),
        "policy_rows": tuple(policy_rows),
    }
    base.update(overrides)
    return Manifest(**base)


def _write_frames(folder: Path, by_policy: pd.DataFrame, good: float) -> None:
    target = folder / str(RUN_ID)
    target.mkdir(parents=True, exist_ok=True)
    by_policy.to_parquet(target / f"{STEM}.by_policy.parquet")
    pd.DataFrame({"V": np.full(SCENARIOS, good)}, index=pd.Index(range(SCENARIOS), name="scenario_id")).to_parquet(
        target / f"{STEM}.by_scenario.parquet"
    )
    pd.DataFrame({"V": np.full(MONTHS, good)}, index=pd.Index(range(MONTHS), name="month")).to_parquet(
        target / f"{STEM}.by_month.parquet"
    )


def _write_target(folder: Path, failed_ids: list[int]) -> None:
    """전체를 실행한 산출물입니다. 실패한 계약의 행은 NaN 이고, 집계의 값은 성공한 계약의 수입니다."""
    values = np.arange(ROWS, dtype=np.float64)
    values[failed_ids] = np.nan
    _write_frames(
        folder, pd.DataFrame({"V": values}, index=pd.Index(range(ROWS), name="policy_id")), ROWS - len(failed_ids)
    )
    _manifest(failed=[FailedPolicy(pid, STEM, "KeyError: x", "table 'T'", **HERE) for pid in failed_ids]).write(folder)


def _write_patch(folder: Path, ids: list[int], refailed: list[int]) -> None:
    """재시도의 산출물입니다. 다시 계산한 행만 있고 값은 `번호 × 10` 입니다. 다시 실패한 행은 NaN 입니다."""
    values = np.array(ids, dtype=np.float64) * 10.0
    for pid in refailed:
        values[ids.index(pid)] = np.nan
    _write_frames(folder, pd.DataFrame({"V": values}, index=pd.Index(ids, name="policy_id")), len(ids) - len(refailed))
    _manifest(
        failed=[FailedPolicy(pid, STEM, "KeyError: still", "table 'T2'", **HERE) for pid in refailed],
        policy_rows=((STEM, tuple(ids)),),
    ).write(folder)


def _read(folder: Path, part: str) -> pd.DataFrame:
    return pd.read_parquet(folder / str(RUN_ID) / f"{STEM}.{part}.parquet")


def test_patch_replaces_rows_adds_sums_and_rewrites_the_record(tmp_path) -> None:
    target, patch = tmp_path / "out", tmp_path / "out" / "retry"
    _write_target(target, failed_ids=[1, 4])
    _write_patch(patch, ids=[1, 4], refailed=[4])
    plan = plan_patch(read_manifest(target), read_manifest(patch))

    written = apply_patch(target, patch, plan)

    assert written == 3
    values = _read(target, "by_policy")["V"].to_numpy()
    np.testing.assert_array_equal(values[[0, 1, 2, 3, 5]], [0.0, 10.0, 2.0, 3.0, 5.0])
    assert np.isnan(values[4])
    assert list(_read(target, "by_policy").index.names) == ["policy_id"]
    assert np.array_equal(_read(target, "by_scenario")["V"].to_numpy(), np.full(SCENARIOS, 5.0))
    assert np.array_equal(_read(target, "by_month")["V"].to_numpy(), np.full(MONTHS, 5.0))
    record = read_manifest(target)
    assert [(item.policy_id, item.error) for item in record.failed] == [(4, "KeyError: still")]
    assert record.whole and not record.patch
    assert not (patch / STAGED_DIRNAME).exists()  # 다 옮겼습니다


def test_patch_keeps_the_group_index_and_adds_only_that_block(tmp_path) -> None:
    """집계 그룹이 있으면 인덱스가 (PLAN_CODE, …) 입니다.

    같은 그룹의 집계에만 더하고, by_policy 는 그룹의 값까지 바꿉니다.
    """
    target, patch = tmp_path / "out", tmp_path / "out" / "retry"
    groups = (("A",), ("B",))
    codes = ["A", "B", "A", "B", "A", "B"]

    def policy_frame(ids: list[int], values: np.ndarray) -> pd.DataFrame:
        index = pd.MultiIndex.from_arrays([[codes[pid] for pid in ids], ids], names=["PLAN_CODE", "policy_id"])
        return pd.DataFrame({"V": values}, index=index)

    def aggregate(block: dict[str, float], inner: str, width: int) -> pd.DataFrame:
        index = pd.MultiIndex.from_arrays(
            [np.repeat(["A", "B"], width), np.tile(np.arange(width), 2)], names=["PLAN_CODE", inner]
        )
        return pd.DataFrame(
            {"V": np.concatenate([np.full(width, block["A"]), np.full(width, block["B"])])}, index=index
        )

    def write(folder: Path, ids: list[int], values: np.ndarray, block: dict[str, float], failed, rows=()):
        run = folder / str(RUN_ID)
        run.mkdir(parents=True, exist_ok=True)
        policy_frame(ids, values).to_parquet(run / f"{STEM}.by_policy.parquet")
        aggregate(block, "scenario_id", SCENARIOS).to_parquet(run / f"{STEM}.by_scenario.parquet")
        aggregate(block, "month", MONTHS).to_parquet(run / f"{STEM}.by_month.parquet")
        _manifest(failed=failed, policy_rows=rows, group_by=("PLAN_CODE",), groups=groups).write(folder)

    whole = np.arange(ROWS, dtype=np.float64)
    whole[[1, 3]] = np.nan  # B 그룹의 계약 둘이 실패했습니다. 집계에는 A 가 3건, B 가 1건(5) 있습니다
    write(
        target,
        list(range(ROWS)),
        whole,
        {"A": 3.0, "B": 1.0},
        [FailedPolicy(1, STEM, "E", **HERE), FailedPolicy(3, STEM, "E", **HERE)],
    )
    write(patch, [1, 3], np.array([10.0, 30.0]), {"A": 0.0, "B": 2.0}, [], rows=((STEM, (1, 3)),))

    apply_patch(target, patch, plan_patch(read_manifest(target), read_manifest(patch)))

    fixed = _read(target, "by_policy")
    assert list(fixed.index.names) == ["PLAN_CODE", "policy_id"]
    np.testing.assert_array_equal(fixed["V"].to_numpy(), [0.0, 10.0, 2.0, 30.0, 4.0, 5.0])
    by_scenario = _read(target, "by_scenario")
    assert by_scenario.loc["A"]["V"].tolist() == [3.0, 3.0] and by_scenario.loc["B"]["V"].tolist() == [3.0, 3.0]
    assert read_manifest(target).failed == ()


def test_finish_patch_moves_what_is_left_and_the_record_last(tmp_path, monkeypatch) -> None:
    """옮기다 중단한 반영을 이어서 옮깁니다. 기록은 다른 파일 뒤에 옮깁니다."""
    target = tmp_path / "out"
    staged = target / "retry" / STAGED_DIRNAME
    (staged / str(RUN_ID)).mkdir(parents=True)
    (staged / str(RUN_ID) / f"{STEM}.by_policy.parquet").write_bytes(b"new")
    (target / str(RUN_ID)).mkdir(parents=True)
    (target / str(RUN_ID) / f"{STEM}.by_policy.parquet").write_bytes(b"old")
    _manifest().write(staged)
    order: list[str] = []
    replace = os.replace
    monkeypatch.setattr(os, "replace", lambda src, dst: (order.append(Path(src).name), replace(src, dst)))

    assert finish_patch(target, target / "retry")

    assert order == [f"{STEM}.by_policy.parquet", MANIFEST_FILENAME]
    assert (target / str(RUN_ID) / f"{STEM}.by_policy.parquet").read_bytes() == b"new"
    assert (target / MANIFEST_FILENAME).is_file() and not staged.exists()
    assert not finish_patch(target, target / "retry")


def test_finish_patch_drops_files_whose_record_was_never_written(tmp_path) -> None:
    """고친 파일을 만들다 중단했으면 옮기지 않습니다. 기록 없이 옮기면 다음 재시도가 같은 값을 한 번 더 더합니다."""
    target = tmp_path / "out"
    staged = target / "retry" / STAGED_DIRNAME / str(RUN_ID)
    staged.mkdir(parents=True)
    (staged / f"{STEM}.by_month.parquet").write_bytes(b"new")
    _write_target(target, failed_ids=[1])
    before = _read(target, "by_month")

    assert not finish_patch(target, target / "retry")

    pd.testing.assert_frame_equal(_read(target, "by_month"), before)
    assert not staged.parent.exists()


def test_patch_refuses_rows_the_target_does_not_have(tmp_path) -> None:
    target, patch = tmp_path / "out", tmp_path / "out" / "retry"
    _write_target(target, failed_ids=[1])
    _write_patch(patch, ids=[1], refailed=[])
    # by_policy 에서 행 하나를 없앱니다. 기록과 파일이 어긋난 경우입니다.
    frame = _read(target, "by_policy").drop(index=1)
    frame.to_parquet(target / str(RUN_ID) / f"{STEM}.by_policy.parquet")
    plan = plan_patch(read_manifest(target), read_manifest(patch))

    with pytest.raises(ValueError, match="lacks policies the patch repairs"):
        apply_patch(target, patch, plan)
    assert not (target / MANIFEST_FILENAME).read_text(encoding="utf-8").count('"KeyError: still"')  # 기록은 그대로


def test_a_patched_folder_is_still_a_shard_for_merge_but_the_patch_is_not(tmp_path) -> None:
    target, patch = tmp_path / "out", tmp_path / "out" / "retry"
    _write_target(target, failed_ids=[1, 4])
    _write_patch(patch, ids=[1, 4], refailed=[4])
    # 패치 자체는 합칠 수 없습니다.
    with pytest.raises(ValueError, match="A patch record cannot be merged"):
        merge_cmd.run(
            Namespace(inputs=[str(patch)], out=str(tmp_path / "x"), policies=None, scenarios=None, json=False)
        )
    apply_patch(target, patch, plan_patch(read_manifest(target), read_manifest(patch)))

    code = merge_cmd.run(
        Namespace(inputs=[str(target)], out=str(tmp_path / "all"), policies=None, scenarios=None, json=False)
    )

    assert code == EXIT_PARTIAL  # 다시 실패한 4 가 남았습니다
    merged = read_manifest(tmp_path / "all")
    assert [item.policy_id for item in merged.failed] == [4] and merged.whole
    np.testing.assert_array_equal(_read(tmp_path / "all", "by_policy")["V"].to_numpy()[[1, 4]], [10.0, np.nan])


# =============================================================================
# run_id 가 여럿일 때
# =============================================================================
def test_patch_adds_only_to_the_run_id_that_failed(tmp_path) -> None:
    """run_id 8 에서만 실패했으면, 재시도한 뒤에도 run_id 7 의 집계는 그대로입니다.

    `plan.patch.run_ids` 가 적용할 run_id 를 정합니다.
    """
    target, patch = tmp_path / "out", tmp_path / "out" / "retry"
    other = RUN_ID + 1
    for run_id, failed_ids in ((RUN_ID, []), (other, [1])):
        values = np.arange(ROWS, dtype=np.float64)
        values[failed_ids] = np.nan
        run = target / str(run_id)
        run.mkdir(parents=True, exist_ok=True)
        pd.DataFrame({"V": values}, index=pd.Index(range(ROWS), name="policy_id")).to_parquet(
            run / f"{STEM}.by_policy.parquet"
        )
        good = float(ROWS - len(failed_ids))
        pd.DataFrame({"V": np.full(SCENARIOS, good)}, index=pd.Index(range(SCENARIOS), name="scenario_id")).to_parquet(
            run / f"{STEM}.by_scenario.parquet"
        )
        pd.DataFrame({"V": np.full(MONTHS, good)}, index=pd.Index(range(MONTHS), name="month")).to_parquet(
            run / f"{STEM}.by_month.parquet"
        )
    _manifest(
        failed=[FailedPolicy(1, STEM, "KeyError: x", "table 'T'", run_id=other, scenarios=(0, SCENARIOS))],
        run_ids=(RUN_ID, other),
    ).write(target)
    # 재시도의 산출물은 run_id 8 하나입니다.
    run = patch / str(other)
    run.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"V": np.array([10.0])}, index=pd.Index([1], name="policy_id")).to_parquet(
        run / f"{STEM}.by_policy.parquet"
    )
    pd.DataFrame({"V": np.full(SCENARIOS, 1.0)}, index=pd.Index(range(SCENARIOS), name="scenario_id")).to_parquet(
        run / f"{STEM}.by_scenario.parquet"
    )
    pd.DataFrame({"V": np.full(MONTHS, 1.0)}, index=pd.Index(range(MONTHS), name="month")).to_parquet(
        run / f"{STEM}.by_month.parquet"
    )
    _manifest(policy_rows=((STEM, (1,)),), run_ids=(other,)).write(patch)

    plan = plan_patch(read_manifest(target), read_manifest(patch))
    written = apply_patch(target, patch, plan)

    assert written == 3  # run_id 하나에 산출물 셋입니다. 6 이면 run_id 7 의 산출물도 바뀐 것입니다
    untouched = pd.read_parquet(target / str(RUN_ID) / f"{STEM}.by_scenario.parquet")["V"].to_numpy()
    np.testing.assert_array_equal(untouched, np.full(SCENARIOS, float(ROWS)))  # 7.0 이면 두 번 더한 것입니다
    fixed = pd.read_parquet(target / str(other) / f"{STEM}.by_scenario.parquet")["V"].to_numpy()
    np.testing.assert_array_equal(fixed, np.full(SCENARIOS, float(ROWS)))  # 5 + 1 = 6
    assert read_manifest(target).failed == ()
