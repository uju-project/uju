"""`uju inspect policy` 를 확인합니다. 실패한 계약을 파이썬 경로로 다시 계산해 원인을 찾는 명령입니다.

작은 모델, 표, 계약 파일을 씁니다.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
from modelfolder import json_document, write_work_folder

from uju import cacheroot
from uju.cli.cellvalues import SHOWN_CELLS, display, json_value
from uju.cli.inspectpolicy import TimeRange, parse_policy_ids, parse_times, resolve_times
from uju.cli.main import main
from uju.run import policytrace
from uju.run.slices import OPEN_END

#: 모델 패키지의 이름입니다. 다른 테스트의 패키지와 겹치지 않습니다.
PACKAGE = "tracemodel"

#: 계약이 고르는 표에서 값을 읽는 모델. 프로퍼티 `out` 은 `flag` 에 따라 `rate` 나 `side` 를 읽으므로 정적 폐포에는
#: 둘 다 있고(엔진은 둘 다 계산합니다) 파이썬은 가지가 밟는 쪽만 계산합니다. 시간 메서드 `proj` 는
#: `model.compute` 의 길(폐포 전부를 계산)을 밟습니다. 문자 시간 메서드 `stage` 도 같은 길입니다.
MODEL_SOURCE = """from uju import Uju


class Model(Uju):
    @property
    def key(self) -> str:
        return self.policy_field("KEY", default="A")

    @property
    def flag(self) -> float:
        return float(self.policy_field("FLAG", default=0))

    @property
    def side_name(self) -> str:
        return self.policy_field("SIDE", default="SIDE_TABLE")

    @property
    def rate(self) -> float:
        return self.table_lookup("RATES", self.key, "VALUE")

    @property
    def side(self) -> float:
        return self.table_lookup(self.side_name, self.key, "VALUE")

    @property
    def out(self) -> float:
        if self.flag > 0:
            return self.side
        return self.rate

    def proj(self, t: int) -> float:
        return self.out * (t + 1)

    def stage(self, t: int) -> str:
        if t == 0:
            return self.key
        return "later"
"""


def _table(**values: float) -> pd.DataFrame:
    return pd.DataFrame({"KEY": list(values), "VALUE": list(values.values())}).set_index("KEY")


@pytest.fixture(autouse=True)
def table_cache(tmp_path, monkeypatch) -> None:
    """표의 캐시를 임시 폴더에 둡니다."""
    monkeypatch.setenv(cacheroot.CACHE_DIR_ENV, str(tmp_path / "cache"))


@pytest.fixture
def project(tmp_path):
    """모델 패키지, 표 둘, 계약 파일 둘이 있는 작업 폴더입니다. 전체 계약 번호 0, 1 은 a 파일에, 2 는 b 파일에 있습니다.

    - 계약 0: 모든 표를 읽습니다.
    - 계약 1: 기록 변수는 `rate` 만 읽습니다. 엔진만 계산하는 `side` 가 없는 표 `NOPE` 를 읽습니다.
    - 계약 2: 기록 변수 `out` 이 `side` 를 읽으므로 `NOPE` 에서 실패합니다.
    """
    return write_work_folder(
        tmp_path / PACKAGE,
        MODEL_SOURCE,
        vars={"out": [0]},
        policies={
            "a": {"KEY": ["A", "A"], "FLAG": [0, 0], "SIDE": ["SIDE_TABLE", "NOPE"]},
            "b": {"KEY": ["B"], "FLAG": [1], "SIDE": ["NOPE"]},
        },
        tables={"RATES": _table(A=0.1, B=0.2), "SIDE_TABLE": _table(A=1.0, B=2.0)},
        projection_months=3,
    ).root


def _inspect(root: Path, capsys, *argv: str) -> tuple[int, str, str]:
    status = main(["-C", str(root), "inspect", "policy", *argv])
    captured = capsys.readouterr()
    return status, captured.out, captured.err


# =============================================================================
# 사람용 출력과 종료 코드
# =============================================================================
def test_a_clean_policy_passes_every_check(project, capsys) -> None:
    status, out, err = _inspect(project, capsys, "0", "--vars", "out,proj(2)")

    assert status == 0
    assert "== policy 0 → a.parquet row 0, scenario 0 ==" in out
    # 시간 메서드는 계산 구간의 시작(여기서는 0)에서 한 번 계산합니다. `proj(2)` 의 2 는 쓰지 않습니다.
    assert "  out = 0.1" in out and "  proj = 0.1" in out
    assert "[ok] every property the engine computes is evaluated in Python without an exception" in out
    assert "[done] 1 policy" in out
    assert "[error]" not in out + err and "[failed]" not in out + err


def test_a_missing_table_names_the_table_and_the_model_frame(project, capsys) -> None:
    status, out, err = _inspect(project, capsys, "2")

    assert status == 1
    assert "== policy 2 → b.parquet row 0, scenario 0 ==" in out
    (line,) = [line for line in err.splitlines() if line.startswith("[error] out: FileNotFoundError")]
    assert "NOPE" in line and "@ __init__.py:" in line and line.endswith(" side")
    assert "[info] missing table: 'NOPE'" in out  # 없는 표는 `[info]` 이고, 예외를 낸 조회가 `[error]` 입니다
    assert "[failed] 1 of 1 policies (2) diverged: 1 variable exception" in err


def test_a_property_only_the_engine_computes_is_a_failure(project, capsys) -> None:
    """파이썬 경로는 `side` 를 읽지 않지만 엔진은 계약마다 계산합니다. 그래서 이 계약은 엔진에서만 중단합니다."""
    status, out, err = _inspect(project, capsys, "1")

    assert status == 1
    assert "  out = 0.1" in out
    assert "[error] side: FileNotFoundError" in err
    assert "1 exception in engine-only properties" in err

    status, out, _err = _inspect(project, capsys, "1", "--json")
    (policy,) = json_document(out)["policies"]
    assert status == 1 and policy["errors"] == []
    (error,) = policy["engine_only_errors"]
    assert error["attribute"] == "side" and error["type"] == "FileNotFoundError"
    assert error["frame"].startswith("__init__.py:") and error["frame"].endswith(" side")
    assert policy["engine"]["properties"] >= policy["engine"]["python_used"] + 1
    assert policy["engine"]["failed"] == 1


#: 계약 칸을 비교한 값을 수로 계산하는 모델. 칸의 값은 numpy 의 수라서 비교 결과가 `np.bool_` 입니다. `spare` 는 `proj` 가
#: 밟지 않는 가지에 있어 엔진만 계산합니다.
BOOL_SOURCE = """from uju import Uju


class Model(Uju):
    @property
    def held(self) -> float:
        flag = self.policy_field("FLAG", default=0)
        return (flag > 0) + (flag > 1) - (flag > 9) + 0.0

    @property
    def spare(self) -> float:
        return -(self.policy_field("FLAG", default=0) > 0) + 0.0

    def proj(self, t: int) -> float:
        if self.policy_field("FLAG", default=0) > 9:
            return self.spare
        return self.held * (t + 1)
"""


def test_a_bool_counts_as_a_number_like_in_the_engine(tmp_path, capsys) -> None:
    """모델 객체의 프로퍼티를 그대로 읽으면 `held` 는 1 이고 `spare` 는 `TypeError` 입니다. 엔진은 2 와 -1 로 계산합니다."""
    root = write_work_folder(
        tmp_path / "boolmodel", BOOL_SOURCE, vars={"proj": [0]}, policies={"a": {"FLAG": [2]}}, projection_months=3
    ).root
    status, out, err = _inspect(root, capsys, "0", "--vars", "held,spare,proj")

    assert status == 0 and "[error]" not in out + err
    assert "  held = 2.0" in out and "  spare = -1.0" in out and "  proj = 2.0" in out
    assert "[ok] every property the engine computes is evaluated in Python without an exception" in out

    status, out, _err = _inspect(root, capsys, "0", "--json")
    (policy,) = json_document(out)["policies"]
    assert status == 0 and policy["engine"] == {"properties": 2, "python_used": 0, "evaluated_unused": 2, "failed": 0}


def test_a_variable_failure_does_not_pass_the_prelude_check(project, capsys) -> None:
    """기록 변수가 실패하면 엔진만 계산하는 프로퍼티의 확인도 `[error]` 입니다.

    `side` 와 `out` 의 예외는 기록 변수의 예외와 같으므로 다시 적지 않습니다.
    """
    status, out, err = _inspect(project, capsys, "2")

    assert status == 1
    assert "[ok] every property the engine computes is evaluated in Python without an exception" not in out
    assert "[error] 2 properties the engine computes raised an exception in Python" in err

    status, out, _err = _inspect(project, capsys, "2", "--json")
    (policy,) = json_document(out)["policies"]
    assert status == 1 and policy["engine"]["failed"] == 2 and policy["engine_only_errors"] == []

    status, out, _err = _inspect(project, capsys, "0")  # 깨끗한 계약은 그대로 [ok]
    assert status == 0 and "[ok] every property the engine computes is evaluated in Python without an exception" in out


# =============================================================================
# --times
# =============================================================================
def test_times_puts_the_months_in_a_table_from_the_same_function_as_the_saved_value(project, capsys) -> None:
    """`proj(t) = out × (t + 1)` 입니다. 표의 값은 기록하는 시점의 값과 같은 함수(`evaluate_times`)로 계산합니다."""
    status, out, err = _inspect(project, capsys, "0", "--vars", "out,proj", "--times", "0:3")

    assert status == 0
    assert "  proj = 0.1" in out  # 저장 시점의 값은 그대로 한 줄
    lines = [line.strip() for line in out.splitlines()]
    head = lines.index("Monthly values (time = months after the valuation date, 3 rows):")
    assert lines[head + 1].split() == ["time", "out", "proj"]
    assert lines[head + 2].split() == ["0", "0.1", "0.1"]
    assert lines[head + 3].split() == ["1", "0.1", "0.2"]
    assert lines[head + 4].split()[:2] == ["2", "0.1"] and float(lines[head + 4].split()[2]) == pytest.approx(0.3)
    assert "[error]" not in out + err

    status, out, _err = _inspect(project, capsys, "0", "--vars", "out,proj", "--times", "0:3:2", "--json")
    document = json_document(out)
    assert status == 0 and document["times"] == [0, 2]
    (policy,) = document["policies"]
    assert policy["times"] == [0, 2]
    assert [(row["time"], row["out"]) for row in policy["rows"]] == [(0, 0.1), (2, 0.1)]
    assert [row["proj"] for row in policy["rows"]] == pytest.approx([0.1, 0.3])
    assert [(value["variable"], value["value"]) for value in policy["values"]] == [("out", 0.1), ("proj", 0.1)]


def test_a_text_time_method_shows_its_text(project, capsys) -> None:
    """문자 시간 메서드의 값은 0 이 아니라 문자입니다. 사람용 줄과 `--json` 문서가 같습니다."""
    status, out, err = _inspect(project, capsys, "0", "--vars", "stage", "--times", "0:3")

    assert status == 0 and "[error]" not in out + err
    assert "  stage = 'A'" in out
    lines = [line.strip() for line in out.splitlines()]
    head = lines.index("Monthly values (time = months after the valuation date, 3 rows):")
    assert [line.split() for line in lines[head + 2 : head + 5]] == [["0", "'A'"], ["1", "'later'"], ["2", "'later'"]]

    status, out, _err = _inspect(project, capsys, "0", "--vars", "stage", "--times", "0:3", "--json")
    (policy,) = json_document(out)["policies"]
    assert [(value["variable"], value["value"]) for value in policy["values"]] == [("stage", "A")]
    assert [row["stage"] for row in policy["rows"]] == ["A", "later", "later"]


@pytest.fixture
def compute_calls(monkeypatch) -> list[list[str]]:
    """`Uju.compute` 가 받은 변수 목록을 부른 순서대로 적습니다."""
    from uju import Uju

    calls: list[list[str]] = []
    compute = Uju.compute

    def counted(self, variables=None, **kwargs):
        calls.append(list(variables or []))
        return compute(self, variables, **kwargs)

    monkeypatch.setattr(Uju, "compute", counted)
    return calls


def test_time_methods_are_computed_once_per_policy(project, capsys, compute_calls) -> None:
    """기록 변수의 시간 메서드는 계약마다 `compute` 한 번으로 함께 계산합니다. 값은 따로 계산할 때와 같습니다."""
    status, out, err = _inspect(project, capsys, "0", "--vars", "out,proj,stage", "--times", "0:3")

    assert status == 0 and "[error]" not in out + err
    assert compute_calls == [["proj", "stage"]]
    assert "  proj = 0.1" in out and "  stage = 'A'" in out

    status, out, _err = _inspect(project, capsys, "0", "--vars", "proj,stage", "--times", "0:3", "--json")
    (policy,) = json_document(out)["policies"]
    assert [row["proj"] for row in policy["rows"]] == pytest.approx([0.1, 0.2, 0.3])
    assert [row["stage"] for row in policy["rows"]] == ["A", "later", "later"]


def test_a_failing_time_method_is_named_and_the_others_still_get_values(project, capsys, compute_calls) -> None:
    """여러 변수를 함께 계산하다 `out` 이 실패하면, `out` 에 의존하는 `proj` 를 빼고 나머지를 다시 계산합니다.

    `proj` 는 따로 계산해 예외를 그 변수에 적습니다.
    """
    status, out, err = _inspect(project, capsys, "2", "--vars", "proj,stage")

    assert status == 1
    assert compute_calls == [["proj", "stage"], ["stage"], ["proj"]]
    assert "  stage = 'B'" in out
    assert [line for line in err.splitlines() if line.startswith("[error] proj: FileNotFoundError")]


def test_times_beyond_the_horizon_are_cut_and_a_start_outside_it_stops(project, capsys) -> None:
    status, out, _err = _inspect(project, capsys, "0", "--vars", "proj", "--times", "1:9")

    assert status == 0
    assert "[info] The end of --times was cut at the projection horizon 3" in out
    assert "Monthly values (time = months after the valuation date, 2 rows):" in out

    status, _out, err = _inspect(project, capsys, "0", "--vars", "proj", "--times", "3:9")
    assert status == 1 and "outside the projection horizon" in err


def test_without_times_the_document_has_no_rows(project, capsys) -> None:
    status, out, _err = _inspect(project, capsys, "0", "--json")

    (policy,) = json_document(out)["policies"]
    assert status == 0 and policy["times"] == [] and policy["rows"] == []
    assert "Monthly values" not in out


def test_times_is_a_half_open_range_with_an_optional_step(capsys) -> None:
    assert parse_times("0:12") == (0, 12, 1)
    assert parse_times(":12") == (0, 12, 1)
    assert parse_times("12:") == (12, OPEN_END, 1)
    assert parse_times("0:120:12") == (0, 120, 12)
    for text, message in (
        ("12", "START:STOP"),
        ("a:b", "not an integer"),
        ("5:5", "is empty"),
        ("0:12:0", "STEP"),
        ("-1:3", "0 or above"),
    ):
        with pytest.raises(ValueError, match=message):
            parse_times(text)
    assert resolve_times(TimeRange(0, 12, 5), 100) == (0, 5, 10)
    assert resolve_times(TimeRange(2, OPEN_END, 1), 5) == (2, 3, 4)
    assert "cut at the projection horizon" not in capsys.readouterr().out
    assert resolve_times(TimeRange(0, 12, 1), 3) == (0, 1, 2)
    assert "cut at the projection horizon 3" in capsys.readouterr().out
    with pytest.raises(ValueError, match="outside the projection horizon"):
        resolve_times(TimeRange(3, 12, 1), 3)


# =============================================================================
# --json
# =============================================================================
def test_json_is_one_document_with_every_fact_and_the_same_exit_code(project, capsys) -> None:
    human, _out, _err = _inspect(project, capsys, "0,2")
    status, out, err = _inspect(project, capsys, "0,2", "--json")

    assert status == human == 1
    document = json_document(out)
    assert document["target"] == "policy" and document["exit_code"] == 1 and document["failed_policy_count"] == 1
    assert document["variables"] == ["out"] and document["scenario"] == 0
    assert document["model"]["package"] == PACKAGE and document["product"] is None
    clean, broken = document["policies"]

    assert (clean["policy_id"], clean["file"], clean["row"], clean["failed"]) == (0, "a.parquet", 0, False)
    assert [(value["variable"], value["value"]) for value in clean["values"]] == [("out", 0.1)]
    assert {"name": "RATES", "found": True, "routes": ["lookup"]} in clean["tables"]
    rates = [item for item in clean["lookups"] if item["table"] == "RATES"]
    assert rates and rates[0] == {"table": "RATES", "keys": ["A", "VALUE"], "found": True, "row": 0, "column": 0}

    assert (broken["policy_id"], broken["file"], broken["row"], broken["failed"]) == (2, "b.parquet", 0, True)
    (error,) = broken["errors"]
    assert error["variable"] == "out" and error["type"] == "FileNotFoundError" and "NOPE" in error["message"]
    assert error["frame"].endswith(" side")
    assert {"name": "NOPE", "found": False, "routes": ["lookup"]} in broken["tables"]
    # 사람용 줄은 stdout 이 아니라 stderr 에 남았습니다.
    assert "== policy 2 → b.parquet row 0" in err


#: 격자 참조를 읽는 모델입니다. `unread_ref` 는 만들지만 계약 0, 1 은 읽지 않습니다. 표 `OTHER` 는 아무도 읽지 않습니다.
GRID_PACKAGE = "gridtracemodel"
GRID_MODEL_SOURCE = """from typing import Annotated

from uju import cacheroot, Array, Shape, Uju, return_value


class Model(Uju):
    @property
    def key(self) -> str:
        return self.policy_field("KEY", default="A")

    @property
    def flag(self) -> float:
        return float(self.policy_field("FLAG", default=0))

    @property
    def grid_ref_value(self) -> Annotated[Array[int], Shape(5)]:
        out = return_value()
        self.grid_ref(out, "GRID", self.key)
        return out

    @property
    def unread_ref(self) -> Annotated[Array[int], Shape(5)]:
        out = return_value()
        self.grid_ref(out, "UNREAD", self.key)
        return out

    @property
    def rate(self) -> float:
        return self.table_lookup("RATES", self.key, "VALUE")

    @property
    def out(self) -> float:
        if self.flag > 0:
            return self.grid_cell(self.unread_ref, 0, 2026 * 12 + 1)
        return self.rate + self.grid_cell(self.grid_ref_value, 0, 2026 * 12 + 1)
"""


@pytest.fixture
def grid_project(tmp_path):
    """격자 참조를 쓰는 모델의 작업 폴더입니다. 두 계약 모두 표 `OTHER` 를 읽지 않습니다."""

    def grid(value: float) -> pd.DataFrame:
        return pd.DataFrame({"KEY": ["A"], "202601": [value], "202602": [value]}).set_index("KEY")

    return write_work_folder(
        tmp_path / GRID_PACKAGE,
        GRID_MODEL_SOURCE,
        vars={"out": [0]},
        policies={"a": {"KEY": ["A", "A"], "FLAG": [0, 0]}},
        tables={"RATES": _table(A=0.1, B=0.2), "OTHER": _table(A=9.0), "GRID": grid(1.0), "UNREAD": grid(5.0)},
        projection_months=3,
    ).root


def test_the_ledger_counts_grid_reads_and_not_the_kernel_pool_build(grid_project, capsys) -> None:
    """격자 참조로 읽은 표만 적습니다. 배열로 만들려고 한꺼번에 읽은 표는 적지 않습니다.

    `grid_ref` 를 처음 부르면 표 폴더의 모든 표를 읽습니다. 같은 분기를 실행한 두 계약에는 같은 표가 적혀야 합니다.
    """
    status, out, _err = _inspect(grid_project, capsys, "0,1", "--json")

    assert status == 0
    first, second = json_document(out)["policies"]
    expected = [
        {"name": "RATES", "found": True, "routes": ["lookup"]},
        {"name": "GRID", "found": True, "routes": ["grid_ref", "grid_cell"]},
        {"name": "UNREAD", "found": True, "routes": ["grid_ref"]},
    ]
    for policy in (first, second):
        assert sorted(policy["tables"], key=lambda item: item["name"]) == sorted(
            expected, key=lambda item: item["name"]
        )

    _status, human, _err = _inspect(grid_project, capsys, "0")
    assert "    GRID  (grid_ref, grid_cell)" in human and "    RATES\n" in human


# =============================================================================
# --run-id
# =============================================================================
#: run_id 를 값으로 읽는 모델입니다.
RUN_ID_PACKAGE = "runidtracemodel"
RUN_ID_MODEL_SOURCE = """from uju import Uju


class Model(Uju):
    @property
    def key(self) -> str:
        return self.policy_field("KEY", default="A")

    @property
    def out(self) -> float:
        return float(self.run_id) * 10.0
"""


@pytest.fixture
def run_ids_project(tmp_path):
    """`[run] run_ids = [1, 2]` 인 작업 폴더입니다."""
    return write_work_folder(
        tmp_path / RUN_ID_PACKAGE,
        RUN_ID_MODEL_SOURCE,
        vars={"out": [0]},
        policies={"a": {"KEY": ["A"]}},
        tables={"UNUSED": _table(A=0.0)},
        projection_months=3,
        run_ids=[1, 2],
    ).root


def test_run_id_picks_one_of_the_run_ids_and_defaults_to_the_first(run_ids_project, capsys) -> None:
    status, out, _err = _inspect(run_ids_project, capsys, "0")
    assert status == 0 and "  run_id: 1" in out and "  out = 10.0" in out

    status, out, _err = _inspect(run_ids_project, capsys, "0", "--run-id", "2")
    assert status == 0 and "  run_id: 2" in out and "  out = 20.0" in out

    status, out, _err = _inspect(run_ids_project, capsys, "0", "--run-id", "2", "--json")
    document = json_document(out)
    assert status == 0 and document["run_id"] == 2
    (policy,) = document["policies"]
    assert [(value["variable"], value["value"]) for value in policy["values"]] == [("out", 20.0)]


def test_a_run_id_outside_the_run_ids_stops_with_the_choices(run_ids_project, capsys) -> None:
    status, out, err = _inspect(run_ids_project, capsys, "0", "--run-id", "3")
    assert status == 1 and out == ""
    assert err.startswith("[failed] ") and "run_id not in [run] run_ids: 3" in err and "possible values: 1, 2" in err


def test_resolve_run_id_reads_run_ids_like_the_generated_runner() -> None:
    assert policytrace.resolve_run_id({}, None) == 1
    assert policytrace.resolve_run_id({"run_ids": [3, 5]}, None) == 3
    assert policytrace.resolve_run_id({"run_ids": [3, 5]}, 5) == 5
    assert policytrace.model_kwargs({"run_ids": [3, 5]}, 5)["run_id"] == 5
    with pytest.raises(ValueError, match="possible values: 3, 5"):
        policytrace.resolve_run_id({"run_ids": [3, 5]}, 4)


# =============================================================================
# 인자
# =============================================================================
@pytest.mark.parametrize(
    "argv",
    [
        ["inspect", "policy"],
        ["inspect", "boundary", "3"],
        ["inspect", "boundary", "--scenario", "1"],
        ["inspect", "boundary", "--times", "0:3"],
        ["inspect", "var", "out", "--run-id", "2"],
    ],
)
def test_the_target_and_its_arguments_must_pair(argv, project) -> None:
    """`POLICY`, `--scenario`, `--run-id`, `--times` 는 policy 에서만 쓰고, policy 에는 `POLICY` 가 필요합니다.

    어기면 종료 코드 2 입니다.
    """
    with pytest.raises(SystemExit) as caught:
        main(["-C", str(project), *argv])
    assert caught.value.code == 2


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["0:2"], "only as a comma-separated list"),
        (["3"], "is outside all 3 policies"),
        (["0", "--vars", "NOT_A_VARIABLE"], "not in the model"),
        (["0", "--scenario", "-1"], "Scenario number -1"),
    ],
)
def test_the_command_stops_with_the_reason(argv, message, project, capsys) -> None:
    """중단하면 stderr 에 `[failed]` 와 이유를 적고 종료 코드 1 입니다."""
    status, _out, err = _inspect(project, capsys, *argv)
    assert status == 1 and err.startswith("[failed] ") and message in err


def test_the_policy_list_is_a_comma_list_of_numbers() -> None:
    assert parse_policy_ids("12, 345,12") == [12, 345]
    with pytest.raises(ValueError, match="only as a comma-separated list"):
        parse_policy_ids("100:")
    with pytest.raises(ValueError, match="not an integer"):
        parse_policy_ids("a1")


def test_text_arrays_show_their_text_by_line_and_in_json() -> None:
    """문자 배열은 작으면 모두 보이고, 크면 모양과 빈 문자열이 아닌 원소의 수를 보입니다."""
    import numpy as np

    small = np.array(["A", "later"], dtype=object)
    assert display(small) == "array (2,) ['A', 'later']"
    assert json_value(small) == ["A", "later"]
    assert json_value(np.array(["A", "B"])) == ["A", "B"]

    cells = SHOWN_CELLS + 1
    for large in (np.array(["", "x"] * cells, dtype=object), np.array(["", "x"] * cells)):
        assert display(large) == f"array ({2 * cells},), {cells} non-empty strings, first cell ''"
        assert json_value(large) == {"shape": [2 * cells], "nonempty": cells}


def test_time_values_do_not_keep_the_compute_result_alive() -> None:
    """시간 메서드의 값은 `compute` 결과의 뷰가 아니라 사본입니다. 뷰이면 결과 전체가 메모리에 남습니다."""
    from types import SimpleNamespace

    import numpy as np

    from uju.definitions import DefinitionKind

    result = np.zeros((), dtype=[("ARR", "f8", (4, 2)), ("REC", [("a", "f8"), ("b", "f8")], (4,)), ("NUM", "f8", (4,))])
    result["ARR"][1] = (3.0, 4.0)
    result["REC"][2] = (5.0, 6.0)
    result["NUM"][3] = 7.0

    class Model:
        def _get_static_analyzer(self):
            info = SimpleNamespace(kind=DefinitionKind.TIME_METHOD)
            return SimpleNamespace(attributes={"ARR": info, "REC": info, "NUM": info})

        def compute(self, names):
            return result.view(np.recarray)  # Record 를 `Uju.compute` 처럼 np.record 로 반환합니다

    model = Model()
    (array,) = policytrace.evaluate_times(model, "ARR", [1])
    (record,) = policytrace.evaluate_times(model, "REC", [2])
    (number,) = policytrace.evaluate_times(model, "NUM", [3])

    assert array.tolist() == [3.0, 4.0] and not np.shares_memory(array, result)
    assert record.tolist() == (5.0, 6.0) and not np.shares_memory(record.base, result)
    assert number == 7.0
