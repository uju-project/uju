"""`uju compare` 가 두 산출물 폴더를 산출물마다 정한 규칙으로 비교하는지 확인합니다.

산출물(parquet)과 샤드 기록만 읽으므로, 모델 없이 작은 산출물 폴더를 만듭니다.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from uju.cli.main import main
from uju.run import compare, framediff
from uju.run.manifest import MANIFEST_FILENAME, Manifest
from uju.run.slices import plan_shares

STEM = "P"
ROWS = 4
SCENARIOS = 2
MONTHS = 3
RUN_ID = 7


def _policy() -> pd.DataFrame:
    return pd.DataFrame(
        {"V": [1.5, 2.5, 3.5, 4.5], "W": [10.0, 20.0, 30.0, 40.0]},
        index=pd.Index(np.arange(ROWS), name="policy_id"),
    )


def _scenario() -> pd.DataFrame:
    return pd.DataFrame(
        {"V": [1234.5, 2345.25], "W": [98765.0, 87654.0]},
        index=pd.Index(np.arange(SCENARIOS), name="scenario_id"),
    )


def _month() -> pd.DataFrame:
    return pd.DataFrame(
        {"V": [100.0, 200.0, 300.0], "W": [7.0, 8.0, 9.0]},
        index=pd.Index(np.arange(MONTHS), name="month"),
    )


def _write(
    out_dir: Path,
    *,
    by_policy: pd.DataFrame | None = None,
    by_scenario: pd.DataFrame | None = None,
    by_month: pd.DataFrame | None = None,
    policies: tuple[int, int] = (0, ROWS),
    **fields: object,
) -> Path:
    """산출물 셋과 샤드 기록이 있는 폴더를 만듭니다."""
    target = out_dir / str(RUN_ID)
    target.mkdir(parents=True, exist_ok=True)
    frames = {
        "by_policy": _policy() if by_policy is None else by_policy,
        "by_scenario": _scenario() if by_scenario is None else by_scenario,
        "by_month": _month() if by_month is None else by_month,
    }
    for part, frame in frames.items():
        frame.to_parquet(target / f"{STEM}.{part}.parquet")
    Manifest(
        num_scenarios=SCENARIOS,
        projection_months=MONTHS,
        run_ids=(RUN_ID,),
        policies=policies,
        scenarios=(0, SCENARIOS),
        files=plan_shares([(STEM, ROWS)], policies),
        build_digest=str(fields.pop("build_digest", "abc")),
        **fields,
    ).write(out_dir)
    return out_dir


def _compare(tmp_path: Path, capsys, *argv: str) -> tuple[int, str, str]:
    status = main(["compare", str(tmp_path / "a"), str(tmp_path / "b"), *argv])
    captured = capsys.readouterr()
    return status, captured.out, captured.err


def _document(out: str) -> dict:
    document = json.loads(out)
    assert document["format_version"] == 1
    return document


def _bumped(frame: pd.DataFrame, row: int, column: str, value: float) -> pd.DataFrame:
    changed = frame.copy()
    changed.iloc[row, changed.columns.get_loc(column)] = value
    return changed


def test_identical_folders_pass_with_one_ok_line_per_output(tmp_path, capsys) -> None:
    _write(tmp_path / "a")
    _write(tmp_path / "b")

    status, out, _err = _compare(tmp_path, capsys)

    assert status == 0
    assert f"[ok] {RUN_ID}/{STEM}.by_policy byte-identical (4 rows x 2 columns)" in out
    assert f"[ok] {RUN_ID}/{STEM}.by_scenario max relative 0.0e+00" in out
    assert out.count("[ok]") == 3
    assert "[done] All 3 outputs are within the rule" in out


def test_aggregate_last_digit_noise_passes_the_default_relative_rule(tmp_path, capsys) -> None:
    _write(tmp_path / "a")
    month = _month()
    month["V"] = np.nextafter(month["V"].to_numpy(), np.inf)  # 더하는 순서가 다를 때의 차이만 한 크기(상대 1e-16)
    _write(tmp_path / "b", by_month=month)

    status, out, _err = _compare(tmp_path, capsys)

    assert status == 0
    line = next(text for text in out.splitlines() if "by_month" in text)
    assert line.startswith("[ok]") and f"rule relative {compare.AGGREGATE_RTOL:g}" in line


def test_aggregate_difference_beyond_the_default_fails_and_names_the_cell(tmp_path, capsys) -> None:
    _write(tmp_path / "a")
    scenario = _scenario()
    _write(tmp_path / "b", by_scenario=_bumped(scenario, 1, "W", scenario.iloc[1, 1] * (1 + 1e-9)))

    status, out, err = _compare(tmp_path, capsys)

    assert status == 1
    assert f"[error] {RUN_ID}/{STEM}.by_scenario max relative 1.0e-09" in err
    assert "1 cells outside" in err
    assert "row (scenario_id=1), W: A 87654.0, B " in err
    assert "[failed] 1 of 3 outputs are outside the rule" in err
    # 규칙을 벗어난 산출물만 stderr 에 출력합니다. 나머지 둘은 `[ok]` 줄입니다.
    assert out.count("[ok]") == 2 and "by_scenario" not in out


def test_by_policy_is_bytes_by_default_and_a_tolerance_relaxes_every_output(tmp_path, capsys) -> None:
    _write(tmp_path / "a")
    policy = _policy()
    _write(tmp_path / "b", by_policy=_bumped(policy, 2, "V", float(np.nextafter(policy.iloc[2, 0], np.inf))))

    status, _out, err = _compare(tmp_path, capsys)
    assert status == 1
    assert f"[error] {RUN_ID}/{STEM}.by_policy 1 cells differ in bytes" in err
    assert "row (policy_id=2), V: A 3.5, B 3.5000000000000004" in err

    status, out, _err = _compare(tmp_path, capsys, "--rtol", "1e-12")
    assert status == 0
    assert f"[ok] {RUN_ID}/{STEM}.by_policy max relative " in out and "rule relative 1e-12" in out


def test_absolute_tolerance_alone_is_an_absolute_rule(tmp_path, capsys) -> None:
    _write(tmp_path / "a")
    _write(tmp_path / "b", by_month=_bumped(_month(), 0, "W", 7.01))

    assert _compare(tmp_path, capsys, "--atol", "0.001")[0] == 1
    status, out, _err = _compare(tmp_path, capsys, "--atol", "0.1", "--json")
    assert status == 0
    rules = {item["kind"]: item["rule"] for item in _document(out)["outputs"]}
    assert rules["by_month"] == {"kind": "absolute", "rtol": 0.0, "atol": 0.1}
    assert rules["by_policy"] == rules["by_month"]


def test_nan_in_the_same_place_is_equal_and_a_lonely_nan_is_not(tmp_path, capsys) -> None:
    failed_row = _bumped(_bumped(_policy(), 1, "V", np.nan), 1, "W", np.nan)  # A 에서 실패한 계약의 행
    _write(tmp_path / "a", by_policy=failed_row)
    _write(tmp_path / "b", by_policy=failed_row)
    assert _compare(tmp_path, capsys)[0] == 0

    _write(tmp_path / "b")  # B 는 그 계약을 계산했습니다
    status, out, err = _compare(tmp_path, capsys, "--rtol", "1", "--json")
    assert status == 1
    assert "2 cells are NaN on one side only" in err
    policy = next(item for item in _document(out)["outputs"] if item["kind"] == "by_policy")
    assert policy["nan_mismatches"] == 2 and policy["cells_outside"] == 2 and policy["passed"] is False
    assert {(tuple(cell["index"]), cell["column"], cell["a"], cell["abs"]) for cell in policy["worst"]} == {
        ((1,), "V", None, None),
        ((1,), "W", None, None),
    }


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        (lambda frame: frame.iloc[:-1], framediff.PROBLEM_ROWS),
        (lambda frame: frame.rename(columns={"W": "X"}), framediff.PROBLEM_COLUMNS),
        (lambda frame: frame[["W", "V"]], framediff.PROBLEM_COLUMNS),
        (lambda frame: frame.set_axis(pd.Index([0, 1, 2, 9], name="policy_id")), framediff.PROBLEM_INDEX),
        (lambda frame: frame.rename_axis("row"), framediff.PROBLEM_INDEX),
        (lambda frame: frame.astype({"V": np.float32}), framediff.PROBLEM_DTYPES),
    ],
)
def test_shape_differences_stop_before_values_whatever_the_tolerance(tmp_path, capsys, change, problem) -> None:
    _write(tmp_path / "a")
    _write(tmp_path / "b", by_policy=change(_policy()))

    status, out, err = _compare(tmp_path, capsys, "--json")

    assert status == 1
    policy = next(item for item in _document(out)["outputs"] if item["kind"] == "by_policy")
    assert policy["problem"] == problem and policy["passed"] is False
    assert f"[error] {RUN_ID}/{STEM}.by_policy " in err
    if problem != framediff.PROBLEM_DTYPES:
        # 행과 열의 수가 다르면 허용 오차와 무관하게 실패합니다. 자료형은 바이트로 비교할 때만 봅니다.
        assert _compare(tmp_path, capsys, "--rtol", "1")[0] == 1


def test_index_difference_names_the_first_row(tmp_path, capsys) -> None:
    _write(tmp_path / "a")
    _write(tmp_path / "b", by_policy=_policy().set_axis(pd.Index([0, 1, 2, 9], name="policy_id")))

    _status, _out, err = _compare(tmp_path, capsys)

    assert "indexes differ: first at row 3: A (3,), B (9,) (1 row differs)" in err


def test_identity_fields_are_reported_side_by_side_but_not_judged(tmp_path, capsys) -> None:
    _write(tmp_path / "a", build_digest="old", model_version="1.4.1", params=(("YEAR_END_MONTH", 12),))
    _write(tmp_path / "b", build_digest="new", model_version="1.4.2", params=(("YEAR_END_MONTH", 12),))

    status, out, err = _compare(tmp_path, capsys)
    assert status == 0
    assert 'build_digest          differs  "old" / "new"' in out
    assert 'params                same  {"YEAR_END_MONTH": 12}' in out
    assert "[info] 2 identity fields differ (build_digest, model_version); not part of the value verdict" in out

    status, out, err = _compare(tmp_path, capsys, "--json")
    document = _document(out)
    assert document["manifest_diff"] == {"build_digest": ["old", "new"], "model_version": ["1.4.1", "1.4.2"]}
    assert document["manifest"]["policies"] == [[0, ROWS], [0, ROWS]]
    assert document["manifest"]["failed_policy_count"] == [0, 0]
    assert "build_digest" in err  # 사람이 읽는 표는 stderr 에 출력합니다


def test_different_slices_cannot_be_compared_and_write_no_document(tmp_path, capsys) -> None:
    _write(tmp_path / "a")
    _write(tmp_path / "b", by_policy=_policy().iloc[:2], policies=(0, 2))

    human = _compare(tmp_path, capsys)
    status, out, err = _compare(tmp_path, capsys, "--json")

    assert status == human[0] == 1
    assert out == ""
    assert (
        "[failed] The outputs do not share coordinates to compare, so values are not read: policies A [0, 4] / B [0, 2]"
        in err
    )


def test_group_tables_that_differ_cannot_be_compared(tmp_path, capsys) -> None:
    _write(tmp_path / "a", group_by=("PLAN_CODE",), groups=((1,), (2,)))
    _write(tmp_path / "b", group_by=("PLAN_CODE",), groups=((1,), (3,)))

    status, _out, err = _compare(tmp_path, capsys)

    assert status == 1 and "groups A [[1], [2]] / B [[1], [3]]" in err


def test_json_document_carries_every_output_with_its_rule_and_the_same_exit_code(tmp_path, capsys) -> None:
    _write(tmp_path / "a")
    _write(tmp_path / "b", by_month=_bumped(_month(), 2, "V", 300.0 * (1 + 1e-6)))

    human, _out, _err = _compare(tmp_path, capsys)
    status, out, _err = _compare(tmp_path, capsys, "--json")

    assert status == human == 1
    document = _document(out)
    assert document["passed"] is False and document["exit_code"] == 1
    assert Path(document["a"]) == tmp_path / "a" and Path(document["b"]) == tmp_path / "b"
    assert [(item["run_id"], item["stem"], item["kind"]) for item in document["outputs"]] == [
        (RUN_ID, STEM, "by_policy"),
        (RUN_ID, STEM, "by_scenario"),
        (RUN_ID, STEM, "by_month"),
    ]
    policy, scenario, month = document["outputs"]
    assert policy["rule"] == {"kind": "bytes", "rtol": 0.0, "atol": 0.0} and policy["passed"] is True
    assert scenario["rule"] == {"kind": "relative", "rtol": compare.AGGREGATE_RTOL, "atol": 0.0}
    assert month["passed"] is False and month["problem"] is None and month["cells_outside"] == 1
    assert month["rows"] == MONTHS and month["columns"] == 2 and month["index_names"] == ["month"]
    # 상대 차이는 |A - B| / |B| 입니다.
    assert month["max_rel"] == pytest.approx(1e-6, rel=1e-5)
    (cell,) = month["worst"]
    assert cell["index"] == [2] and cell["column"] == "V" and cell["a"] == 300.0 and cell["outside"] is True


def test_missing_manifest_or_output_file_fails(tmp_path, capsys) -> None:
    _write(tmp_path / "a")
    status, out, err = _compare(tmp_path, capsys, "--json")
    assert status == 1 and out == ""
    assert "[failed] Cannot read the shard record of B, so nothing is compared: Shard record not found" in err

    _write(tmp_path / "b")
    (tmp_path / "b" / str(RUN_ID) / f"{STEM}.by_month.parquet").unlink()
    status, out, err = _compare(tmp_path, capsys, "--json")
    assert status == 1
    month = next(item for item in _document(out)["outputs"] if item["kind"] == "by_month")
    assert month["problem"] == framediff.PROBLEM_MISSING
    assert f"[error] {RUN_ID}/{STEM}.by_month file not found: B " in err


def test_a_manifest_of_another_format_version_is_compared_with_a_notice(tmp_path, capsys) -> None:
    """샤드 기록의 형식 버전이 달라도 비교하고 `[info]` 로 알립니다.

    `uju merge` 와 `uju retry` 는 거절합니다(`test_compare_old_format.py`).
    """
    _write(tmp_path / "a")
    _write(tmp_path / "b")
    path = tmp_path / "b" / MANIFEST_FILENAME
    document = json.loads(path.read_text(encoding="utf-8"))
    document["format_version"] = 99
    path.write_text(json.dumps(document), encoding="utf-8")

    status, out, _err = _compare(tmp_path, capsys)

    assert status == 0
    assert "The shard record of B has an old format" in out and "The format version does not match" in out


@pytest.mark.parametrize("value", ["-1e-9", "nan", "inf", "abc"])
def test_a_bad_tolerance_is_a_usage_error(tmp_path, capsys, value) -> None:
    _write(tmp_path / "a")
    _write(tmp_path / "b")

    with pytest.raises(SystemExit) as stopped:
        _compare(tmp_path, capsys, "--rtol", value)

    assert stopped.value.code == 2


def test_default_rules_follow_the_meaning_of_each_output() -> None:
    assert compare.default_rule("by_policy") == compare.Rule(compare.RULE_BYTES)
    for part in ("by_scenario", "by_month"):
        assert compare.default_rule(part) == compare.Rule(compare.RULE_RELATIVE, rtol=compare.AGGREGATE_RTOL)
    # fast-math 로 컴파일한 빌드의 차이(상대 8e-14)도 기본 규칙 안입니다.
    assert 8e-14 < compare.AGGREGATE_RTOL
    assert compare.choose_rule("by_policy", rtol=1e-9) == compare.Rule(compare.RULE_RELATIVE, 1e-9, 0.0)


def test_bytes_rule_tells_signed_zeros_apart_but_a_tolerance_does_not() -> None:
    left = pd.DataFrame({"V": [0.0, 1.0]})
    right = pd.DataFrame({"V": [-0.0, 1.0]})

    assert framediff.compare_frames(left, right, compare.Rule(compare.RULE_BYTES)).cells_outside == 1
    assert framediff.compare_frames(left, right, compare.Rule(compare.RULE_ABSOLUTE)).passed


def test_an_infinity_is_only_equal_to_the_same_infinity() -> None:
    left = pd.DataFrame({"V": [np.inf, 1.0]})

    assert framediff.compare_frames(left, left.copy(), compare.Rule(compare.RULE_RELATIVE, rtol=1e-12)).passed
    other = pd.DataFrame({"V": [1e308, 1.0]})
    result = framediff.compare_frames(left, other, compare.Rule(compare.RULE_RELATIVE, rtol=10.0))
    assert result.cells_outside == 1 and result.max_abs == 0.0


def test_a_by_policy_rounding_difference_points_at_rtol(tmp_path, capsys) -> None:
    """`by_policy` 의 차이가 모두 반올림 차이면 `[error]` 다음에 `--rtol` 을 권합니다.

    시나리오로 나눠 합친 `by_policy` 는 더하는 순서가 달라 반올림 차이가 있습니다. 기본 규칙은 `by_policy` 를 바이트로
    비교하므로 안내가 필요합니다.
    """
    _write(tmp_path / "a")
    policy = _policy()
    _write(tmp_path / "b", by_policy=_bumped(policy, 2, "V", float(np.nextafter(policy.iloc[2, 0], np.inf))))

    status, _out, err = _compare(tmp_path, capsys)

    assert status == 1
    assert f"Compare with --rtol {compare.AGGREGATE_RTOL:g}" in err


def test_a_real_by_policy_difference_does_not_point_at_rtol(tmp_path, capsys) -> None:
    _write(tmp_path / "a")
    _write(tmp_path / "b", by_policy=_bumped(_policy(), 2, "V", 4.5))

    status, _out, err = _compare(tmp_path, capsys)

    assert status == 1
    assert "--rtol" not in err
