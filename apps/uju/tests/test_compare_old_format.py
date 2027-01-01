"""`uju compare` 가 형식 버전이 다른 기록의 산출물도 비교하는 것을 검사합니다.

`uju merge` 와 `uju retry` 는 이전 형식의 기록을 받지 않습니다. `uju compare` 는 기록에서 비교할 파일의 목록만 읽으므로,
uju 를 올리기 전의 산출물과 값을 비교할 수 있게 이전 형식도 읽고 그 사실을 알립니다.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from uju.cli.main import main
from uju.run.manifest import (
    MANIFEST_FILENAME,
    MANIFEST_FORMAT_VERSION,
    Manifest,
    manifest_format_problem,
    read_manifest,
)
from uju.run.slices import FileShare


def _outputs(folder, value: float) -> None:
    """산출물 셋과 샤드 기록을 씁니다."""
    folder.mkdir(parents=True, exist_ok=True)
    run_dir = folder / "7"
    run_dir.mkdir(exist_ok=True)
    for part, index in (("by_policy", "policy_id"), ("by_scenario", "scenario_id"), ("by_month", "month")):
        frame = pd.DataFrame({"OUT": np.array([value], dtype=np.float64)}, index=pd.Index([0], name=index))
        frame.to_parquet(run_dir / f"pol.{part}.parquet")
    Manifest(
        num_scenarios=1,
        projection_months=12,
        run_ids=(7,),
        policies=(0, 1),
        scenarios=(0, 1),
        files=(FileShare("pol", 1, 0, 1),),
    ).write(folder)


def _make_old(folder) -> None:
    """기록의 형식 버전을 하나 낮춥니다."""
    path = folder / MANIFEST_FILENAME
    document = json.loads(path.read_text(encoding="utf-8"))
    document["format_version"] = MANIFEST_FORMAT_VERSION - 1
    path.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")


def test_an_old_manifest_still_compares_and_says_so(tmp_path, capsys) -> None:
    a, b = tmp_path / "old", tmp_path / "new"
    _outputs(a, 1.5)
    _outputs(b, 1.5)
    _make_old(a)

    assert manifest_format_problem(a) and manifest_format_problem(b) is None
    assert main(["compare", str(a), str(b)]) == 0

    out = capsys.readouterr().out
    assert "The shard record of A has an old format" in out and "Values are compared as they are" in out
    assert "by_policy byte-identical" in out


def test_a_value_difference_still_fails_on_an_old_manifest(tmp_path) -> None:
    a, b = tmp_path / "old", tmp_path / "new"
    _outputs(a, 1.5)
    _outputs(b, 2.5)
    _make_old(a)

    assert main(["compare", str(a), str(b)]) == 1


def test_merge_and_retry_still_refuse_an_old_manifest(tmp_path) -> None:
    folder = tmp_path / "old"
    _outputs(folder, 1.5)
    _make_old(folder)

    with pytest.raises(ValueError, match="The format version does not match"):
        read_manifest(folder)
    assert read_manifest(folder, strict=False).run_ids == (7,)


def test_compare_reads_a_record_without_the_later_entries_that_merge_refuses(tmp_path) -> None:
    """항목이 빠진 기록을 합치거나 고칠 때는 기본값으로 읽지 않습니다. 값이 잘린 계약을 없다고 알리게 됩니다."""
    a, b = tmp_path / "old", tmp_path / "new"
    _outputs(a, 1.5)
    _outputs(b, 1.5)
    path = a / MANIFEST_FILENAME
    document = json.loads(path.read_text(encoding="utf-8"))
    for key in ("horizon_cut", "axis_cut", "nonfinite_policies"):
        del document[key]
    path.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")

    with pytest.raises(KeyError, match="horizon_cut"):
        read_manifest(a)
    assert read_manifest(a, strict=False).horizon_cut == 0
    assert main(["compare", str(a), str(b)]) == 0


def test_the_reader_says_nothing_about_a_folder_without_a_manifest(tmp_path) -> None:
    assert manifest_format_problem(tmp_path) is None


def _without_format_version(folder, **changes) -> None:
    """기록에서 형식 버전을 지우고 항목을 바꿉니다."""
    path = folder / MANIFEST_FILENAME
    document = json.loads(path.read_text(encoding="utf-8"))
    del document["format_version"]
    document.update(changes)
    path.write_text(json.dumps(document, ensure_ascii=False, indent=2), encoding="utf-8")


def test_compare_reads_failed_policies_without_coordinates(tmp_path, capsys) -> None:
    """실패한 계약에 `run_id` 와 `scenarios` 가 없는 이전 기록도 비교합니다."""
    a, b = tmp_path / "old", tmp_path / "new"
    _outputs(a, 1.5)
    _outputs(b, 1.5)
    failed = [{"policy_id": 0, "file": "pol", "error": "KeyError: 9", "detail": "", "state": "failed"}]
    _without_format_version(a, failed_policies=failed)

    assert main(["compare", str(a), str(b)]) == 0
    assert "by_policy byte-identical" in capsys.readouterr().out
    (policy,) = read_manifest(a, strict=False).failed
    assert (policy.policy_id, policy.run_id, policy.scenarios) == (0, 0, (0, 1))
    with pytest.raises(ValueError, match="The format version does not match"):
        read_manifest(a)


def test_compare_names_a_missing_required_field_in_json_mode(tmp_path, capsys) -> None:
    """모든 버전에 있는 항목이 빠진 기록이면 그 이름을 적고 1 로 끝납니다. `--json` 이면 stdout 을 비워 둡니다."""
    a, b = tmp_path / "old", tmp_path / "new"
    _outputs(a, 1.5)
    _outputs(b, 1.5)
    _without_format_version(a)
    path = a / MANIFEST_FILENAME
    document = json.loads(path.read_text(encoding="utf-8"))
    del document["run_ids"]
    path.write_text(json.dumps(document), encoding="utf-8")

    assert main(["compare", "--json", str(a), str(b)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "The shard record of A has no 'run_ids' entry, so nothing is compared" in captured.err
