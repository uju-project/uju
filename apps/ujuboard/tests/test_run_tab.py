"""실행 탭에서 고친 값을 모델 폴더와 작업 폴더마다 이 PC 에 기억합니다."""

from __future__ import annotations

import json

import pytest
from boards import PACKAGE, WorkFolder

from ujuboard import settings as board_settings
from ujuboard.runtime import recent


@pytest.fixture
def work(work: WorkFolder) -> WorkFolder:
    work.write_config('[run]\nvaluation_year = 2025\nprojection_months = 2\ntable_dirs = ["tables"]\n')
    return work


def _remembered(work: WorkFolder) -> dict:
    return recent.read(work.memory, PACKAGE)


def test_changed_values_come_back(work) -> None:
    """고친 값으로 시작하지만 계산하지는 않습니다. `uju.toml` 은 바뀌지 않습니다."""
    config = (work.root / "uju.toml").read_bytes()
    work.open().compute(valuation_year=2030, scenario_id=1)

    model = work.open().model()

    assert (model["inputs"]["valuation_year"], model["inputs"]["scenario_id"]) == (2030, 1)
    assert model["defaults"]["valuation_year"] == 2025 and model["defaults_from"] == "uju.toml"
    assert model["computed"] is None
    assert model["status"]["title"] == "Loaded the Run tab values from last time."
    assert "Fields remembered on this PC: valuation_year, scenario_id." in model["status"]["detail"]
    assert (work.root / "uju.toml").read_bytes() == config


def test_values_that_were_not_changed_follow_uju_toml(work) -> None:
    """화면은 실행 탭의 값을 모두 보내지만, 처음 값과 다른 값만 기억합니다."""
    board = work.open()
    board.compute(**board.model()["inputs"])
    assert _remembered(work) == {}

    board.compute(**{**board.model()["inputs"], "scenario_id": 1})
    assert _remembered(work) == {"scenario_id": 1}

    work.write_config("[run]\nvaluation_year = 2026\n")
    inputs = work.open().model()["inputs"]
    assert (inputs["valuation_year"], inputs["scenario_id"]) == (2026, 1)


def test_values_are_remembered_without_computing(work) -> None:
    work.open().post("/api/inputs", json={"valuation_year": 2031})
    assert _remembered(work) == {"valuation_year": 2031}


def test_a_field_that_is_not_sent_keeps_its_value(work) -> None:
    """보내지 않은 필드는 지금 값이고, `null` 을 보낸 필드는 비운 값입니다."""
    board = work.open()
    board.post("/api/inputs", json={"valuation_year": 2031, "run_id": 3})
    board.post("/api/inputs", json={"run_id": None})
    inputs = board.model()["inputs"]
    assert (inputs["valuation_year"], inputs["run_id"]) == (2031, None)


def test_texts_and_lists_are_trimmed(work) -> None:
    board = work.open()
    board.post("/api/inputs", json={"policy_dir": "  ", "compute_vars": [" b ", "", "b", "a"]})
    inputs = board.model()["inputs"]
    assert inputs["policy_dir"] is None and inputs["compute_vars"] == ["b", "a"]


def test_reset_goes_back_and_forgets(work) -> None:
    """`uju.toml` 에 있는 값은 그 값으로, 없는 값은 모델의 기본값으로 되돌립니다."""
    board = work.open()
    board.compute(valuation_year=2030, scenario_id=1, global_table_name="other")

    model = work.open().post("/api/inputs/reset").json()

    assert model["inputs"] == model["defaults"]
    assert (model["inputs"]["valuation_year"], model["inputs"]["scenario_id"]) == (2025, 0)
    assert model["status"] is None and not work.memory.exists()


def test_another_work_folder_has_its_own_memory(work) -> None:
    """한 모델을 상품마다 다른 작업 폴더에서 열 때, 다른 작업 폴더에서 고른 값으로 시작하지 않습니다."""
    work.open().compute(valuation_year=2030)
    other = work.root / "other"
    other.mkdir()
    (other / "uju.toml").write_text("[run]\nvaluation_year = 2024\n", encoding="utf-8")
    board_settings.set_app_dir(other)

    model = work.open().model()

    assert model["inputs"]["valuation_year"] == 2024 and model["status"] is None
    assert recent.path_for(work.model_dir, other) != work.memory


@pytest.mark.parametrize(
    "text",
    [
        "not json",
        "[]",
        json.dumps({"format": 0, "package": PACKAGE, "changed": {"valuation_year": 2030}}),
        json.dumps({"format": recent.FORMAT, "package": "other", "changed": {"valuation_year": 2030}}),
    ],
)
def test_a_memory_file_that_does_not_fit_is_ignored(work, text) -> None:
    work.memory.parent.mkdir(parents=True)
    work.memory.write_text(text, encoding="utf-8")
    assert work.open().model()["inputs"]["valuation_year"] == 2025


def test_values_of_a_view_file_are_not_remembered(work) -> None:
    """받은 파일의 값을 기억하면 다음에 연 보드가 `uju.toml` 대신 그 값으로 계산합니다. 앞서 기억한 값은 남습니다."""
    work.open().compute(scenario_id=1)
    view = work.view(inputs={"valuation_year": 2031, "projection_months": 2, "table_dirs": [str(work.tables)]})

    work.open(view=view).compute(run_id=4)
    dropped = work.open()
    dropped.post("/api/view-file", json={"content": work.write_view(inputs=view.inputs).read_text(encoding="utf-8")})
    dropped.compute(run_id=5)

    assert dropped.model()["inputs"]["valuation_year"] == 2031
    assert _remembered(work) == {"scenario_id": 1}
