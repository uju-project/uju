"""계산할 수 없는 계약만 실패로 남기고 나머지 계약은 계산하는지 확인합니다.

실패한 계약은 `shard.json` 의 `failed_policies` 에 적고 산출물의 행을 NaN 으로 둡니다. 종료 코드는
`EXIT_PARTIAL`(3)입니다. `uju run` 을 별도 프로세스로 실행합니다(`modelfolder.py`).
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from modelfolder import WorkFolder, write_work_folder

from uju.run.manifest import EXIT_PARTIAL, FailedPolicy, read_manifest
from uju.tables.messages import missing_field_message

pytestmark = pytest.mark.slow

#: 계약의 결과입니다. `out` 의 시나리오 평균이거나, 실패한 까닭입니다.
Outcome = float | str


def _engine_outcomes(folder: WorkFolder, stem: str, reason: Callable[[FailedPolicy], str]) -> list[Outcome]:
    """파일 하나의 결과를 계약 순서로 반환합니다. ``reason`` 은 실패한 계약의 기록에서 까닭을 읽습니다."""
    values = folder.output("by_policy", stem)["out"].tolist()
    failed = {item.policy_id: reason(item) for item in read_manifest(folder.root / "out").failed if item.stem == stem}
    assert [policy_id for policy_id, value in enumerate(values) if np.isnan(value)] == sorted(failed)
    return [failed.get(policy_id, value) for policy_id, value in enumerate(values)]


# =============================================================================
# 산출물의 형식
# =============================================================================

LOOKUP_MODEL = '''"""정수와 불리언 변수를 기록하는 모델입니다. 계약 1 은 표에 없는 키를 읽습니다."""
from uju import Uju


class Model(Uju):
    @property
    def sex(self) -> str:
        return self.policy_field("SEX", default="")

    @property
    def premium(self) -> float:
        return self.policy_field("PREMIUM", default=0.0)

    @property
    def load(self) -> float:
        return self.table_lookup("rates", self.sex, "LOAD")

    def count(self, t: int) -> int:
        return t + 1

    def flag(self, t: int) -> bool:
        return t >= 3

    def loaded(self, t: int) -> float:
        return self.premium * self.load
'''


def test_the_row_of_a_failed_policy_is_nan_in_every_column(tmp_path) -> None:
    """정수나 불리언 변수의 컬럼도 float64 입니다. 정수로 저장하면 평균이 잘리고 NaN 을 적을 수 없습니다."""
    folder = write_work_folder(
        tmp_path,
        LOOKUP_MODEL,
        vars={"count": [0, 6], "flag": [6], "loaded": [0]},
        policies={"P": {"SEX": ["M", "?"], "PREMIUM": [100.0, 200.0]}},
        tables={"rates": pd.DataFrame({"SEX": ["M"], "LOAD": [1.5]}).set_index("SEX")},
        num_scenarios=2,
    )
    done = folder.uju("run", code=EXIT_PARTIAL)
    assert "their rows are NaN and left out of the aggregates" in done.stdout + done.stderr
    assert [item.policy_id for item in read_manifest(tmp_path / "out").failed] == [1]

    by_policy, by_scenario, by_month = (folder.output(part) for part in ("by_policy", "by_scenario", "by_month"))
    assert set(by_policy.dtypes) == set(by_month.dtypes) == {np.dtype("float64")}
    assert by_policy[folder.labels].iloc[0].tolist() == [1.0, 7.0, 1.0, 150.0]
    assert by_policy.iloc[1].isna().all()
    # 집계는 성공한 계약 하나의 값입니다.
    assert by_scenario["count"].tolist() == [1.0, 1.0]
    assert by_month["count"].iloc[[0, 6]].tolist() == [1.0, 7.0]


# =============================================================================
# 수로 바꿀 수 없는 필드
# =============================================================================

PREMIUM_MODEL = '''"""계약의 필드 하나를 실수로 읽는 모델입니다."""
from uju import Uju


class Model(Uju):
    @property
    def premium(self) -> float:
        return self.policy_field("PREMIUM", default=0.0)

    def out(self, t: int) -> float:
        return self.premium * 2.0 + t
'''


def test_a_text_that_is_not_a_number(tmp_path) -> None:
    """문자 컬럼을 수로 읽을 때 `"100.0"` 은 100 이고, 천 단위 쉼표가 있는 `"1,000.0"` 은 그 계약의 실패입니다."""
    folder = write_work_folder(
        tmp_path, PREMIUM_MODEL, vars={"out": [0]}, policies={"P": {"PREMIUM": ["100.0", "1,000.0", "50"]}}
    )
    assert (
        "[warning] PREMIUM in policy file P.parquet is a string (string) column, "
        "but the model reads it with a numeric default" in folder.uju("check").stderr
    )
    folder.uju("run", code=EXIT_PARTIAL)

    def reason(item: FailedPolicy) -> str:
        assert item.error.startswith("ValueError:") and "1,000.0" in item.error
        assert "1,000.0" in item.detail and "out (line " in item.detail
        return "not a number"

    assert _engine_outcomes(folder, "P", reason) == [200.0, "not a number", 100.0]


# =============================================================================
# 계약 파일에 없는 필드
# =============================================================================

MISSING_FIELD_MODEL = '''"""계약 파일에 없는 필드를 기본값 없이(`default=float("nan")`) 읽는 모델입니다."""
from typing import Annotated

from uju import Array, Shape, Uju, return_value


class Model(Uju):
    @property
    def flag(self) -> float:
        return self.policy_field("FLAG", default=0)

    @property
    def depth(self) -> float:
        return self.policy_field("DEPTH", default=0)

    @property
    def branch(self) -> float:
        """FLAG 가 1 인 계약만 읽습니다."""
        if self.flag == 1:
            return self.policy_field("ABSENT", default=float("nan"))
        return 7.0

    @property
    def direct(self) -> float:
        """언제나 읽습니다."""
        return self.policy_field("ONLY_IN_A", default=float("nan"))

    @property
    def wrapped(self) -> float:
        """예외를 잡아 NaN 을 씁니다."""
        try:
            return self.policy_field("ABSENT_WRAPPED", default=float("nan"))
        except (KeyError, ValueError):
            return float("nan")

    @property
    def cells(self) -> Annotated[Array[float], Shape(3)]:
        """DEPTH 가 2 인 계약만 `X_2` 를 읽습니다."""
        out = return_value()
        for i in range(1, 3):
            if i <= self.depth:
                out[i] = self.policy_field(f"X_{i}", default=float("nan"))
        return out

    def out(self, t: int) -> float:
        missing = 1.0 if self.wrapped != self.wrapped else 100.0
        return self.branch + self.direct + missing + self.cells[1] + t
'''


def _missing_field(message: str) -> str:
    """오류 문구가 가리키는 필드의 이름입니다."""
    [name] = [name for name in ("ABSENT", "X_2", "ONLY_IN_A") if missing_field_message(name) in message]
    return name


def test_a_missing_field_fails_only_the_policies_that_read_it(tmp_path) -> None:
    """파이썬 경로에서도 같은 계약이 같은 필드로 실패합니다. `uju check` 는 `[warning]` 으로 알리고 통과합니다."""
    folder = write_work_folder(
        tmp_path,
        MISSING_FIELD_MODEL,
        vars={"out": [0]},
        policies={
            "A": {"FLAG": [0, 1, 0], "DEPTH": [1, 1, 2], "ONLY_IN_A": [10.0, 10.0, 10.0], "X_1": [0.5, 0.5, 0.5]},
            "B": {"FLAG": [0], "DEPTH": [1], "X_1": [0.5]},
        },
    )
    checked = folder.uju("check").stderr
    assert "fields are not in policy file B.parquet" in checked and "ONLY_IN_A (read by: direct)" in checked
    assert "leaves a policy that actually reads the field as failed" in checked
    assert "[error]" not in checked
    stderr = folder.uju("run", code=EXIT_PARTIAL).stderr
    assert "fields are not in policy file A.parquet" in stderr and "[failed]" not in stderr

    def reason(item: FailedPolicy) -> str:
        assert item.error.startswith("KeyError:")
        return _missing_field(item.detail)

    def python_outcome(stem: str, policy_id: int) -> Outcome:
        try:
            return folder.model(stem, policy_id=policy_id).out(0)
        except KeyError as error:
            return _missing_field(str(error))

    expected = {"A": [18.5, "ABSENT", "X_2"], "B": ["ONLY_IN_A"]}
    for stem, outcomes in expected.items():
        assert _engine_outcomes(folder, stem, reason) == outcomes
        assert [python_outcome(stem, policy_id) for policy_id in range(len(outcomes))] == outcomes


# =============================================================================
# 시나리오가 모자란 표
# =============================================================================

SCENARIOS = 3
SIZES = "from uju.lanes import lane_axis\n\nSCENARIO_LANES = lane_axis()\n"
SHORT_TABLE_MODEL = '''"""시나리오가 모자란 표(`SHORT`)를 FLAG 에 따라 읽는 모델입니다."""
from typing import Annotated

from uju import Array, Shape, Uju, at, return_value

from . import sizes


class Model(Uju):
    @property
    def flag(self) -> float:
        return self.policy_field("FLAG", default=0)

    @property
    def full_ref(self) -> Annotated[Array[int], Shape(5)]:
        out = return_value()
        self.grid_ref(out, "FULL", "KRW")
        return out

    @property
    def short_ref(self) -> Annotated[Array[int], Shape(5)]:
        """모든 계약이 참조를 만듭니다. 참조를 만드는 것만으로는 실패하지 않습니다."""
        out = return_value()
        self.grid_ref(out, "SHORT", "KRW")
        return out

    @property
    def short_column(self) -> Annotated[Array[float], Shape(sizes.SCENARIO_LANES)]:
        """FLAG 가 2 인 계약만 읽습니다."""
        out = return_value()
        if self.flag == 2:
            out[:] = self.scenario_column("SHORT", "KRW", 2026, 1)
        return out

    @property
    def caught(self) -> float:
        """FLAG 가 3 인 계약만 읽습니다. 조회 실패를 잡는 `try` 안입니다."""
        if self.flag != 3:
            return 0.0
        try:
            return self.grid_cell(self.short_ref, 0, 2026 * 12 + 1)
        except (ValueError, IndexError):
            return float("nan")

    def rate(self, t: int) -> float:
        """FLAG 가 1 인 계약만 `SHORT` 를 읽습니다. 기본값이 있습니다."""
        month = 2026 * 12 + 1 + t
        if self.flag == 1:
            return self.grid_cell(self.short_ref, self.scenario_id, month, default=0.0)
        return self.grid_cell(self.full_ref, self.scenario_id, month)

    def out(self, t: int) -> float:
        return self.rate(t) + at(self.short_column, self.scenario_id) + self.caught + t
'''
CARRY_MODEL = '''"""재사용을 선언한 시나리오 배열이, KIND 가 1 이면 시나리오가 모자란 표를 읽는 모델입니다."""
from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, return_value

from . import sizes


class Model(Uju):
    uju_spec = ModelSpec(carry_across_policies=("fund",))

    @property
    def kind(self) -> float:
        return self.policy_field("KIND", default=0)

    @property
    def fund(self) -> Annotated[Array[float], Shape(sizes.SCENARIO_LANES)]:
        out = return_value()
        if self.kind == 1:
            out[:] = self.scenario_column("SHORT", "KRW", 2026, 1)
        else:
            out[:] = self.scenario_column("FULL", "KRW", 2026, 1)
        return out

    def out(self, t: int) -> float:
        return at(self.fund, self.scenario_id) + t
'''
#: 파이썬 경로로 계산하는 스크립트입니다. 시나리오 수는 모델을 import 하기 전에 정하고 프로세스 안에서 바꿀 수 없으므로
#: (`uju.lanes`) 별도 프로세스에서 실행합니다. 계약마다 시나리오 평균이나 오류의 문구를 JSON 으로 출력합니다.
PYTHON_PATH = f"""
import json, sys
from pathlib import Path

from uju.lanes import set_lane_axis
from uju.tables.codes import LaneMismatchError

set_lane_axis({SCENARIOS})
root, policies = Path(sys.argv[1]), int(sys.argv[2])
sys.path.insert(0, str(Path(sys.argv[3])))
from modelfolder import WorkFolder


def outcome(policy_id):
    total = 0.0
    for scenario_id in range({SCENARIOS}):
        model = WorkFolder(root, {{}}).model(policy_id=policy_id, scenario_id=scenario_id)
        try:
            total += model.out(0)
        except (LaneMismatchError, IndexError) as error:
            return " ".join([str(error), *getattr(error, "__notes__", ())])
    return total / {SCENARIOS}


print(json.dumps([outcome(policy_id) for policy_id in range(policies)]))
"""


def _scenario_table(scenarios: int) -> pd.DataFrame:
    """첫 키가 시나리오인 월 격자 표입니다. 시나리오 `s` 의 값은 `100 × s` 이므로 시나리오 셋의 평균은 200 입니다."""
    numbers = range(1, scenarios + 1)
    values = {f"2026{month:02d}": [100.0 * number for number in numbers] for month in range(1, 13)}
    return pd.DataFrame({"SCENARIO": numbers, "CCY": "KRW", **values}).set_index(["SCENARIO", "CCY"])


def _short_table_folder(root: Path, model: str, policies: dict[str, list[int]]) -> WorkFolder:
    return write_work_folder(
        root,
        {"__init__.py": model, "sizes.py": SIZES},
        vars={"out": [0]},
        policies={"P": policies},
        tables={"FULL": _scenario_table(SCENARIOS), "SHORT": _scenario_table(2), "UNREAD": _scenario_table(2)},
        num_scenarios=SCENARIOS,
    )


def _short_table(message: str) -> str:
    """오류 문구에 표의 이름과 두 시나리오 수가 있는지 확인합니다."""
    assert "'SHORT'" in message.upper()
    assert "has 2 values" in message and f"lane count {SCENARIOS}" in message
    return "SHORT"


def _outcomes_of_both(folder: WorkFolder, policies: int) -> list[Outcome]:
    """엔진과 파이썬 경로의 결과가 같은지 확인하고 반환합니다."""

    def reason(item: FailedPolicy) -> str:
        assert item.error.startswith("LaneMismatchError:")
        return _short_table(item.detail)

    engine = _engine_outcomes(folder, "P", reason)
    argv = [sys.executable, "-c", PYTHON_PATH, str(folder.root), str(policies), str(Path(__file__).parent)]
    done = subprocess.run(argv, capture_output=True, encoding="utf-8", timeout=300, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    python = [_short_table(item) if isinstance(item, str) else item for item in json.loads(done.stdout)]
    assert engine == python
    return engine


def test_a_table_with_too_few_scenarios_fails_only_the_policies_that_read_it(tmp_path) -> None:
    """실패하는 것은 값을 읽을 때입니다. 기본값을 주거나 `try` 로 감싸도 실패합니다."""
    folder = _short_table_folder(tmp_path, SHORT_TABLE_MODEL, {"FLAG": [0, 1, 2, 3]})
    warning = "[warning] The scenario axis (SCENARIO) of table 'SHORT' has 2 values, fewer than [run] num_scenarios = 3"
    checked = folder.uju("check").stderr
    assert warning in checked and "[error]" not in checked
    assert "UNREAD" not in checked  # 모델이 읽지 않는 표는 점검하지 않습니다
    stderr = folder.uju("run", code=EXIT_PARTIAL).stderr
    assert warning in stderr and "[failed]" not in stderr
    assert _outcomes_of_both(folder, 4) == [200.0, "SHORT", "SHORT", "SHORT"]


def test_a_policy_does_not_reuse_the_result_of_a_failed_one(tmp_path) -> None:
    """계약 1 이 실패하면, 읽는 필드가 같은 계약 2 도 다시 계산해 실패합니다. 계약 0 의 값을 재사용하지도 않습니다."""
    folder = _short_table_folder(tmp_path, CARRY_MODEL, {"KIND": [0, 1, 1, 0, 0]})
    folder.uju("run", code=EXIT_PARTIAL)
    assert _outcomes_of_both(folder, 5) == [200.0, "SHORT", "SHORT", 200.0, 200.0]


# =============================================================================
# 표를 벗어난 시나리오 번호
# =============================================================================

OUTSIDE_MODEL = '''"""`grid_cell` 에 표의 시나리오 수를 벗어난 번호를 주는 모델입니다. KIND 가 0 인 계약만 표 안을 읽습니다."""
from typing import Annotated

from uju import Array, Shape, Uju, return_value


class Model(Uju):
    @property
    def kind(self) -> int:
        return int(self.policy_field("KIND", default=0))

    @property
    def full_ref(self) -> Annotated[Array[int], Shape(5)]:
        out = return_value()
        self.grid_ref(out, "FULL", "KRW")
        return out

    @property
    def fixed(self) -> float:
        """KIND 가 4 인 계약만 읽습니다. 시나리오와 무관해 준비 프로그램이 계산합니다."""
        if self.kind != 4:
            return 0.0
        return self.grid_cell(self.full_ref, 3, 2026 * 12 + 1, default=0.0)

    def out(self, t: int) -> float:
        month = 2026 * 12 + 1 + t
        if self.kind == 1:
            return self.grid_cell(self.full_ref, self.scenario_id + 1, month)
        if self.kind == 2:
            return self.grid_cell(self.full_ref, self.scenario_id - 1, month, default=0.0)
        if self.kind == 3:
            # 표에 없는 달이고 기본값이 있어도, 표에 없는 시나리오는 실패입니다.
            return self.grid_cell(self.full_ref, self.scenario_id + 100_000, 2025 * 12 + 1, default=0.0)
        if self.kind == 4:
            return self.fixed
        return self.grid_cell(self.full_ref, self.scenario_id, month)
'''


def _outside_number(message: str) -> str:
    """오류 문구에서 읽으려던 시나리오 번호를 읽습니다. 표의 시나리오 수도 적혀 있어야 합니다."""
    found = re.search(rf"scenario number (-?\d+), and the table has {SCENARIOS} scenarios, numbered 0 to 2", message)
    assert found, message
    return f"outside {found[1]}"


def test_a_scenario_number_outside_the_table_fails_the_policy(tmp_path) -> None:
    """확인하지 않으면 엔진은 풀에서 이웃한 행이나 다른 표의 값을 읽고 실패 없이 끝납니다. 두 경로의 문구가 같습니다."""
    folder = _short_table_folder(tmp_path, OUTSIDE_MODEL, {"KIND": [0, 1, 2, 3, 4]})
    folder.uju("run", code=EXIT_PARTIAL)

    def reason(item: FailedPolicy) -> str:
        assert item.error.startswith("IndexError: The scenario number of grid_cell is outside the table")
        return _outside_number(item.error)

    engine = _engine_outcomes(folder, "P", reason)
    argv = [sys.executable, "-c", PYTHON_PATH, str(folder.root), "5", str(Path(__file__).parent)]
    done = subprocess.run(argv, capture_output=True, encoding="utf-8", timeout=300, check=False)
    assert done.returncode == 0, done.stdout + done.stderr
    python = [_outside_number(item) if isinstance(item, str) else item for item in json.loads(done.stdout)]
    # 레인 0 부터 계산하므로 처음 벗어나는 번호가 적힙니다.
    assert engine == python == [200.0, "outside 3", "outside -1", "outside 100000", "outside 3"]


SHORT_REFERENCE_MODEL = '''"""정수 다섯이 아닌 배열을 참조로 읽는 모델입니다."""
from typing import Annotated

from uju import Array, Shape, Uju, return_value


class Model(Uju):
    @property
    def three(self) -> Annotated[Array[int], Shape(3)]:
        out = return_value()
        out[0] = 0
        return out

    def out(self, t: int) -> float:
        return self.grid_cell(self.three, self.scenario_id, 2026 * 12 + 1 + t, default=0.0)
'''


def test_a_reference_that_is_not_five_integers_stops_the_build(tmp_path) -> None:
    """엔진은 참조의 다섯 자리를 읽습니다. 짧은 배열을 받으면 배열 밖을 읽고 실패 없이 끝납니다."""
    folder = _short_table_folder(tmp_path, SHORT_REFERENCE_MODEL, {"KIND": [0]})
    assert "the reference of grid_cell must be an array of 5 integers" in folder.uju("run", code=1).stderr
