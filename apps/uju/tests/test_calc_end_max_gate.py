"""시간 축의 길이(`uju_spec.calc_end_max`)를 넘는 저장 시점과 계산 끝을 알리는지 확인합니다.

- 저장 시점은 실행 전 점검이 `projection_months` 와 `calc_end_max` 둘 다와 비교합니다.
- `projection_months > calc_end_max` 이면 `[info]` 로 알립니다.
- 계산 끝이 축을 넘는 계약은 실행이 `axis_cut` 으로 세어 샤드 기록에 적습니다.
- `calc_end` 가 리터럴이면 `uju check` 가 비교합니다.
"""

from __future__ import annotations

import pytest
from modelfolder import write_work_folder

from uju import ModelSpec
from uju.analysis.analyzer import ModelAnalyzer
from uju.build import vars as build_vars
from uju.build.vars import OutputSpec
from uju.cli import gate
from uju.cli.check import closure, times
from uju.cli.report import axis_cut_note
from uju.core import Uju
from uju.run import preflight
from uju.run.manifest import FailedPolicy, Manifest, read_manifest
from uju.run.patch import plan_patch
from uju.run.plan import plan_merge
from uju.run.slices import plan_shares


class CappedModel(Uju):
    """계산 끝이 계약마다 다른 모델입니다. 상한(8)을 넘는 계약은 실행이 셉니다."""

    uju_spec = ModelSpec(calc_end="term", calc_end_max=8)

    @property
    def term(self) -> float:
        return float(self.policy["TERM"])

    def out(self, t: int) -> float:
        return float(t)


class LiteralEndModel(Uju):
    """계산 끝이 리터럴 24 이고 상한이 8 입니다. 실행하지 않아도 어긋난 것을 알 수 있습니다."""

    uju_spec = ModelSpec(calc_end="24", calc_end_max=8)

    def out(self, t: int) -> float:
        return float(t)


# =============================================================================
# (a) 저장 시점은 상한 둘 중 이른 인덱스 안이어야 합니다
# =============================================================================
def test_an_output_time_outside_the_axis_is_a_problem_even_inside_the_horizon() -> None:
    """투영 기간(12) 안의 시점이어도 배열의 길이가 6 이면 시점 6 의 값은 계산하지 않은 0 입니다."""
    problem = preflight.output_time_problem((("RESERVE", 0), ("RESERVE", 6)), 12, 6)

    assert "time axis" in problem
    assert "calc_end_max = 6" in problem
    assert "Raise calc_end_max to 7 or more" in problem


def test_the_horizon_still_wins_when_it_is_the_earlier_bound() -> None:
    problem = preflight.output_time_problem((("RESERVE", 6),), 6, 300)

    assert "projection horizon" in problem
    assert "projection_months = 6" in problem


def test_an_axis_length_alone_is_enough_to_judge() -> None:
    """`uju check` 는 실행 입력이 없어도 모델의 상한으로 점검합니다."""
    assert preflight.output_time_problem((("RESERVE", 8),), None, 8)
    assert preflight.output_time_problem((("RESERVE", 7),), None, 8) is None
    assert preflight.output_time_problem((("RESERVE", 8),), None, None) is None


def test_the_ok_line_names_both_bounds(capsys) -> None:
    assert gate.report_output_times((("LIABILITY", 0),), 12, 300)
    assert "[ok] horizon 12, time axis 300, 1 recorded variable at 1 save point" in capsys.readouterr().out


# =============================================================================
# (b) 지평선이 축보다 멀면 `[info]`
# =============================================================================
def test_a_horizon_beyond_the_axis_is_a_notice(monkeypatch, capsys) -> None:
    from uju.run import job as runjob

    monkeypatch.setattr(runjob, "root_job", lambda: {"projection_months": 24})
    monkeypatch.setattr(build_vars, "configured_vars", lambda override=None: [OutputSpec("out", 0)])
    times.report_horizon(closure.Closure.build(ModelAnalyzer(CappedModel)))

    out = capsys.readouterr().out
    assert "[info] projection_months = 24 > uju_spec.calc_end_max = 8" in out
    assert "rows from 8 on in by_month are uncomputed zeros" in out


# =============================================================================
# 실행이 세는 계약의 수
# =============================================================================


FILES = (("a", 10), ("b", 10))


def _manifest(policies, scenarios, *, axis_cut: int = 0, failed=(), policy_rows=()) -> Manifest:
    return Manifest(
        num_scenarios=2,
        projection_months=12,
        run_ids=(1,),
        policies=policies,
        scenarios=scenarios,
        files=plan_shares(FILES, policies),
        build_digest="0123456789abcdef",
        failed=tuple(failed),
        axis_cut=axis_cut,
        policy_rows=policy_rows,
    )


def test_manifest_round_trips_the_axis_cut_count(tmp_path) -> None:
    _manifest((0, 20), (0, 2), axis_cut=3).write(tmp_path)
    assert read_manifest(tmp_path).axis_cut == 3


def test_merge_adds_axis_cut_across_policy_shards_but_not_scenario_shards() -> None:
    by_policy = plan_merge([_manifest((0, 10), (0, 2), axis_cut=2), _manifest((10, 20), (0, 2), axis_cut=3)])
    assert by_policy.manifest.axis_cut == 5

    by_scenario = plan_merge([_manifest((0, 20), (0, 1), axis_cut=4), _manifest((0, 20), (1, 2), axis_cut=1)])
    assert by_scenario.manifest.axis_cut == 4


def test_the_note_says_to_raise_the_model_cap() -> None:
    note = axis_cut_note(_manifest((0, 20), (0, 2), axis_cut=7))
    assert "For 7 policies" in note
    assert "calc_end_max" in note


def test_retry_adds_the_axis_cut_of_the_policies_it_reran() -> None:
    # 실패 항목에는 run_id 와 시나리오 구간이 있습니다. 재시도가 그 구간만 다시 실행합니다.
    target = _manifest(
        (0, 20),
        (0, 2),
        axis_cut=1,
        failed=(FailedPolicy(3, "a", "KeyError: x", "", run_id=1, scenarios=(0, 2)),),
    )
    patch = _manifest((0, 20), (0, 2), axis_cut=1, policy_rows=(("a", (3,)),))
    plan = plan_patch(target, patch)
    assert plan.manifest.axis_cut == 2


#: 경과 월부터 계산하고 시간 배열의 길이는 적지 않은 모델입니다. 배열의 길이는 `projection_months` 입니다.
ORIGIN_MODEL = '''"""경과 월부터 계산하는 모델입니다."""
from uju import ModelSpec, Uju


class Model(Uju):
    uju_spec = ModelSpec(calc_origin="elapsed")

    @property
    def elapsed(self) -> int:
        return int(self.policy_field("ELAPSED", default=0))

    @property
    def term(self) -> int:
        return int(self.policy_field("TERM", default=0))

    def out(self, t: int) -> float:
        return float(t) + 1.0
'''


@pytest.mark.slow
def test_the_run_counts_policies_whose_output_times_leave_the_array(tmp_path) -> None:
    """저장 시점 k 는 배열의 `경과 월 + k` 를 읽습니다. 배열 밖이면 그 셀은 0 이고 계약을 셉니다."""
    folder = write_work_folder(
        tmp_path, ORIGIN_MODEL, vars={"out": [0, 6, 11]}, policies={"P": {"ELAPSED": [0, 3, 8], "TERM": [0, 0, 0]}}
    )
    done = folder.uju("run")
    log = done.stdout + done.stderr
    assert "time array" in log and "calc_end_max" in log
    assert read_manifest(tmp_path / "out").axis_cut == 2
    frame = folder.output("by_policy")
    assert frame["out"].tolist() == [1.0, 4.0, 9.0]
    assert frame["out(6)"].tolist() == [7.0, 10.0, 0.0]
    assert frame["out(11)"].tolist() == [12.0, 0.0, 0.0]


@pytest.mark.slow
def test_the_run_counts_a_valuation_past_the_axis_when_the_model_has_no_end(tmp_path) -> None:
    """`calc_end` 가 없으면 계약이 끝났는지 모릅니다. 평가 시점이 배열(12) 밖인 계약의 0 은 계산하지 못한 0 입니다."""
    folder = write_work_folder(
        tmp_path,
        ORIGIN_MODEL.replace('calc_origin="elapsed"', 'calc_origin="elapsed", calc_end_max=12'),
        vars={"out": [0]},
        policies={"P": {"ELAPSED": [3, 12, 20], "TERM": [0, 0, 0]}},
    )
    done = folder.uju("run")
    assert "time array" in done.stdout + done.stderr
    assert read_manifest(tmp_path / "out").axis_cut == 2
    assert folder.output("by_policy")["out"].tolist() == [4.0, 0.0, 0.0]


@pytest.mark.slow
def test_the_run_does_not_count_times_after_the_end_of_the_policy(tmp_path) -> None:
    """계산 끝 뒤의 0 은 배열이 짧아서 생긴 0 이 아닙니다. 셋째 계약만 계산 끝(20)보다 배열의 끝(12)이 앞입니다."""
    folder = write_work_folder(
        tmp_path,
        ORIGIN_MODEL.replace('calc_origin="elapsed"', 'calc_origin="elapsed", calc_end="term"'),
        vars={"out": [0, 6, 11]},
        policies={"P": {"ELAPSED": [3, 8, 8], "TERM": [10, 10, 20]}},
    )
    folder.uju("run")
    assert read_manifest(tmp_path / "out").axis_cut == 1


# =============================================================================
# `uju check`
# =============================================================================
def test_check_compares_a_literal_calc_end_with_the_cap(capsys) -> None:
    closure.report_axis_contract(closure.Closure.build(ModelAnalyzer(LiteralEndModel)))

    err = capsys.readouterr().err
    assert "[error]" in err
    assert "ModelSpec.calc_end = 24 exceeds calc_end_max = 8" in err


def test_a_named_calc_end_is_left_to_the_runner(capsys) -> None:
    """`calc_end` 가 이름이면 계약마다 값이 다르므로 `uju check` 가 판정하지 않습니다. 실행의 `axis_cut` 이 셉니다."""
    closure.report_axis_contract(closure.Closure.build(ModelAnalyzer(CappedModel)))
    assert "[error]" not in capsys.readouterr().err


class CapOnlyModel(Uju):
    """계산 끝은 선언하지 않고 시간 축의 길이만 선언한 모델입니다."""

    uju_spec = ModelSpec(calc_end_max=8)

    def out(self, t: int) -> float:
        return float(t)


@pytest.mark.parametrize("model_cls", [CapOnlyModel, CappedModel])
@pytest.mark.parametrize("time_index", [7, 8])
def test_check_compares_the_saved_times_with_the_cap(monkeypatch, model_cls, time_index) -> None:
    from uju.run import job as runjob

    monkeypatch.setattr(runjob, "root_job", lambda: {"projection_months": 12})
    monkeypatch.setattr(build_vars, "configured_vars", lambda override=None: [OutputSpec("out", time_index)])
    prepared = closure.Closure.build(ModelAnalyzer(model_cls))
    assert closure.report_output_times(prepared) is (time_index < 8)
