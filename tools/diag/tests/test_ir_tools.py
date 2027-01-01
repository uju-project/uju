"""진단 도구를 정기보험 모델(`apps/uju/tests/termmodel.py`)의 작업 폴더에서 끝까지 실행합니다."""

from __future__ import annotations

from pathlib import Path

import compiler_fills
import compiler_profile
import ir_census
import ir_values
import pytest
from termmodel import term_folder

from uju import config
from uju.lanes import reset_lane_axis


@pytest.fixture()
def base_app(tmp_path: Path, monkeypatch):
    """모델 패키지, `uju.toml`, 계약과 표가 있는 작업 폴더입니다.

    `compiler_profile` 은 모델을 불러오기 전에 레인의 수를 정합니다. 앞의 테스트가 정한 수와 다르면 실패하므로 앞뒤로
    지웁니다.
    """
    root = term_folder(tmp_path / "term", num_scenarios=3).root
    monkeypatch.setenv("UJU_CACHE_DIR", str(tmp_path / "cache"))
    reset_lane_axis()
    yield root
    reset_lane_axis()
    config.set_app_root(None)


def test_census_counts_forms_and_finds_no_rejection(base_app: Path, capsys) -> None:
    assert ir_census.main(["-C", str(base_app), "--list"]) == 0
    out = capsys.readouterr().out
    assert "거절 (0개, 0종)" in out
    assert "policy_field" in out
    assert "모름 0개" in out


def test_values_match_on_every_chosen_policy_and_scenario(base_app: Path, capsys) -> None:
    assert ir_values.main(["-C", str(base_app), "--target", "reserve", "--scenarios", "1,2"]) == 0
    out = capsys.readouterr().out
    assert out.count("모두 같음") == 4
    assert "[완료]" in out


def test_values_match_with_the_prep_program(base_app: Path, capsys) -> None:
    assert ir_values.main(["-C", str(base_app), "--target", "reserve", "--scenarios", "1", "--prepared"]) == 0
    out = capsys.readouterr().out
    assert out.count("모두 같음") == 2
    assert "준비 프로그램(상품" in out


def test_values_report_an_unknown_target(base_app: Path) -> None:
    with pytest.raises(SystemExit, match="NOPE"):
        ir_values.main(["-C", str(base_app), "--target", "NOPE"])


def test_values_take_a_policy_folder_beside_the_run_input(base_app: Path, tmp_path: Path, capsys) -> None:
    other = tmp_path / "other-policies"
    other.mkdir()
    for path in (base_app / "policies").glob("*.parquet"):
        (other / f"Q{path.name}").write_bytes(path.read_bytes())
    argv = ["-C", str(base_app), "--policy-dir", str(other), "--target", "reserve", "--policies", "0"]
    assert ir_values.main(argv) == 0
    assert "(QP 행 0)" in capsys.readouterr().out


def test_fills_count_every_array(base_app: Path, capsys) -> None:
    assert compiler_fills.main(["-C", str(base_app), "--target", "reserve", "--list"]) == 0
    assert "시간 메서드가 부를 때마다 채우는 워드" in capsys.readouterr().out


def test_profile_times_the_chosen_definitions_per_lane_width(base_app: Path, capsys) -> None:
    argv = ["-C", str(base_app), "--scenarios", "4", "--lanes", "1,4", "--repeat", "1"]
    assert compiler_profile.main([*argv, "--defs", "mortality,in_force", "--lines", "in_force"]) == 0
    rows = [line.split()[0] for line in capsys.readouterr().out.splitlines() if line.startswith("  ")]
    assert rows[:3] == ["W=1", "kernel", "kernel"]
    assert rows[3:5] == ["mortality", "in_force"]
    assert rows[5:] and all(row.startswith("in_force:") for row in rows[5:])


def test_profile_refuses_a_name_outside_the_kernel(base_app: Path) -> None:
    with pytest.raises(SystemExit, match="NOPE"):
        compiler_profile.main(["-C", str(base_app), "--scenarios", "4", "--defs", "NOPE"])


def test_profile_breaks_down_the_host(base_app: Path, capsys) -> None:
    assert compiler_profile.main(["-C", str(base_app), "--host", "--scenarios", "4", "--repeat", "1"]) == 0
    out = capsys.readouterr().out
    assert "준비 프로그램이 계산하는 정의 8개, 해석기가 계산하는 정의 0개" in out
    assert "값마다 (초)" in out
    assert "function calls" in out
