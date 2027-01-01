"""실행 전 점검: 표에 있는 시나리오의 수와 기록 변수의 저장 시점.

시나리오 표인지는 표가 아니라 읽는 호출의 키 수가 정합니다. 첫 키 레벨을 시나리오 번호로 읽는 호출이 있는 표만 시나리오
수를 `[run] num_scenarios` 와 비교하고, 모자라면 `[warning]` 로 알립니다. 그 표를 읽는 계약만 실패합니다. 모델을 import
하지 않고 parquet 메타데이터와 컬럼 하나만 읽습니다.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
from modelfolder import write_package

from uju import modelload
from uju.analysis.info import TableReads, TableReadSite
from uju.build.layout import BuildFacts
from uju.cli import gate
from uju.run import preflight
from uju.tables.files import first_level_count


def _scenario_table(folder, name: str, sims: int, first: str = "SCENARIO") -> None:
    """첫 키가 정수인 월 격자 표입니다. 시나리오마다 자산이 둘입니다. 첫 레벨의 이름은 판정에 쓰지 않습니다."""
    rows = [(sim, asset) for sim in range(1, sims + 1) for asset in ("A", "B")]
    frame = pd.DataFrame(
        {
            first: [sim for sim, _ in rows],
            "ASSET": [asset for _, asset in rows],
            "202601": [1.0] * len(rows),
            "202602": [2.0] * len(rows),
        }
    )
    frame.set_index([first, "ASSET"]).to_parquet(folder / f"{name}.parquet")


def _plain_table(folder, name: str) -> None:
    pd.DataFrame({"PROD": ["A", "B"], "RATE": [0.1, 0.2]}).set_index("PROD").to_parquet(folder / f"{name}.parquet")


def _tables(root, **sims: int):
    folder = root / "tables"
    folder.mkdir()
    for name, count in sims.items():
        _scenario_table(folder, name, count)
    _plain_table(folder, "Base")
    return folder


def _check(
    folder: Path, name: str, num_scenarios: int | None, *, method: str = "scenario_column", keys: int = 1
) -> preflight.TableCheck:
    """시나리오 읽기 하나와 비교합니다. 키를 하나(자산)만 주면 첫 레벨이 시나리오 축입니다."""
    return preflight.check_table([folder], name, [TableReadSite("RATE", method, keys)], num_scenarios)


# =============================================================================
# 첫 레벨에 있는 값의 수
# =============================================================================
def test_first_level_count_counts_an_integer_first_level(tmp_path) -> None:
    folder = _tables(tmp_path, Paths=2)

    assert first_level_count(folder / "Paths.parquet") == 2
    assert first_level_count(folder / "Base.parquet") is None  # 첫 레벨이 문자
    assert first_level_count(tmp_path / "nowhere.parquet") is None


def test_first_level_count_reads_a_range_index_description(tmp_path) -> None:
    """pandas 는 등차인 정수 키를 `RangeIndex` 의 메타데이터로 저장하고 컬럼을 쓰지 않습니다.

    이때는 메타데이터에서 셉니다.
    """
    pd.DataFrame({"202601": [1.0, 2.0, 3.0]}, index=pd.RangeIndex(1, 4, name="SCENARIO")).to_parquet(
        tmp_path / "Ranged.parquet"
    )

    assert first_level_count(tmp_path / "Ranged.parquet") == 3


# =============================================================================
# 시나리오 수의 점검
# =============================================================================
#: 시나리오 축으로 읽는 표는 첫 레벨에 있는 값의 수가 `num_scenarios` 이상이거나 1 이어야 합니다.
def test_a_wide_enough_or_single_row_table_passes(tmp_path) -> None:
    folder = _tables(tmp_path, Paths=1000, Flat=1)

    for name in ("Paths", "Flat"):
        check = _check(folder, name, 100)
        assert not check.problems and not check.warnings


def test_a_table_narrower_than_the_run_is_a_warning(tmp_path) -> None:
    """시나리오가 2개인 표로 num_scenarios 1000 을 실행하면 `[warning]` 입니다. 실행을 막지는 않습니다."""
    folder = _tables(tmp_path, Paths=2)

    check = _check(folder, "Paths", 1000)

    assert not check.problems
    [message] = check.warnings
    assert "has 2 values" in message and "num_scenarios = 1000" in message and "RATE" in message
    assert "A policy that reads that table is left as failed" in message


def test_the_first_level_name_does_not_matter(tmp_path) -> None:
    """첫 레벨의 이름이 `SCENARIO` 가 아니어도 시나리오 읽기의 키 수가 축을 정합니다."""
    folder = tmp_path / "tables"
    folder.mkdir()
    _scenario_table(folder, "Curves", 2, first="TRIAL")

    [message] = _check(folder, "Curves", 1000).warnings

    assert "scenario axis (TRIAL)" in message


def test_a_read_with_every_key_has_no_scenario_axis(tmp_path) -> None:
    """키를 레벨 수만큼 주면 시나리오 축으로 읽지 않으므로 값의 수를 점검하지 않습니다."""
    folder = _tables(tmp_path, Paths=2)

    check = _check(folder, "Paths", 1000, keys=2)

    assert not check.problems and not check.warnings


def test_a_scenario_read_with_a_wrong_key_count_is_a_warning(tmp_path) -> None:
    """키의 수가 레벨 수나 레벨 수 - 1 이 아니면 `[warning]` 입니다. 그 표를 읽는 계약만 실패합니다."""
    folder = _tables(tmp_path, Paths=2)

    check = _check(folder, "Paths", 1000, method="grid_ref", keys=0)

    assert not check.problems
    [warning] = check.warnings
    assert "the 0 keys given by the grid_ref call" in warning and "one fewer" in warning
    assert "A policy that takes that read is left as failed" in warning


def test_without_num_scenarios_there_is_nothing_to_compare(tmp_path) -> None:
    folder = _tables(tmp_path, Paths=2)

    assert not _check(folder, "Paths", None).warnings


def test_the_report_warns_and_passes(tmp_path, capsys) -> None:
    """시나리오가 모자란 표는 `[warning]` 으로 알리고 실행합니다. 그 표를 읽는 계약만 실패로 기록합니다."""
    folder = _tables(tmp_path, Paths=2)

    reads = TableReads.from_literal({"Paths": [("RATE", "scenario_column", 1, None, False)]})
    assert gate.report_table_reads([folder], reads, 1000)

    captured = capsys.readouterr()
    assert (
        "[warning] The scenario axis (SCENARIO) of table 'Paths' has 2 values, fewer than [run] num_scenarios = 1000"
        in captured.err
    )
    assert "[error]" not in captured.err and "[failed]" not in captured.err


# =============================================================================
# 저장 시점은 투영 지평선 안이어야 합니다
# =============================================================================
def test_output_times_inside_the_horizon_pass() -> None:
    assert preflight.output_time_problem([("LIABILITY", 0), ("LIABILITY", 11)], 12, None) is None


def test_an_output_time_beyond_the_horizon_is_a_problem() -> None:
    """지평선 뒤의 시점은 계산하지 않으므로 0 이 저장됩니다. 실행하기 전에 중단합니다."""
    problem = preflight.output_time_problem([("LIABILITY", 0), ("LIABILITY", 12), ("VALUE", 24)], 12, None)

    assert "LIABILITY, VALUE (up to time = 24)" in problem
    assert "projection_months = 12" in problem
    assert "Raise projection_months to 25 or more" in problem


def test_the_gate_stops_a_run_with_an_output_time_beyond_the_horizon(tmp_path, run_job, capsys) -> None:
    facts = BuildFacts(tmp_path / "main.py", {})
    job = run_job(num_scenarios=1000, table_dirs=[str(_tables(tmp_path, Paths=1000))], vars=[("LIABILITY", 12)])

    with pytest.raises(SystemExit):
        gate.gate(job, facts)
    assert "time = 12" in capsys.readouterr().err

    gate.gate({**job, "projection_months": 13}, facts)
    assert "[ok] horizon 13" in capsys.readouterr().out


# =============================================================================
# `uju check`
# =============================================================================
def test_check_command_finds_the_model_like_run(tmp_path, check_inputs, monkeypatch) -> None:
    """작업 폴더에 모델 패키지가 없으면 `[model] path` 아래에서 찾습니다. `uju run` 과 순서가 같습니다.

    클러스터의 작업 폴더에는 설정과 산출물만 있습니다.
    """
    models = tmp_path / "models"
    models.mkdir()
    write_package(models, "mymodel", "class Model: ...\n")
    work = tmp_path / "work"
    (work / "tables").mkdir(parents=True)
    (work / "policies").mkdir()
    (work / "policies" / "a.parquet").write_bytes(b"")
    (work / "uju.toml").write_text(
        f"[model]\npath = '{models.as_posix()}'\n\n"
        "[run]\nvaluation_year = 2026\nvaluation_month = 1\nprojection_months = 12\n"
        "table_dirs = ['tables']\npolicy_dir = 'policies'\n\n"
        '[[run.vars]]\nname = "OUT"\ntime = 0\n',
        encoding="utf-8",
    )
    loaded: list[tuple[str, object]] = []
    monkeypatch.setattr(modelload, "load_model", lambda name, root=None: loaded.append((name, root)) or (None, None))

    assert check_inputs(work) == 0
    assert loaded == [("mymodel", models)]
