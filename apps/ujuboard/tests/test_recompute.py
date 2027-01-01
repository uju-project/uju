"""「계산」은 바뀐 모델 코드와 표를 다시 읽고, 실패하면 「문제」로 틀린 곳을 알립니다."""

from __future__ import annotations

import gc
import sys
import weakref

import pytest
from boards import MODEL, PACKAGE, Board, WorkFolder

from ujuboard import settings as board_settings


def _problem(board: Board, **inputs) -> dict:
    response = board.post("/api/model/compute", json=inputs)
    assert response.status_code == 500, response.json()
    return response.json()["detail"]["problem"]


# =============================================================================
# 바뀐 코드와 표
# =============================================================================
def test_edited_code_is_read_again(work: WorkFolder, board: Board) -> None:
    """소스가 같은 정의는 줄이 밀려도 다시 분석하지 않습니다."""
    board.compute()
    seen = board.model()["digest"]

    work.write_model(f"# 위에 줄을 더합니다.\n{MODEL}", a="2.0")
    again = board.compute()

    assert again["status"]["detail"] == "The model code changed and was read again. Analyzed 1 definition again."
    assert again["digest"] != seen
    assert board.value("b")["series"][0]["values"] == [4.0, 4.0]


def test_unchanged_code_is_not_read_again(board: Board) -> None:
    first, again = board.compute(), board.compute()
    assert again["status"]["detail"] == "" and again["digest"] == first["digest"]


def test_a_new_variable_joins_the_graph(work: WorkFolder, board: Board) -> None:
    source = MODEL.replace("self.a(t) * self.rate", "self.a(t) * self.rate + self.c(t)")
    work.write_model(f"{source}\n    def c(self, t: int) -> float:\n        return 5.0\n")

    board.compute()

    assert "c" in {node["id"] for node in board.get("/api/graph").json()["nodes"]}
    assert board.get("/api/variables/b/dependencies").json()["uses"]["strong"] == ["a", "c", "rate"]
    assert board.value("b")["series"][0]["values"] == [7.0, 7.0]


def test_going_back_to_earlier_code_uses_the_earlier_copy(work: WorkFolder, board: Board) -> None:
    for a, expected in (("2.0", 4.0), ("1.0", 2.0), ("2.0", 4.0)):
        work.write_model(a=a)
        board.compute()
        assert board.value("b")["series"][0]["values"][0] == expected


def test_earlier_models_are_released(work: WorkFolder) -> None:
    """코드를 고쳤다 되돌리기를 거듭해도 앞의 모델 클래스가 메모리에 쌓이지 않습니다."""
    board = work.runtime()
    seen = []
    for a in ("2.0", "1.0") * 3:
        work.write_model(a=a)
        board.compute()
        seen.append(weakref.ref(board.live.model_cls))
    gc.collect()
    assert sum(model() is not None for model in seen) <= 2


def test_an_unreachable_model_folder_keeps_the_model(work: WorkFolder, board: Board) -> None:
    """네트워크 폴더에 접속할 수 없어도 읽어 둔 코드로 계산합니다."""
    work.model_dir.rename(work.root / "moved")
    assert "The model folder is unreachable" in board.compute()["status"]["detail"]


def test_an_edited_table_is_read_again(work: WorkFolder, board: Board) -> None:
    board.compute()
    work.write_table(1.0, 70.0, 3.0)
    assert board.compute()["status"]["detail"] == "A table file or policy file changed and was read again."
    assert board.value("rate")["value"] == 70.0


def test_another_table_folder_is_not_reported_as_an_edited_table(work: WorkFolder, board: Board) -> None:
    board.compute()
    other = work.write_table(1.0, 5.0, 3.0, folder=work.root / "other")
    assert board.compute(table_dirs=[str(other.parent)])["status"]["detail"] == ""
    assert board.value("rate")["value"] == 5.0


def test_the_model_checks_are_skipped(work: WorkFolder) -> None:
    """보드는 파이썬으로 계산하므로 C 로 옮길 수 있는지 검사하지 않습니다. 큰 모델에서는 검사에 수십 초가 걸립니다."""
    board = work.runtime()
    for a in ("1.0", "2.0"):
        work.write_model(a=a)
        board.compute()
        assert board.live.analyzers and not any(analyzer.gates for analyzer in board.live.analyzers)


# =============================================================================
# 문제
# =============================================================================
def test_a_syntax_error_points_at_the_model_file(work: WorkFolder, board: Board) -> None:
    """위치는 캐시의 사본이 아니라 사용자가 고칠 모델 폴더의 파일입니다."""
    board.compute()
    work.write_model(a="1.0 +")

    problem = _problem(board)

    assert (problem["stage"], problem["kind"]) == ("Read code", "SyntaxError")
    location = problem["locations"][-1]
    assert location["file"] == f"{PACKAGE}/__init__.py" and location["path"] == str(work.model_file)
    assert work.model_file.read_text(encoding="utf-8").splitlines()[location["line"] - 1].strip() == "return 1.0 +"
    assert board.model()["problem"] == problem
    refused = board.get("/api/variables/b/value")
    assert refused.status_code == 409 and refused.json()["detail"]["title"] == "The last compute failed."

    work.write_model(a="4.0")
    assert board.compute()["problem"] is None
    assert board.value("b")["series"][0]["values"] == [8.0, 8.0]


def test_a_failed_reload_keeps_the_last_graph(work: WorkFolder, board: Board) -> None:
    before = board.get("/api/graph").json()
    work.write_model(a="1.0 +")
    _problem(board)
    assert board.get("/api/graph").json() == before
    assert sys.modules[PACKAGE].Model is not None


def test_a_compute_error_names_the_variable(work: WorkFolder, board: Board) -> None:
    work.write_model(a="1.0 / 0.0")

    problem = _problem(board)

    assert (problem["stage"], problem["kind"]) == ("Compute", "ZeroDivisionError")
    assert "While computing: a(t=" in problem["message"]
    location = problem["locations"][-1]
    assert (location["variable"], location["function"], location["code"]) == ("a", "a", "return 1.0 / 0.0")
    assert str(work.model_file) in problem["traceback"]


@pytest.mark.parametrize(("body", "named"), [("self.RATEX", "self.RATEX"), ("undefined_name", "undefined_name")])
def test_a_mistyped_name_points_at_the_model_file(work: WorkFolder, board: Board, body, named) -> None:
    """uju 가 찾은 오류는 트레이스백에 모델의 줄이 없고 메시지에 위치가 있습니다."""
    work.write_model(a=body)

    problem = _problem(board)

    location = problem["locations"][-1]
    assert (location["path"], location["variable"]) == (str(work.model_file), "a")
    assert location["code"] == f"return {body}"
    assert named in problem["message"] and f"{work.model_file}:{location['line']} a" in problem["message"]
    copies = str(board_settings.cache_root())
    assert copies not in problem["message"] and copies not in problem["traceback"]


def test_a_key_error_in_the_model_is_a_problem(work: WorkFolder, board: Board) -> None:
    """모델 코드의 `KeyError` 는 없는 변수(404)가 아닙니다."""
    work.write_model(a='self.table_lookup("tbl", 2, "GONE")')
    assert _problem(board)["kind"] == "KeyError"
    assert board.get("/api/variables/b/value").status_code == 409


def test_a_wrong_input_replaces_the_problem(work: WorkFolder, board: Board) -> None:
    """앞선 「계산」의 문제를 이번 실패의 이유로 보이지 않습니다."""
    (work.root / "empty").mkdir()
    _problem(board, table_dirs=[str(work.root / "empty")])

    rejected = board.post("/api/model/compute", json={"projection_months": 0})

    assert rejected.status_code == 400 and "problem" not in rejected.json()["detail"]
    assert board.model()["problem"] is None


def test_a_recursive_call_is_listed_once(work: WorkFolder, board: Board) -> None:
    source = MODEL.replace("return {a}", "return 1 / 0 if t == 0 else self.a(t - 1)")
    work.write_model(source)
    lines = [(location["path"], location["line"]) for location in _problem(board)["locations"]]
    assert len(lines) == len(set(lines))
