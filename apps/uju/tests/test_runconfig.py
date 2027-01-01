"""`uju run` 이 실행 입력을 만들어 빌드의 `main.py` 에 넘기는 것을 검사합니다."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from uju import __version__ as UJU_VERSION
from uju import config as uju_config
from uju.build import cache as buildcache
from uju.build import marker as buildmarker
from uju.cli import run_cmd
from uju.run.job import JOB_KEYS, assemble_job, root_job, slice_overrides
from uju.run.launch import run_script
from uju.tables.signatures import table_files_digest

BUILD_INFO = {"uju_version": UJU_VERSION, "uju_source": buildcache.uju_source_digest()}

#: 실행에 필요한 값을 모두 적은 `[run]` 입니다. 계약은 3건입니다.
RUN = """\
[run]
valuation_year = 2026
valuation_month = 2
projection_months = 1200
num_scenarios = 2
policy_dir = 'policies'
"""


@pytest.fixture()
def config_path(tmp_path: Path):
    path = tmp_path / "uju.toml"
    uju_config.set_config_path(path)
    return path


@pytest.fixture()
def build_dir(tmp_path: Path) -> Path:
    """이 uju 로 만든 빌드 폴더와 계약 파일을 만듭니다."""
    (tmp_path / "policies").mkdir()
    pd.DataFrame({"PLAN_CODE": ["A", "B", "C"]}).to_parquet(tmp_path / "policies" / "P.parquet")
    folder = tmp_path / "build"
    folder.mkdir()
    (folder / "main.py").write_text(f"BUILD_INFO = {BUILD_INFO!r}\n", encoding="utf-8")
    buildmarker.write(folder, {})
    return folder


@pytest.fixture()
def launched(monkeypatch) -> list[dict]:
    """`main.py` 를 실행하지 않고, 넘기려던 실행 입력만 적습니다."""
    jobs: list[dict] = []
    monkeypatch.setattr(run_cmd, "launch_runner", lambda script, job: jobs.append(job) or 0)
    monkeypatch.setattr(run_cmd, "_report_outputs", lambda out_dir, table_dirs, started: None)
    return jobs


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    uju_config.reload()


def _run(build_dir: Path, **overrides: object) -> int:
    return run_cmd.run_build(build_dir, overrides={"vars": [("out", 0)], **overrides})


# =============================================================================
# `[run]` 의 값
# =============================================================================
def test_root_run_section_supplies_defaults(config_path, tmp_path) -> None:
    _write(
        config_path,
        '[run]\nvaluation_year = 2026\nprojection_months = 1200\ntable_dirs = ["data/tables", "data/scenarios"]\n'
        'run_ids = [7]\ngroup_by = ["PLAN_CODE", "REGION"]\n',
    )

    job = root_job()

    assert job == {
        "valuation_year": 2026,
        "projection_months": 1200,
        # 상대 경로는 작업 폴더를 기준으로 합니다.
        "table_dirs": [str(tmp_path / "data" / "tables"), str(tmp_path / "data" / "scenarios")],
        "run_ids": [7],
        "group_by": ["PLAN_CODE", "REGION"],
    }


def test_job_keys_come_from_the_scalar_option_table() -> None:
    assert tuple(f"run.{key}" for key in JOB_KEYS) == tuple(
        path for path in uju_config.OPTIONS if path.startswith("run.")
    )


# =============================================================================
# 기본값을 채운 실행 입력
# =============================================================================
def test_defaults_fill_the_run_input(config_path, build_dir, tmp_path) -> None:
    _write(config_path, RUN)

    job = assemble_job(build_dir)

    assert (job["policies"], job["scenarios"]) == ((0, 3), (0, 2))
    assert job["run_ids"] == [1]
    assert job["out_dir"] == str(build_dir)
    assert job["table_dirs"] == []
    (tmp_path / "tables").mkdir()
    assert assemble_job(build_dir)["table_dirs"] == [str(tmp_path / "tables")], "작업 폴더의 tables 를 읽습니다"


def test_out_dir_defaults_to_a_build_folder_but_never_to_a_cache_entry(config_path, build_dir, tmp_path) -> None:
    """캐시 항목은 `uju cache prune` 이 통째로 지우므로 산출물을 쓰지 않습니다."""
    _write(config_path, RUN)
    (build_dir / buildcache.ENTRY_MARKER).write_text("{}", encoding="utf-8")

    with pytest.raises(ValueError) as caught:
        assemble_job(build_dir)
    message = str(caught.value)
    assert "[run] out_dir is not set" in message and "build cache entry" in message and str(build_dir) in message
    assert "--out OUT_DIR" in message and "prune" in message

    given = assemble_job(build_dir, slice_overrides(None, None, str(tmp_path / "out")))
    assert given["out_dir"] == str(tmp_path / "out")


def test_assemble_job_attaches_the_table_digest(config_path, build_dir, tmp_path) -> None:
    """표의 지문은 한 번만 셉니다. 워커는 실행 입력에서 읽습니다."""
    folder = tmp_path / "tables"
    folder.mkdir()
    pd.DataFrame({"K": [1], "V": [1.0]}).set_index("K").to_parquet(folder / "T.parquet")
    _write(config_path, RUN)

    assert assemble_job(build_dir)["table_digest"] == table_files_digest([str(folder)])


def test_missing_inputs_are_named(config_path, build_dir) -> None:
    _write(config_path, "[run]\nvaluation_year = 2026\n")

    with pytest.raises(ValueError, match="Run inputs are missing: valuation_month, projection_months"):
        assemble_job(build_dir)


def test_a_missing_config_file_is_not_an_empty_config(config_path, build_dir) -> None:
    with pytest.raises(SystemExit) as caught:
        assemble_job(build_dir)

    message = str(caught.value)
    assert str(config_path) in message and "-C" in message
    assert "Run inputs are missing" not in message


# =============================================================================
# 명령 인자
# =============================================================================
def test_an_output_folder_that_is_a_file_stops_before_the_runner(
    config_path, build_dir, launched, tmp_path, capsys
) -> None:
    """출력 폴더의 자리나 그 위에 파일이 있으면 실행기를 시작하지 않습니다. 실행기는 로그를 열다 traceback 으로 끝납니다."""
    _write(config_path, RUN)
    taken = tmp_path / "taken"
    taken.write_text("", encoding="utf-8")

    for out in (taken, taken / "sub"):
        with pytest.raises(SystemExit):
            _run(build_dir, **slice_overrides(None, None, str(out)))

    assert launched == []
    assert f"The output folder cannot be created because this path is a file: {taken};" in capsys.readouterr().err


def test_the_output_folder_is_made_before_the_runner_starts(config_path, build_dir, launched, tmp_path) -> None:
    """만들 수 없는 자리면 `OSError` 가 명령에서 나서 `[failed]` 한 줄이 됩니다."""
    _write(config_path, RUN)
    out = tmp_path / "new" / "out"

    assert _run(build_dir, **slice_overrides(None, None, str(out))) == 0
    assert out.is_dir()


def test_arguments_override_the_config_values(config_path, build_dir, launched, tmp_path) -> None:
    _write(config_path, RUN + "out_dir = 'elsewhere'\n")

    assert _run(build_dir, **slice_overrides("0:10000", "1:100", str(tmp_path / "out" / "a"))) == 0

    [job] = launched
    assert (job["policies"], job["scenarios"]) == ((0, 3), (1, 2)), "끝이 전체를 넘으면 자릅니다"
    assert job["out_dir"] == str(tmp_path / "out" / "a")


def test_a_malformed_slice_stops_before_anything_runs() -> None:
    with pytest.raises(ValueError, match="--policies"):
        slice_overrides("nonsense", None, None)


def test_no_slice_arguments_leave_the_run_input_untouched() -> None:
    assert slice_overrides(None, None, None) == {}


@pytest.mark.parametrize(
    ("policies", "scenarios", "message"),
    [
        ("5:", None, "policies starts outside the total size: 5:3 (total 3)"),
        (None, "4:", "scenarios starts outside the total size: 4:2 (total 2)"),
    ],
)
def test_a_slice_starting_past_the_end_stops_before_the_runner_starts(
    config_path, build_dir, launched, tmp_path, policies, scenarios, message
) -> None:
    _write(config_path, RUN)

    with pytest.raises(ValueError) as caught:
        _run(build_dir, **slice_overrides(policies, scenarios, str(tmp_path / "out")))

    assert str(caught.value) == message
    assert launched == []
    assert not (tmp_path / "out").exists()


# =============================================================================
# `main.py` 에 넘기기
# =============================================================================
def test_uju_run_writes_nothing_into_the_build_folder(config_path, build_dir, launched) -> None:
    """실행 입력을 파일로 남기면 이번에만 준 값이 다음 실행의 기본값이 됩니다."""
    _write(config_path, RUN)
    before = sorted(build_dir.iterdir())

    assert _run(build_dir, num_scenarios=100) == 0

    assert sorted(build_dir.iterdir()) == before
    [job] = launched
    assert (job["valuation_year"], job["num_scenarios"]) == (2026, 100)


def test_the_job_reaches_the_runner_through_stdin(config_path, tmp_path) -> None:
    _write(config_path, "")
    script = tmp_path / "main.py"
    script.write_text(
        "import json, sys\nfrom pathlib import Path\n"
        "Path('seen.json').write_text(json.dumps([sys.argv[1:], json.loads(sys.stdin.buffer.read())]))\nsys.exit(3)\n",
        encoding="utf-8",
    )

    assert run_script(script, {"out_dir": "산출물", "policies": (0, 3)}) == 3

    seen = json.loads((tmp_path / "seen.json").read_text(encoding="utf-8"))
    assert seen == [[], {"out_dir": "산출물", "policies": [0, 3]}], "작업 폴더에서 실행하고 인자는 주지 않습니다"


# =============================================================================
# 이 uju 로 실행할 수 없는 빌드 폴더
# =============================================================================
@pytest.mark.parametrize(
    ("source", "mentions"),
    [
        ("x = 1\n", ()),
        ("BUILD_INFO = {'uju_version': '0.0.1'}\n", ("0.0.1", UJU_VERSION)),
        (
            f"BUILD_INFO = {BUILD_INFO | {'uju_source': 'deadbeefdeadbeef'}!r}\n",
            ("deadbeefdeadbeef", BUILD_INFO["uju_source"]),
        ),
    ],
    ids=["no build info", "another version", "another source"],
)
def test_a_build_this_uju_did_not_make_is_refused(build_dir, source, mentions) -> None:
    (build_dir / "main.py").write_text(source, encoding="utf-8")

    with pytest.raises(SystemExit) as caught:
        run_cmd.runner_script(build_dir)

    message = str(caught.value)
    assert all(text in message for text in mentions)
    assert buildmarker.build_command(build_dir) in message


def test_a_build_from_this_uju_passes(build_dir) -> None:
    assert run_cmd.runner_script(build_dir) == build_dir / "main.py"


def test_uju_run_reports_a_missing_build(config_path, tmp_path) -> None:
    _write(config_path, "")

    with pytest.raises(SystemExit) as caught:
        run_cmd.run_build(tmp_path / "build")
    assert buildmarker.build_command(tmp_path / "build") in str(caught.value)
