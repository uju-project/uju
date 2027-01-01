"""「계산」은 「계산할 변수」와 그것이 의존하는 변수를 계산하고, 모든 탭이 그 결과 하나를 함께 봅니다."""

from __future__ import annotations

import pytest
from boards import PACKAGE, Board, WorkFolder

from ujuboard.runtime import snapshot
from ujuboard.runtime.board import BoardRuntime
from ujuboard.server.app import create_app

#: `broken` 은 계산할 수 없는 변수입니다. 모든 변수를 계산하면 실패합니다.
BROKEN_MODEL = """\
from uju import Uju


class Model(Uju):
    def a(self, t: int) -> float:
        return 1.0

    def b(self, t: int) -> float:
        return self.a(t) + 1.0

    def broken(self, t: int) -> float:
        raise NotImplementedError("일부러 비워 둔 정의입니다")
"""

POLICY_MODEL = """\
from uju import Uju


class Model(Uju):
    @property
    def age(self) -> float:
        return float(self.policy_field("AGE"))
"""


@pytest.fixture
def broken(work: WorkFolder) -> Board:
    """계산할 수 없는 변수가 있는 모델과, 기록 변수가 `b` 인 `uju.toml` 로 연 보드입니다."""
    work.write_model(BROKEN_MODEL)
    work.write_config('[run]\nprojection_months = 2\n\n[[run.vars]]\nname = "b"\ntime = 0\n')
    return work.open()


# =============================================================================
# 계산할 변수
# =============================================================================
def test_nothing_is_computed_until_compute_is_pressed(board: Board) -> None:
    before = board.get("/api/variables/b/value")
    assert before.status_code == 409 and "press Compute" in before.json()["detail"]["detail"]
    assert board.get("/api/variables/b/fields").status_code == 409

    computed = board.compute()

    assert computed["status"] == {"level": "success", "title": "Computed.", "detail": ""}
    assert computed["computed"] == computed["inputs"]
    assert board.value("b")["series"][0]["values"] == [2.0, 2.0]


def test_the_record_variables_are_computed_at_first(broken) -> None:
    """다른 변수를 계산하지 않으므로, 계산할 수 없는 변수가 있는 모델도 계산합니다."""
    assert broken.model()["inputs"]["compute_vars"] == ["b"]
    assert broken.compute()["status"]["level"] == "success"


def test_without_chosen_variables_everything_is_computed(work, broken) -> None:
    work.write_config("[run]\nprojection_months = 2\n")
    response = work.open().post("/api/model/compute", json={})
    assert response.status_code == 500
    assert response.json()["detail"]["problem"]["kind"] == "NotImplementedError"


def test_an_empty_choice_computes_nothing(broken) -> None:
    response = broken.post("/api/model/compute", json={"compute_vars": []})
    assert response.status_code == 400
    assert response.json()["detail"]["title"].startswith("There are no variables to compute.")
    assert broken.model()["computed"] is None


def test_unknown_choices_are_left_out_and_named(broken) -> None:
    """기억해 둔 이름이나 보기 파일의 이름은 지금 모델에 없을 수 있습니다."""
    status = broken.compute(compute_vars=["b", "gone"])["status"]
    assert status["detail"].startswith("Variables not in the model were not computed: gone.")


def test_a_variable_that_was_not_chosen_is_computed_when_opened(broken) -> None:
    broken.compute(compute_vars=["a"])
    assert broken.value("b")["series"][0]["values"] == [2.0, 2.0]

    failed = broken.get("/api/variables/broken/value")
    assert failed.status_code == 500
    assert failed.json()["detail"]["title"] == "Could not compute this variable."
    assert failed.json()["detail"]["problem"]["locations"][-1]["variable"] == "broken"


def test_an_unknown_variable_is_not_found(board: Board) -> None:
    board.compute()
    for path in ("value", "fields", "source", "dependencies", "tables"):
        response = board.get(f"/api/variables/missing/{path}")
        assert (response.status_code, response.json()["detail"]) == (404, "Variable not found: missing")


def test_prewarm_compiles_only_the_chosen_variables(broken, work) -> None:
    assert work.runtime().prewarm() == 2


def test_a_model_that_cannot_be_imported_still_opens(work: WorkFolder) -> None:
    """「계산」을 누르면 그 오류를 보입니다."""
    model = snapshot.prepare(work.model_dir)
    (model.folder / PACKAGE / "__init__.py").write_text("raise RuntimeError('missing data')\n", encoding="utf-8")
    board = Board(create_app(model, prewarm=False))

    assert board.model()["problem"] is None
    problem = board.post("/api/model/compute", json={}).json()["detail"]["problem"]
    assert (problem["stage"], problem["message"]) == ("Read code", "missing data")
    assert BoardRuntime(model).prewarm() == 0


# =============================================================================
# 여러 탭
# =============================================================================
@pytest.fixture
def ages(work: WorkFolder) -> Board:
    """나이가 30, 40, 50 인 계약 셋으로 계산하는 보드입니다."""
    work.write_model(POLICY_MODEL)
    work.write_policies(AGE=[30, 40, 50])
    work.write_config('[run]\nprojection_months = 2\npolicy_dir = "policies"\n')
    return work.open()


def test_a_page_gets_only_the_values_it_knows_about(ages) -> None:
    """화면은 자기가 읽은 계산의 번호를 보냅니다. 다른 탭이 다시 계산했으면 그 계산의 값을 받지 않습니다."""
    first = ages.compute(policy_id=0)["computed_id"]
    assert ages.value("age", computed_id=first)["value"] == 30.0

    second = ages.compute(policy_id=2)["computed_id"]

    refused = ages.get("/api/variables/age/value", params={"computed_id": first})
    assert refused.status_code == 409
    assert refused.json()["detail"]["title"].startswith("Another tab or window computed again")
    model = ages.model()
    assert (model["computed"]["policy_id"], model["computed_id"]) == (2, second)
    assert ages.value("age", computed_id=second)["value"] == 50.0


def test_a_restarted_board_does_not_reuse_compute_numbers(work: WorkFolder, monkeypatch) -> None:
    """열어 둔 화면이 앞 보드에서 받은 값을 새 보드의 값으로 보지 않습니다."""
    monkeypatch.setattr("ujuboard.runtime.board.time.time", lambda: 1000.0)
    before = work.runtime().computed_id
    monkeypatch.setattr("ujuboard.runtime.board.time.time", lambda: 1060.0)
    assert work.runtime().computed_id > before


# =============================================================================
# 틀린 입력
# =============================================================================
@pytest.mark.parametrize(
    ("inputs", "message"),
    [
        ({"policy_id": -1}, "policy_id is out of range: -1."),
        (
            {"policy_id": 3},
            "policy_id is outside the 3 rows of policy file policies.parquet: 3. Choose a policy number",
        ),
        ({"scenario_id": -1}, "scenario_id is out of range: -1."),
        ({"projection_months": 0}, "projection_months must be a positive integer."),
    ],
)
def test_a_wrong_input_is_told_and_clears_the_values(ages, inputs, message) -> None:
    """모델 코드의 실패가 아니므로 「문제」로 보이지 않습니다. 틀린 값은 기억하지 않습니다."""
    seen = ages.compute(policy_id=2)["computed_id"]

    rejected = ages.post("/api/model/compute", json=inputs)

    assert rejected.status_code == 400
    detail = rejected.json()["detail"]
    assert detail["title"] == "Could not apply the Run tab values." and message in detail["detail"]
    model = ages.model()
    assert model["status"]["detail"] == detail["detail"]
    assert model["problem"] is None and model["computed"] is None and model["computed_id"] != seen
    assert model["inputs"]["policy_id"] == 2
    assert ages.get("/api/variables/age/value").status_code == 409


def test_clearing_an_input_goes_back_to_the_model(ages) -> None:
    assert ages.compute(policy_id=1)["inputs"]["policy_id"] == 1
    assert ages.compute(policy_id=None)["inputs"]["policy_id"] is None
    assert ages.value("age")["value"] == 30.0
