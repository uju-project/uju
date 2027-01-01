"""`uju retry` 가 실패한 계약만 다시 계산해 산출물 폴더를 고치는 것을 검사합니다.

계산은 가짜 `main.py` 가 합니다. 실행 입력을 stdin 으로 받아 `policy_rows` 의 행만 있는 산출물과 기록을 씁니다. 다시
실패시킬 계약의 번호는 작업 폴더의 `stub.json` 에 적습니다. 실제 모델의 값은 `test_cli_retry_e2e.py` 가 검사합니다.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from uju import __version__ as UJU_VERSION
from uju import config as uju_config
from uju.build import cache as buildcache
from uju.build import marker as buildmarker
from uju.cli import retry_cmd, target
from uju.cli.main import main as cli_main
from uju.run.manifest import EXIT_PARTIAL, FailedPolicy, Manifest, read_manifest
from uju.run.retry import RETRY_DIRNAME, RETRY_LOG_FILENAME
from uju.run.slices import plan_shares
from uju.tables.signatures import file_signatures, table_content_digest

STEM = "P"
ROWS = 6
SCENARIOS = 2
MONTHS = 3
RUN_ID = 7

STUB_SOURCE = """
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from uju.run.manifest import EXIT_PARTIAL, FailedPolicy, Manifest
from uju.run.slices import plan_shares, policy_files, policy_row_counts

BUILD_INFO = {
    "uju_version": __UJU_VERSION__, "uju_source": __UJU_SOURCE__, "model_version": "", "model_digest": ""
}
BUILD_DIGEST = __BUILD_DIGEST__


def main():
    job = json.loads(sys.stdin.read())
    control = Path("stub.json")
    fail_policies = json.loads(control.read_text(encoding="utf-8")) if control.is_file() else []
    out_dir, (run_id,) = Path(job["out_dir"]), job["run_ids"]
    (out_dir / str(run_id)).mkdir(parents=True)
    (out_dir / "run.log").write_text(f"stub retry of run_id {run_id}\\n", encoding="utf-8")
    failed = []
    for stem, rows in job["policy_rows"].items():
        ids = np.array(rows, dtype=np.float64)
        lost = np.isin(ids, fail_policies)
        failed += [
            FailedPolicy(int(pid), stem, "KeyError: still", "table 'T'", run_id, tuple(job["scenarios"]))
            for pid in ids[lost]
        ]
        good = float((~lost).sum())
        outputs = {
            # 다시 계산한 값은 번호의 10배라 원래 값(번호)과 구별됩니다.
            "by_policy": pd.Series(np.where(lost, np.nan, ids * 10.0), index=pd.Index(rows, name="policy_id")),
            "by_scenario": pd.Series(good, index=pd.RangeIndex(job["num_scenarios"], name="scenario_id")),
            "by_month": pd.Series(good, index=pd.RangeIndex(job["projection_months"], name="month")),
        }
        for kind, values in outputs.items():
            values.to_frame("V").to_parquet(out_dir / str(run_id) / f"{stem}.{kind}.parquet")
    Manifest(
        num_scenarios=job["num_scenarios"],
        projection_months=job["projection_months"],
        run_ids=(run_id,),
        policies=tuple(job["policies"]),
        scenarios=tuple(job["scenarios"]),
        files=plan_shares(policy_row_counts(policy_files(job["policy_dir"])), job["policies"]),
        build_digest=BUILD_DIGEST,
        vars=tuple((name, time) for name, time in job["vars"]),
        valuation_year=job["valuation_year"],
        valuation_month=job["valuation_month"],
        table_content_digest=job["table_content_digest"],
        policy_digests=tuple(job["policy_digests"].items()),
        failed=tuple(failed),
        policy_rows=tuple((stem, tuple(rows)) for stem, rows in job["policy_rows"].items()),
    ).write(out_dir)
    sys.exit(EXIT_PARTIAL if failed else 0)


if __name__ == "__main__":
    main()
"""

CONFIG = """[run]
valuation_year = 2026
valuation_month = 2
projection_months = 3
num_scenarios = 2
run_ids = [7]
policy_dir = 'policies'
out_dir = 'out'
"""


@pytest.fixture()
def app_root(tmp_path):
    """작업 폴더입니다. 가짜 `main.py` 도 이 폴더에서 실행됩니다."""
    (tmp_path / "uju.toml").write_text(CONFIG, encoding="utf-8")
    uju_config.set_config_path(tmp_path / "uju.toml")
    (tmp_path / "policies").mkdir()
    pd.DataFrame({"X": np.zeros(ROWS)}).to_parquet(tmp_path / "policies" / f"{STEM}.parquet")
    return tmp_path


def _build(app_root: Path, digest: str = "abc") -> Path:
    build = app_root / "build"
    build.mkdir(exist_ok=True)
    source = (
        STUB_SOURCE.replace("__UJU_VERSION__", repr(UJU_VERSION))
        .replace("__UJU_SOURCE__", repr(buildcache.uju_source_digest()))
        .replace("__BUILD_DIGEST__", repr(digest))
    )
    (build / "main.py").write_text(source, encoding="utf-8")
    buildmarker.write(build, {})
    return build


def _inputs() -> dict:
    """작업 폴더의 설정으로 실행했을 때 기록에 적히는 평가 연월과 지문입니다."""
    root = uju_config.app_root()
    policy = root / "policies" / f"{STEM}.parquet"
    return {
        "valuation_year": 2026,
        "valuation_month": 2,
        "table_content_digest": table_content_digest({}),
        "policy_digests": ((STEM, file_signatures([policy])[policy]),),
    }


def _write_target(
    folder: Path, failed_ids: list[int], run_id: int = RUN_ID, variables: tuple[tuple[str, int], ...] = (("V", 0),)
) -> None:
    """모든 계약을 계산한 산출물과 기록을 씁니다. 실패한 계약의 행은 NaN 이고 집계의 값은 성공한 계약의 수입니다.

    `run_id` 를 바꿔 여러 번 부르면 run_id 마다의 산출물이 생기고, 기록은 마지막에 쓴 것이 남습니다.
    """
    run = folder / str(run_id)
    run.mkdir(parents=True, exist_ok=True)
    values = np.arange(ROWS, dtype=np.float64)
    values[failed_ids] = np.nan
    good = float(ROWS - len(failed_ids))
    pd.DataFrame({"V": values}, index=pd.Index(range(ROWS), name="policy_id")).to_parquet(
        run / f"{STEM}.by_policy.parquet"
    )
    pd.DataFrame({"V": np.full(SCENARIOS, good)}, index=pd.Index(range(SCENARIOS), name="scenario_id")).to_parquet(
        run / f"{STEM}.by_scenario.parquet"
    )
    pd.DataFrame({"V": np.full(MONTHS, good)}, index=pd.Index(range(MONTHS), name="month")).to_parquet(
        run / f"{STEM}.by_month.parquet"
    )
    Manifest(
        num_scenarios=SCENARIOS,
        projection_months=MONTHS,
        run_ids=(RUN_ID,),
        policies=(0, ROWS),
        scenarios=(0, SCENARIOS),
        files=plan_shares([(STEM, ROWS)], (0, ROWS)),
        build_digest="abc",
        vars=variables,
        **_inputs(),
        failed=tuple(
            FailedPolicy(pid, STEM, "KeyError: x", "table 'T'", run_id=run_id, scenarios=(0, SCENARIOS))
            for pid in failed_ids
        ),
    ).write(folder)


def _by_policy(folder: Path, run_id: int = RUN_ID) -> np.ndarray:
    return pd.read_parquet(folder / str(run_id) / f"{STEM}.by_policy.parquet")["V"].to_numpy()


def _by_scenario(folder: Path, run_id: int = RUN_ID) -> np.ndarray:
    return pd.read_parquet(folder / str(run_id) / f"{STEM}.by_scenario.parquet")["V"].to_numpy()


def _final(text: str) -> str:
    lines = [line for line in text.splitlines() if line.startswith(("[done]", "[skip]", "[failed]"))]
    assert len(lines) == 1, text
    return lines[0]


# =============================================================================
# 다시 계산하기
# =============================================================================
def test_retry_patches_in_place_and_reports_what_still_fails(app_root, capsys) -> None:
    build = _build(app_root)
    out = app_root / "out"
    _write_target(out, failed_ids=[1, 4])
    (app_root / "stub.json").write_text("[4]", encoding="utf-8")

    code = retry_cmd.retry(str(build), str(out))

    assert code == EXIT_PARTIAL
    values = _by_policy(out)
    np.testing.assert_array_equal(values[[0, 1, 2, 3, 5]], [0.0, 10.0, 2.0, 3.0, 5.0])
    assert np.isnan(values[4])
    assert np.array_equal(_by_scenario(out), np.full(SCENARIOS, 5.0))
    record = read_manifest(out)
    assert [(item.policy_id, item.error) for item in record.failed] == [(4, "KeyError: still")]
    assert record.whole and not record.patch
    captured = capsys.readouterr()
    assert "[ok] the run inputs, build and model match the shard record" in captured.out
    assert _final(captured.out).startswith("[done] Retried 2: 1 succeeded, 1 failed again")
    assert "[warning] 1 policy failed again" in captured.err and "table 'T'" in captured.err
    assert (out / RETRY_LOG_FILENAME).is_file() and not (out / RETRY_DIRNAME).exists()
    assert "stub retry" in (out / RETRY_LOG_FILENAME).read_text(encoding="utf-8")

    # 원인을 고친 뒤 남은 하나를 다시 계산합니다.
    (app_root / "stub.json").unlink()
    code = retry_cmd.retry(str(build), str(out))

    assert code == 0
    assert _by_policy(out)[4] == 40.0
    assert np.array_equal(_by_scenario(out), np.full(SCENARIOS, 6.0))
    assert read_manifest(out).failed == ()
    assert _final(capsys.readouterr().out).startswith("[done] Retried 1: 1 succeeded, 0 failed again")

    # 실패한 계약이 없으면 실행하지 않습니다.
    assert retry_cmd.retry(str(build), str(out)) == 0
    assert _final(capsys.readouterr().out).startswith("[skip] There are no failed policies to rerun")


@pytest.mark.parametrize("quiet", [False, True])
def test_retry_hands_the_output_level_to_the_runner(app_root, monkeypatch, capsys, quiet) -> None:
    """`uju -q retry` 는 `main.py` 도 INFO 를 출력하지 않게 합니다."""
    from uju.cli import output as cli_output

    build = _build(app_root)
    out = app_root / "out"
    _write_target(out, failed_ids=[1])
    steps: list[dict] = []
    launch = retry_cmd.launch_runner

    def recording_launch(script, job):
        steps.append(job)
        return launch(script, job)

    monkeypatch.setattr(retry_cmd, "launch_runner", recording_launch)
    if quiet:
        cli_output.set_verbosity(cli_output.QUIET)

    assert retry_cmd.retry(str(build), str(out)) == 0
    assert [step["quiet"] for step in steps] == [quiet]
    assert _final(capsys.readouterr().out).startswith("[done] Retried 1: 1 succeeded, 0 failed again")


def test_retry_with_out_fixes_a_copy_and_leaves_the_target(app_root) -> None:
    build = _build(app_root)
    out = app_root / "out"
    _write_target(out, failed_ids=[1])

    code = retry_cmd.retry(str(build), str(out), str(app_root / "copy"))

    assert code == 0
    assert _by_policy(app_root / "copy")[1] == 10.0 and read_manifest(app_root / "copy").failed == ()
    assert np.isnan(_by_policy(out)[1]) and len(read_manifest(out).failed) == 1
    assert not (out / RETRY_LOG_FILENAME).exists() and (app_root / "copy" / RETRY_LOG_FILENAME).is_file()
    with pytest.raises(ValueError, match="is the folder to repair or is inside it"):
        retry_cmd.retry(str(build), str(out), str(out / "inner"))


# =============================================================================
# 실행하기 전의 비교
# =============================================================================
@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("num_scenarios = 3", "num_scenarios"),
        ("projection_months = 4", "projection_months"),
        ("run_ids = [9]", "run_ids"),
    ],
)
def test_retry_stops_before_launching_when_the_run_input_differs(app_root, change, message) -> None:
    build = _build(app_root)
    out = app_root / "out"
    _write_target(out, failed_ids=[1])
    key = change.split(" = ")[0]
    lines = [change if line.startswith(f"{key} = ") else line for line in CONFIG.splitlines()]
    (app_root / "uju.toml").write_text("\n".join(lines) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match="The run inputs of the retry differ from the shard record") as caught:
        retry_cmd.retry(str(build), str(out))

    assert message in str(caught.value)
    assert np.isnan(_by_policy(out)[1]), "산출물을 고쳤습니다"


def test_retry_stops_when_the_build_or_the_policy_files_differ(app_root) -> None:
    out = app_root / "out"
    _write_target(out, failed_ids=[1])

    with pytest.raises(ValueError, match="the builds differ") as caught:
        retry_cmd.retry(str(_build(app_root, digest="zzz")), str(out))
    message = str(caught.value)
    assert "[run] and [build] settings" in message and "the same as in the run that made the shard" in message
    assert "pass the same --model to retry" in message

    build = _build(app_root)
    pd.DataFrame({"X": np.zeros(ROWS + 1)}).to_parquet(app_root / "policies" / f"{STEM}.parquet")
    with pytest.raises(ValueError, match="policy file list"):
        retry_cmd.retry(str(build), str(out))


def test_retry_stops_when_the_valuation_changed_since_the_shard(app_root) -> None:
    out = app_root / "out"
    _write_target(out, failed_ids=[1])
    build = _build(app_root)

    (app_root / "uju.toml").write_text(CONFIG.replace("valuation_month = 2", "valuation_month = 3"), "utf-8")
    with pytest.raises(ValueError, match="valuation year and month") as caught:
        retry_cmd.retry(str(build), str(out))
    assert "the same as in the run that made the shard" in str(caught.value)


def test_retry_accepts_fixed_policy_contents(app_root) -> None:
    """계약 자료를 고친 뒤 다시 계산할 수 있어야 하므로 계약 파일의 내용은 비교하지 않습니다."""
    out = app_root / "out"
    _write_target(out, failed_ids=[1])
    build = _build(app_root)
    pd.DataFrame({"X": np.ones(ROWS)}).to_parquet(app_root / "policies" / f"{STEM}.parquet")

    assert retry_cmd.retry(str(build), str(out)) == 0


def test_retry_refuses_a_patch_record_and_a_folder_without_one(app_root, tmp_path) -> None:
    build = _build(app_root)
    with pytest.raises(ValueError, match="Shard record not found"):
        retry_cmd.retry(str(build), str(tmp_path / "nowhere"))
    out = app_root / "out"
    _write_target(out, failed_ids=[1])
    record = read_manifest(out)
    Manifest(**{**record.__dict__, "path": None, "policy_rows": ((STEM, (1,)),)}).write(out)
    with pytest.raises(ValueError, match="This is a patch record"):
        retry_cmd.retry(str(build), str(out))


# =============================================================================
# 실패한 run_id 와 시나리오 구간
# =============================================================================
def test_retry_refuses_a_folder_whose_aggregate_is_half(app_root) -> None:
    """시나리오 구간의 일부에서만 실패한 계약은 고칠 수 없습니다. 다시 계산하면 성공한 구간의 값을 두 번 더합니다."""
    build = _build(app_root)
    out = app_root / "out"
    _write_target(out, failed_ids=[1])
    record = read_manifest(out)
    half = FailedPolicy(1, STEM, "KeyError: x", run_id=RUN_ID, scenarios=(0, 1))
    Manifest(**{**record.__dict__, "path": None, "failed": (half,)}).write(out)

    with pytest.raises(ValueError, match="1 policy failed in only some scenario ranges") as caught:
        retry_cmd.retry(str(build), str(out))

    assert "uju run --policies 0:6" in str(caught.value)
    assert np.isnan(_by_policy(out)[1]), "산출물을 고쳤습니다"


def test_retry_runs_only_the_run_id_that_failed(app_root, capsys) -> None:
    """run_id 8 에서만 실패했으면 run_id 7 의 집계는 바뀌지 않습니다."""
    other = RUN_ID + 1
    (app_root / "uju.toml").write_text(CONFIG.replace("run_ids = [7]", f"run_ids = [{RUN_ID}, {other}]"), "utf-8")
    uju_config.reload()
    build = _build(app_root)
    out = app_root / "out"
    _write_target(out, failed_ids=[])
    _write_target(out, failed_ids=[1], run_id=other)
    record = read_manifest(out)
    failed = (FailedPolicy(1, STEM, "KeyError: x", "table 'T'", run_id=other, scenarios=(0, SCENARIOS)),)
    Manifest(**{**record.__dict__, "path": None, "run_ids": (RUN_ID, other), "failed": failed}).write(out)

    code = retry_cmd.retry(str(build), str(out))

    assert code == 0
    np.testing.assert_array_equal(_by_scenario(out), np.full(SCENARIOS, float(ROWS)))
    np.testing.assert_array_equal(_by_scenario(out, other), np.full(SCENARIOS, float(ROWS)))
    assert _by_policy(out, other)[1] == 10.0 and read_manifest(out).failed == ()
    assert _final(capsys.readouterr().out).startswith("[done] Retried 1: 1 succeeded, 0 failed again")


def test_retry_finishes_an_interrupted_apply_first(app_root, capsys) -> None:
    """이전 재시도가 고친 파일을 옮기다 중단됐으면 먼저 마저 옮깁니다."""
    from uju.run.patch import STAGED_DIRNAME

    build = _build(app_root)
    out = app_root / "out"
    _write_target(out, failed_ids=[1, 4])
    # 이전 재시도가 계약 1 을 고친 파일과 기록을 만들고 옮기기 전에 중단된 상태입니다.
    staged = out / RETRY_DIRNAME / STAGED_DIRNAME
    (staged / str(RUN_ID)).mkdir(parents=True)
    fixed = np.arange(ROWS, dtype=np.float64)
    fixed[1], fixed[4] = 10.0, np.nan
    pd.DataFrame({"V": fixed}, index=pd.Index(range(ROWS), name="policy_id")).to_parquet(
        staged / str(RUN_ID) / f"{STEM}.by_policy.parquet"
    )
    record = read_manifest(out)
    Manifest(**{**record.__dict__, "path": None, "failed": (record.failed[1],)}).write(staged)

    code = retry_cmd.retry(str(build), str(out))

    assert code == 0
    assert "[info] Finished moving the files the last retry left half moved" in capsys.readouterr().out
    np.testing.assert_array_equal(_by_policy(out), [0.0, 10.0, 2.0, 3.0, 40.0, 5.0])
    assert read_manifest(out).failed == ()


# =============================================================================
# `uju retry OUT_DIR [--out OUT_DIR]` 가 빌드를 고르는 방법
# =============================================================================
@pytest.mark.parametrize(
    ("argv", "expected_out"),
    [
        (["retry", "out"], None),
        (["retry", "out", "--out", "copy"], "copy"),
        (["retry", "-C", "{root}", "out"], None),
    ],
)
def test_retry_command_builds_from_the_model_path_of_the_work_folder(app_root, monkeypatch, argv, expected_out) -> None:
    """모델은 작업 폴더 설정의 `[model] path` 에서, 기록 변수는 고칠 폴더의 샤드 기록에서 읽습니다. 설정의
    `[[run.vars]]` 는 보지 않습니다.
    """
    build = _build(app_root)
    # 저장 시점이 기본값 0 이면 기록에서 읽은 값인지 알 수 없으므로 다른 값을 씁니다. 지평선(`projection_months = 3`)
    # 안의 시점이어야 합니다.
    (app_root / "uju.toml").write_text(
        "[model]\npath = 'deploy'\n\n[[run.vars]]\nname = \"OTHER\"\ntime = 1\n\n" + CONFIG, encoding="utf-8"
    )
    _write_target(app_root / "out", failed_ids=[1], variables=(("OUT", 2),))
    monkeypatch.chdir(app_root)
    uju_config.reload()
    searches = _searches(monkeypatch, build)
    calls: list[tuple[object, ...]] = []
    monkeypatch.setattr(retry_cmd, "retry", lambda *given: calls.append(given) or 0)
    argv = [item.replace("{root}", str(app_root)) for item in argv]
    assert cli_main(["-C", str(app_root), *argv]) == 0
    assert searches == [([("OUT", 2)], True)]
    assert calls == [(build.resolve(), "out", expected_out)]


def _searches(monkeypatch, build: Path) -> list[tuple[object, ...]]:
    """`target.find_build` 가 받은 기록 변수와 빌드를 허락했는지를 모읍니다. 찾은 빌드는 `build` 입니다."""
    found: list[tuple[object, ...]] = []

    def find_build(variables, root, *, allow_build=True):
        found.append((list(variables), allow_build))
        return build.resolve()

    monkeypatch.setattr(target, "find_build", find_build)
    return found


def test_retry_falls_back_to_the_model_package_under_the_app_root(app_root, monkeypatch, capsys) -> None:
    """`[model] path` 가 없으면 작업 폴더 바로 아래의 모델 패키지를 씁니다. `uju run` 과 순서가 같습니다.

    `[model] path` 없이 실행한 결과도 재시도할 수 있어야 합니다.
    """
    build = _build(app_root)
    package = app_root / "shop"
    package.mkdir()
    (package / "__init__.py").write_text("from uju import Uju\n\n\nclass Model(Uju):\n    pass\n", encoding="utf-8")
    # 저장 시점은 지평선(`projection_months = 3`) 안이어야 합니다. 그보다 뒤면 빌드하기 전에 중단합니다.
    uju_config.reload()
    _write_target(app_root / "out", failed_ids=[1], variables=(("OUT", 2),))
    monkeypatch.chdir(app_root)
    searches = _searches(monkeypatch, build)
    calls: list[tuple[object, ...]] = []
    monkeypatch.setattr(retry_cmd, "retry", lambda *given: calls.append(given) or 0)

    assert cli_main(["-C", str(app_root), "retry", "out"]) == 0
    assert searches == [([("OUT", 2)], True)]
    assert calls == [(build.resolve(), "out", None)]


def test_retry_without_a_model_path_says_to_match_the_run_that_made_the_part(app_root, monkeypatch, capsys) -> None:
    """모델을 찾지 못하면 중단합니다. 오류에 설정할 항목과, 그 산출물을 만든 실행의 모델을 써야 한다는 것을 적습니다."""
    calls: list[object] = []
    monkeypatch.setattr(retry_cmd, "retry", lambda *args, **kwargs: calls.append(args) or 0)

    assert cli_main(["-C", str(app_root), "retry", "out"]) == 1

    message = capsys.readouterr().err
    assert message.startswith("[failed] ")
    assert "[model] path" in message and "a model package directly under" in message
    assert "must match the run that made the shard" in message
    assert calls == []
