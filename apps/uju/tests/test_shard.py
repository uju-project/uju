"""샤드의 구간, 파일마다의 몫, 샤드 기록, 합치는 계획을 검사합니다."""

from __future__ import annotations

import itertools
import json
from pathlib import Path

import pytest

from uju.run.manifest import (
    EXIT_PARTIAL,
    MANIFEST_FILENAME,
    MANIFEST_FORMAT_VERSION,
    FailedPolicy,
    Manifest,
    read_manifest,
)
from uju.run.plan import plan_merge
from uju.run.slices import OPEN_END, parse_slice, plan_shares, resolve_slice, total_rows
from uju.run.workers import WorkerStats


# =============================================================================
# 구간
# =============================================================================
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0:10000", (0, 10000)),
        ("10000:", (10000, OPEN_END)),
        (":10000", (0, 10000)),
        (" 5 : 9 ", (5, 9)),
    ],
)
def test_parse_slice_reads_half_open_forms(text: str, expected) -> None:
    assert parse_slice(text, "--policies") == expected


@pytest.mark.parametrize("text", ["10000", "a:b", "5:5", "9:5", "-1:5"])
def test_parse_slice_rejects_nonsense(text: str) -> None:
    with pytest.raises(ValueError, match="--policies"):
        parse_slice(text, "--policies")


def test_resolve_slice_defaults_to_everything() -> None:
    assert resolve_slice(None, 300, "policies") == (0, 300)


def test_resolve_slice_clips_the_end_but_not_the_start() -> None:
    """끝이 전체를 넘으면 자릅니다. 시작이 전체 밖이면 계산할 것이 없으므로 오류입니다."""
    assert resolve_slice((200, 400), 300, "policies") == (200, 300)
    assert resolve_slice((200, OPEN_END), 300, "policies") == (200, 300)
    with pytest.raises(ValueError, match="outside the total size"):
        resolve_slice((300, 400), 300, "policies")


# =============================================================================
# 파일마다의 몫
# =============================================================================
FILES = [("a", 10), ("b", 20), ("c", 5)]


def test_plan_shares_cuts_across_file_boundaries() -> None:
    """구간은 모든 파일의 계약을 이은 번호로 정하므로 파일의 중간에서 나뉩니다."""
    shares = plan_shares(FILES, (5, 25))

    assert [(s.stem, s.start, s.stop) for s in shares] == [
        ("a", 5, 10),  # 5:10, 파일의 뒷부분입니다
        ("b", 0, 15),  # 10:25, 파일의 앞부분입니다
        ("c", 0, 0),  # 맡은 계약이 없습니다
    ]
    assert [s.empty for s in shares] == [False, False, True]


def test_plan_shares_covers_everything_when_whole() -> None:
    shares = plan_shares(FILES, (0, total_rows(FILES)))

    assert [(s.start, s.stop) for s in shares] == [(0, 10), (0, 20), (0, 5)]


def test_plan_shares_partitions_without_gap_or_overlap() -> None:
    """이어진 샤드들의 계약은 전체 계약과 같고 서로 겹치지 않습니다."""
    total = total_rows(FILES)
    cuts = [(0, 7), (7, 18), (18, total)]
    for stem, rows in FILES:
        covered = sorted(
            (s.start, s.stop) for cut in cuts for s in plan_shares(FILES, cut) if s.stem == stem and not s.empty
        )
        assert covered[0][0] == 0
        assert covered[-1][1] == rows
        assert all(a[1] == b[0] for a, b in itertools.pairwise(covered))


# =============================================================================
# 샤드의 기록
# =============================================================================
def _manifest(
    policies,
    scenarios,
    files=FILES,
    num_scenarios=8,
    build_digest="0123456789abcdef",
    horizon_cut=0,
    model_version="",
    model_digest="",
    nonfinite_policies=0,
) -> Manifest:
    return Manifest(
        num_scenarios=num_scenarios,
        projection_months=12,
        run_ids=(1, 2),
        policies=policies,
        scenarios=scenarios,
        files=plan_shares(files, policies),
        build_digest=build_digest,
        horizon_cut=horizon_cut,
        model_version=model_version,
        model_digest=model_digest,
        nonfinite_policies=nonfinite_policies,
    )


def test_manifest_round_trips_the_horizon_cut_count(tmp_path) -> None:
    """지평선이 만기보다 짧은 계약의 수를 기록에 적습니다. 적지 않은 기록은 0 입니다."""
    _manifest((5, 25), (0, 8), horizon_cut=3).write(tmp_path)
    assert read_manifest(tmp_path).horizon_cut == 3

    _manifest((5, 25), (0, 8)).write(tmp_path)
    assert read_manifest(tmp_path).horizon_cut == 0


def test_merge_adds_horizon_cuts_across_policy_shards_but_not_scenario_shards() -> None:
    """계약으로 나눈 샤드의 수는 더합니다. 시나리오로 나눈 샤드는 같은 계약을 세었으므로 더하지 않습니다."""
    by_policy = plan_merge([_manifest((0, 18), (0, 8), horizon_cut=2), _manifest((18, 35), (0, 8), horizon_cut=3)])
    assert by_policy.manifest.horizon_cut == 5

    by_scenario = plan_merge([_manifest((0, 35), (0, 3), horizon_cut=4), _manifest((0, 35), (3, 8), horizon_cut=4)])
    assert by_scenario.manifest.horizon_cut == 4


def test_manifest_round_trips_through_the_file(tmp_path) -> None:
    written = _manifest((5, 25), (0, 8))
    written.write(tmp_path)

    read = read_manifest(tmp_path)

    assert read.policies == (5, 25)
    assert read.scenarios == (0, 8)
    assert read.run_ids == (1, 2)
    assert read.files == written.files
    assert read.path == tmp_path / MANIFEST_FILENAME


def test_read_manifest_says_where_to_look_when_missing(tmp_path) -> None:
    with pytest.raises(ValueError, match="Shard record not found"):
        read_manifest(tmp_path)


def _drop_format_version(folder, value=None) -> None:
    """저장한 기록의 형식 버전을 `value` 로 바꿉니다. `None` 이면 뺍니다."""
    path = folder / MANIFEST_FILENAME
    document = json.loads(path.read_text(encoding="utf-8"))
    if value is None:
        del document["format_version"]
    else:
        document["format_version"] = value
    path.write_text(json.dumps(document), encoding="utf-8")


def test_a_written_manifest_carries_the_format_version_first(tmp_path) -> None:
    path = _manifest((5, 25), (0, 8)).write(tmp_path)

    document = json.loads(path.read_text(encoding="utf-8"))
    assert document["format_version"] == MANIFEST_FORMAT_VERSION == 4
    assert next(iter(document)) == "format_version"


@pytest.mark.parametrize("value", [None, 3, 5, "4"])
def test_read_manifest_refuses_a_missing_or_unknown_format_version(tmp_path, value) -> None:
    """형식 버전이 없거나 다른 기록은 읽지 않습니다.

    오류에 경로, 읽은 값, 기대한 버전, 다시 실행하라는 안내를 적습니다.
    """
    _manifest((5, 25), (0, 8)).write(tmp_path)
    _drop_format_version(tmp_path, value)

    with pytest.raises(ValueError, match="The shard record is not accepted") as caught:
        read_manifest(tmp_path)
    message = str(caught.value)
    assert str(tmp_path / MANIFEST_FILENAME) in message
    assert f"this uju reads version {MANIFEST_FORMAT_VERSION}" in message
    assert "Run that shard again" in message


def test_merge_refuses_a_shard_without_a_format_version(tmp_path) -> None:
    """형식 버전이 없는 샤드가 있으면 산출물 폴더를 만들기 전에 중단합니다."""
    import argparse

    from uju.cli import merge_cmd

    first, second = tmp_path / "a", tmp_path / "b"
    _manifest((0, 18), (0, 8)).write(first)
    _manifest((18, 35), (0, 8)).write(second)
    _drop_format_version(second)
    args = argparse.Namespace(
        inputs=[str(first), str(second)],
        out=str(tmp_path / "all"),
        policies=None,
        scenarios=None,
        json=False,
    )

    with pytest.raises(ValueError, match="The shard record is not accepted") as caught:
        merge_cmd.run(args)
    assert str(second / MANIFEST_FILENAME) in str(caught.value)
    assert not (tmp_path / "all").exists()


def test_retry_refuses_a_shard_without_a_format_version(tmp_path) -> None:
    """형식 버전이 없는 산출물 폴더는 `uju retry` 가 고치지 않습니다. 빌드를 고르기 전에 오류를 냅니다."""
    from uju.cli import retry_cmd

    out = tmp_path / "out"
    _manifest((0, 35), (0, 8)).write(out)
    _drop_format_version(out)
    before = (out / MANIFEST_FILENAME).read_bytes()

    with pytest.raises(ValueError, match="The shard record is not accepted"):
        retry_cmd.retry(str(tmp_path / "build"), str(out))
    assert (out / MANIFEST_FILENAME).read_bytes() == before


def test_a_run_without_slicing_records_the_whole() -> None:
    whole = _manifest((0, total_rows(FILES)), (0, 8))

    assert whole.whole


def test_manifest_round_trips_the_build_digest(tmp_path) -> None:
    """기록에 적은 빌드 지문을 그대로 읽습니다."""
    _manifest((5, 25), (0, 8), build_digest="a3f1c2d4e5f60718").write(tmp_path)

    assert read_manifest(tmp_path).build_digest == "a3f1c2d4e5f60718"


def test_manifest_round_trips_the_model_identity(tmp_path) -> None:
    """기록에 모델의 버전과 지문이 있어 산출물 폴더만 보고 어느 모델인지 알 수 있습니다."""
    _manifest((5, 25), (0, 8), model_version="1.4.1", model_digest="0123456789abcdef").write(tmp_path)

    read = read_manifest(tmp_path)
    assert read.model_version == "1.4.1"
    assert read.model_digest == "0123456789abcdef"

    # 정하지 않은 항목은 빈 값입니다.
    _manifest((5, 25), (0, 8)).write(tmp_path)
    assert read_manifest(tmp_path).model_version == ""
    assert read_manifest(tmp_path).model_digest == ""


def test_the_manifest_is_json_not_a_config_lookalike(tmp_path) -> None:
    """기록은 JSON 입니다. TOML 은 사용자가 고치는 파일에만 씁니다."""
    path = _manifest((5, 25), (0, 8)).write(tmp_path)

    assert path.name == "shard.json"
    assert json.loads(path.read_text(encoding="utf-8"))["format_version"] == MANIFEST_FORMAT_VERSION


# =============================================================================
# 합치기 계획
# =============================================================================
def test_policy_shards_become_ordered_groups() -> None:
    """계약으로 나눈 샤드는 계약 번호 순서로 이어 붙입니다. 그룹마다 샤드가 하나입니다."""
    plan = plan_merge([_manifest((0, 18), (0, 8)), _manifest((18, 35), (0, 8))])

    by_stem = {stem.stem: stem for stem in plan.stems}
    assert [(g.start, g.stop, g.sources) for g in by_stem["b"].groups] == [
        (0, 8, (0,)),
        (8, 20, (1,)),
    ]
    # 'c' 파일의 계약은 두 번째 샤드에만 있습니다.
    assert [(g.start, g.stop, g.sources) for g in by_stem["c"].groups] == [(0, 5, (1,))]


def test_scenario_shards_become_one_group_to_sum() -> None:
    """시나리오로 나눈 샤드는 계약 구간이 같으므로 한 그룹에서 더합니다."""
    plan = plan_merge([_manifest((0, 35), (0, 3)), _manifest((0, 35), (3, 8))])

    for stem in plan.stems:
        assert len(stem.groups) == 1
        assert stem.groups[0].sources == (0, 1)


def test_both_axes_form_a_grid() -> None:
    """두 축으로 나누면 그룹은 계약 순서이고 그룹 안은 시나리오 순서입니다."""
    manifests = [_manifest(policies, scenarios) for policies in ((0, 18), (18, 35)) for scenarios in ((0, 3), (3, 8))]

    plan = plan_merge(manifests)

    by_stem = {stem.stem: stem for stem in plan.stems}
    assert [(g.start, g.stop, g.sources) for g in by_stem["b"].groups] == [
        (0, 8, (0, 1)),
        (8, 20, (2, 3)),
    ]
    assert plan.manifest.policies == (0, 35)
    assert plan.manifest.scenarios == (0, 8)


def test_merge_refuses_a_hole() -> None:
    """빠진 샤드가 있으면 합계가 작아지므로 중단합니다."""
    with pytest.raises(ValueError, match="have a gap"):
        plan_merge([_manifest((0, 10), (0, 8)), _manifest((15, 35), (0, 8))])


def test_merge_refuses_a_missing_tail() -> None:
    with pytest.raises(ValueError, match="have a gap"):
        plan_merge([_manifest((0, 18), (0, 8))])


def test_a_missing_tail_names_the_target_to_declare() -> None:
    """일부 계약만 계산한 샤드를 목표 없이 합치면, 샤드들이 덮는 구간을 `--policies` 로 적으라고 안내합니다."""
    with pytest.raises(ValueError, match="have a gap") as caught:
        plan_merge([_manifest((0, 3), (0, 8)), _manifest((3, 7), (0, 8))])
    assert "declare the target range to uju merge with --policies 0:7" in str(caught.value)


def test_a_missing_head_names_the_target_to_declare() -> None:
    with pytest.raises(ValueError, match="have a gap") as caught:
        plan_merge([_manifest((5, 35), (0, 8))])
    assert "--policies 5:35" in str(caught.value)


def test_a_hole_in_the_middle_does_not_suggest_a_target() -> None:
    """가운데가 빠졌으면 목표 구간을 바꿔도 합칠 수 없으므로 `--policies` 를 권하지 않습니다."""
    with pytest.raises(ValueError, match="have a gap") as caught:
        plan_merge([_manifest((0, 10), (0, 8)), _manifest((15, 35), (0, 8))])
    assert "--policies" not in str(caught.value)


def test_missing_scenarios_name_the_scenario_target() -> None:
    with pytest.raises(ValueError, match="scenario ranges have a gap") as caught:
        plan_merge([_manifest((0, 35), (0, 3))])
    assert "declare the target range to uju merge with --scenarios 0:3" in str(caught.value)


def test_a_declared_target_that_is_not_covered_says_to_add_shards_or_narrow_it() -> None:
    with pytest.raises(ValueError, match="have a gap") as caught:
        plan_merge([_manifest((5, 10), (0, 8))], policies=(5, 25))
    message = str(caught.value)
    assert "Add shards for the missing ranges" in message and "(5:10)" in message


def test_merge_refuses_an_overlap() -> None:
    with pytest.raises(ValueError, match="overlap"):
        plan_merge(
            [
                _manifest((0, 20), (0, 8)),
                _manifest((18, 35), (0, 8)),
                _manifest((0, 18), (0, 8)),
            ]
        )


def test_merge_refuses_partial_scenarios() -> None:
    with pytest.raises(ValueError, match="scenario ranges have a gap"):
        plan_merge([_manifest((0, 35), (0, 3))])


def test_merge_refuses_shards_of_different_calculations() -> None:
    """시나리오 수나 파일 목록이 다르면 같은 계산의 샤드가 아닙니다."""
    with pytest.raises(ValueError, match="num_scenarios"):
        plan_merge(
            [
                _manifest((0, 35), (0, 8)),
                _manifest((0, 35), (0, 8), num_scenarios=9),
            ]
        )
    with pytest.raises(ValueError, match="policy file list"):
        plan_merge(
            [
                _manifest((0, 35), (0, 8)),
                _manifest((0, 35), (0, 8), files=[("a", 10), ("b", 20), ("c", 5), ("d", 0)]),
            ]
        )


def test_merge_refuses_shards_from_different_builds() -> None:
    """빌드가 다르면 값이 다를 수 있으므로 합치지 않습니다. 노드마다 uju 버전이나 모델 사본이 다르면 이렇게 됩니다."""
    with pytest.raises(ValueError, match="the builds differ"):
        plan_merge(
            [
                _manifest((0, 18), (0, 8), build_digest="aaaa000011112222"),
                _manifest((18, 35), (0, 8), build_digest="bbbb000011112222"),
            ]
        )


def test_merge_refuses_a_shard_that_does_not_declare_a_build() -> None:
    """빌드 지문이 비어 있으면 비교할 수 없으므로 합치지 않고 다시 실행하라고 안내합니다."""
    unknown = Manifest(**{**_manifest((18, 35), (0, 8), build_digest="").__dict__, "path": Path("b/shard.json")})

    with pytest.raises(ValueError, match="build fingerprint") as caught:
        plan_merge([_manifest((0, 18), (0, 8), build_digest="aaaa000011112222"), unknown])

    message = str(caught.value)
    assert str(Path("b/shard.json")) in message and "uju run" in message


def test_merge_carries_the_build_digest_when_all_shards_agree() -> None:
    plan = plan_merge(
        [
            _manifest((0, 18), (0, 8), build_digest="aaaa000011112222"),
            _manifest((18, 35), (0, 8), build_digest="aaaa000011112222"),
        ]
    )

    assert plan.manifest.build_digest == "aaaa000011112222"


def test_merge_refuses_shards_from_different_models() -> None:
    """노드마다 다른 버전의 모델을 읽었으면 그 버전들을 적고 중단합니다."""
    with pytest.raises(ValueError, match="the models differ"):
        plan_merge(
            [
                _manifest((0, 18), (0, 8), model_version="1.4.1", model_digest="aaaa000011112222"),
                _manifest((18, 35), (0, 8), model_version="1.4.2", model_digest="bbbb000011112222"),
            ]
        )


def test_merge_carries_the_model_identity_when_all_shards_agree() -> None:
    plan = plan_merge(
        [
            _manifest((0, 18), (0, 8), model_version="1.4.1", model_digest="aaaa000011112222"),
            _manifest((18, 35), (0, 8), model_version="1.4.1", model_digest="aaaa000011112222"),
        ]
    )

    assert plan.manifest.model_version == "1.4.1"
    assert plan.manifest.model_digest == "aaaa000011112222"

    # 하나라도 모르면 합친 기록도 모르는 것으로 적습니다.
    plan = plan_merge(
        [
            _manifest((0, 18), (0, 8), model_version="1.4.1", model_digest="aaaa000011112222"),
            _manifest((18, 35), (0, 8)),
        ]
    )
    assert plan.manifest.model_version == ""
    assert plan.manifest.model_digest == ""


def test_a_file_with_no_contracts_needs_no_shard() -> None:
    """계약이 없는 파일은 어느 샤드에도 없지만 빠진 구간으로 보지 않습니다."""
    files = [("a", 10), ("empty", 0)]
    plan = plan_merge([_manifest((0, 10), (0, 8), files=files)])

    by_stem = {stem.stem: stem for stem in plan.stems}
    assert by_stem["empty"].groups == ()
    assert by_stem["empty"].sources == ()


def test_a_whole_merge_shares_are_the_whole_files() -> None:
    """목표를 주지 않으면 모든 파일의 전체 계약을 합칩니다."""
    plan = plan_merge([_manifest((0, 35), (0, 8))])

    assert [(stem.stem, stem.share) for stem in plan.stems] == [
        ("a", (0, 10)),
        ("b", (0, 20)),
        ("c", (0, 5)),
    ]


# =============================================================================
# 일부 구간만 합치기
# =============================================================================
def test_partial_merge_covers_a_declared_target() -> None:
    """목표 구간을 주면 샤드들이 그 구간만 덮으면 됩니다."""
    plan = plan_merge(
        [_manifest((5, 15), (0, 8)), _manifest((15, 25), (0, 8))],
        policies=(5, 25),
    )

    assert plan.manifest.policies == (5, 25)
    assert plan.manifest.scenarios == (0, 8)
    assert not plan.manifest.whole
    by_stem = {stem.stem: stem for stem in plan.stems}
    # 파일마다의 몫은 a 가 5:10, b 가 0:15 이고 c 는 없습니다.
    assert by_stem["a"].share == (5, 10)
    assert by_stem["b"].share == (0, 15)
    assert by_stem["c"].share == (0, 0)
    assert by_stem["c"].sources == ()


def test_partial_merge_result_is_itself_a_shard() -> None:
    """일부 구간을 합친 산출물은 다시 더 큰 병합의 샤드로 쓸 수 있습니다."""
    inner = plan_merge(
        [_manifest((0, 10), (0, 8)), _manifest((10, 25), (0, 8))],
        policies=(0, 25),
    )

    outer = plan_merge([inner.manifest, _manifest((25, 35), (0, 8))])

    assert outer.manifest.whole


def test_partial_merge_refuses_pieces_outside_the_target() -> None:
    """목표 밖의 계약을 계산한 샤드가 있으면 중단합니다."""
    with pytest.raises(ValueError, match="cover more than the target"):
        plan_merge([_manifest((0, 18), (0, 8))], policies=(5, 25))


def test_partial_merge_refuses_a_hole_inside_the_target() -> None:
    with pytest.raises(ValueError, match="have a gap"):
        plan_merge(
            [_manifest((5, 10), (0, 8)), _manifest((15, 25), (0, 8))],
            policies=(5, 25),
        )


def test_partial_merge_narrows_the_scenario_axis_too() -> None:
    """시나리오에도 목표 구간을 줄 수 있습니다. 샤드들의 시나리오가 그 구간을 모두 덮어야 합니다."""
    plan = plan_merge(
        [_manifest((0, 35), (0, 3)), _manifest((0, 35), (3, 5))],
        scenarios=(0, 5),
    )

    assert plan.manifest.scenarios == (0, 5)
    with pytest.raises(ValueError, match="cover more than the target"):
        plan_merge([_manifest((0, 35), (0, 8))], scenarios=(0, 5))


def test_partial_merge_keeps_the_default_strict() -> None:
    """목표를 주지 않았으면 첫 샤드가 빠진 폴더들은 거절합니다."""
    with pytest.raises(ValueError, match="have a gap"):
        plan_merge([_manifest((5, 35), (0, 8))])


# =============================================================================
# 실패한 계약
# =============================================================================
def test_failed_policies_round_trip_through_the_file(tmp_path) -> None:
    """실패한 계약의 번호, 파일, 예외, 읽은 표가 기록에 그대로 남습니다."""
    failed = (
        FailedPolicy(79, "policies_a", "KeyError: ('key', 42)", "table 'rate_table …'"),
        FailedPolicy(105, "policies_b", "FileNotFoundError: -1"),
    )
    Manifest(
        num_scenarios=8,
        projection_months=12,
        run_ids=(1,),
        policies=(0, 30),
        scenarios=(0, 8),
        files=plan_shares(FILES, (0, 30)),
        failed=failed,
    ).write(tmp_path)

    read = read_manifest(tmp_path)

    assert read.failed == failed
    assert read.failed[1].detail == ""


def test_an_old_manifest_without_failures_reads_as_none_failed(tmp_path) -> None:
    _manifest((5, 25), (0, 8)).write(tmp_path)

    assert read_manifest(tmp_path).failed == ()


def test_merge_carries_failures_forward_without_calling_them_a_hole() -> None:
    """실패한 계약은 계산한 구간에 들어 있으므로 빠진 구간이 아닙니다. 병합한 기록에는 같은 계약을 한 번만 적습니다."""
    total = total_rows(FILES)
    left = _manifest((0, 15), (0, 8))
    left = Manifest(**{**left.__dict__, "failed": (FailedPolicy(3, "a", "KeyError: x"),)})
    right_a = Manifest(**{**_manifest((15, total), (0, 4)).__dict__, "failed": (FailedPolicy(20, "b", "E"),)})
    right_b = Manifest(**{**_manifest((15, total), (4, 8)).__dict__, "failed": (FailedPolicy(20, "b", "E"),)})

    plan = plan_merge([left, right_a, right_b])

    assert plan.manifest.whole
    assert [item.policy_id for item in plan.manifest.failed] == [3, 20]


def test_the_partial_exit_code_is_neither_success_nor_failure() -> None:
    """일부 계약만 실패한 종료 코드는 성공과도, 실패와도 다릅니다.

    부모와 조정자가 코드만 보고 합칠 수 있는지 판정합니다.
    """
    assert EXIT_PARTIAL not in (0, 1)


# =============================================================================
# 집계 그룹
# =============================================================================
def _grouped(policies, scenarios, rows) -> Manifest:
    return Manifest(**{**_manifest(policies, scenarios).__dict__, "group_by": ("PLAN_CODE",), "groups": rows})


def test_manifest_round_trips_the_group_table(tmp_path) -> None:
    """컬럼 이름과 값의 조합이 JSON 으로 바꿨다가 읽어도 같습니다. `None` 과 문자도 같습니다."""
    manifest = Manifest(
        **{
            **_manifest((0, 35), (0, 8)).__dict__,
            "group_by": ("PLAN_CODE", "REGION"),
            "groups": ((1, "EAST"), (None, "WEST")),
        }
    )
    manifest.write(tmp_path)

    back = read_manifest(tmp_path)

    assert back.group_by == ("PLAN_CODE", "REGION")
    assert back.groups == ((1, "EAST"), (None, "WEST"))
    assert read_manifest(tmp_path).groups == back.groups
    # 그룹이 없으면 빈 튜플입니다.
    _manifest((0, 35), (0, 8)).write(tmp_path)
    assert read_manifest(tmp_path).group_by == () and read_manifest(tmp_path).groups == ()


def test_merge_refuses_shards_with_different_group_tables() -> None:
    """같은 번호가 샤드마다 다른 그룹이면 다른 그룹의 값을 더하게 되므로 합치지 않습니다."""
    with pytest.raises(ValueError, match="aggregation groups"):
        plan_merge([_grouped((0, 18), (0, 8), ((1,), (2,))), _grouped((18, 35), (0, 8), ((1,), (3,)))])
    with pytest.raises(ValueError, match="aggregation groups"):
        plan_merge([_grouped((0, 18), (0, 8), ((1,),)), _manifest((18, 35), (0, 8))])


def test_merged_manifest_keeps_the_group_table() -> None:
    plan = plan_merge([_grouped((0, 18), (0, 8), ((1,), (2,))), _grouped((18, 35), (0, 8), ((1,), (2,)))])

    assert plan.manifest.group_by == ("PLAN_CODE",)
    assert plan.manifest.groups == ((1,), (2,))


# =============================================================================
# 워커 기록
# =============================================================================
def _with_worker(manifest: Manifest, stats: WorkerStats) -> Manifest:
    return Manifest(**{**manifest.__dict__, "worker": stats})


def test_worker_stats_summarize_the_policy_times_in_finish_order() -> None:
    stats = WorkerStats.measure(10.0, [(7, 4.0), (8, 0.5), (9, 1.5), (10, 0.25)])

    assert stats.policies_done == 4
    assert stats.first_policy_seconds == 4.0
    assert stats.median_policy_seconds == 1.0
    assert (stats.max_policy_seconds, stats.max_policy_id) == (4.0, 7)
    assert stats.wall_seconds == 10.0
    assert stats.host and stats.pid > 0 and stats.cpu_seconds >= 0.0


def test_worker_stats_with_no_finished_policy_are_zero_and_name_no_policy() -> None:
    stats = WorkerStats.measure(3.0, [])

    assert stats.policies_done == 0
    assert (stats.first_policy_seconds, stats.median_policy_seconds, stats.max_policy_seconds) == (0.0, 0.0, 0.0)
    assert stats.max_policy_id is None


def test_a_worker_record_shows_the_cpu_to_wall_ratio() -> None:
    line = WorkerStats("NODE01", 1234, 100.0, 15.0, 3, 5.0, 1.0, 20.0, 42).describe()

    assert "wall 100.0s" in line and "CPU 15.0s" in line and "CPU/wall 0.15" in line
    assert "first policy 5.0s" in line and "slowest policy 20.0s (policy_id=42)" in line
    assert "host=NODE01 pid=1234" in line

    empty = WorkerStats("N", 1, 0.0, 0.0, 0, 0.0, 0.0, 0.0, None)
    assert "(policy_id=" not in empty.describe()
    assert empty.cpu_ratio == 0.0


def test_manifest_round_trips_the_worker_record(tmp_path) -> None:
    stats = WorkerStats("NODE01", 1234, 100.0, 95.5, 3, 5.0, 1.0, 20.0, 42)
    _with_worker(_manifest((5, 25), (0, 8)), stats).write(tmp_path)

    assert read_manifest(tmp_path).worker == stats

    _with_worker(_manifest((5, 25), (0, 8)), WorkerStats("N", 1, 1.0, 1.0, 0, 0.0, 0.0, 0.0, None)).write(tmp_path)
    assert read_manifest(tmp_path).worker.max_policy_id is None

    _manifest((5, 25), (0, 8)).write(tmp_path)
    assert read_manifest(tmp_path).worker is None


def test_merge_ignores_worker_records_and_the_merged_manifest_has_none() -> None:
    """합칠 때 워커 기록은 비교하지 않습니다. 합친 산출물은 프로세스 하나의 결과가 아니므로 기록을 비워 둡니다."""
    left = _with_worker(_manifest((0, 18), (0, 8)), WorkerStats("NODE01", 1, 10.0, 9.0, 18, 2.0, 0.5, 2.0, 0))
    right = _with_worker(_manifest((18, 35), (0, 8)), WorkerStats("NODE02", 2, 70.0, 9.0, 17, 2.0, 0.5, 2.0, 18))

    plan = plan_merge([left, right])

    assert plan.manifest.whole
    assert plan.manifest.worker is None
