"""`uju run --jobs` 가 계약을 샤드로 나누는 계산을 확인합니다.

워커를 실행하는 것은 `test_parallel_workers.py` 가 확인합니다.
"""

from __future__ import annotations

import itertools

import pytest

from uju.run.parallel import clear_parts
from uju.run.pool import straggler_chunks
from uju.run.slices import CHUNKS_PER_WORKER, chunk_size, chunks_of_size, plan_axis, plan_chunks, split_chunks


# =============================================================================
# 개수로 나누기
# =============================================================================
def test_split_chunks_partitions_without_gap_or_overlap() -> None:
    pieces = split_chunks((0, 900), 4)

    assert pieces == [(0, 225), (225, 450), (450, 675), (675, 900)]


def test_split_chunks_spreads_the_remainder() -> None:
    """나머지를 고르게 나눕니다. 가장 큰 구간과 가장 작은 구간의 차이가 1 입니다."""
    pieces = split_chunks((0, 10), 3)

    assert pieces == [(0, 3), (3, 6), (6, 10)]
    assert pieces[0][0] == 0 and pieces[-1][1] == 10
    assert all(a[1] == b[0] for a, b in itertools.pairwise(pieces))


def test_split_chunks_respects_a_partial_base() -> None:
    """`--policies` 로 정한 구간도 나눕니다. 구간의 시작이 0 이 아닙니다."""
    pieces = split_chunks((100, 500), 2)

    assert pieces == [(100, 300), (300, 500)]


# =============================================================================
# 크기로 나누기
# =============================================================================
def test_chunks_of_size_cuts_consecutive_pieces_with_a_short_tail() -> None:
    pieces = chunks_of_size((0, 10), 4)

    assert pieces == [(0, 4), (4, 8), (8, 10)]
    assert all(a[1] == b[0] for a, b in itertools.pairwise(pieces))


def test_chunks_of_size_keeps_a_small_base_whole() -> None:
    assert chunks_of_size((100, 105), 10) == [(100, 105)]


def test_default_chunk_size_targets_chunks_per_worker_on_the_policy_axis() -> None:
    """계약 96건을 워커 32개로 나누는 큰 실행에서는 샤드 하나가 계약 8건입니다."""
    assert CHUNKS_PER_WORKER == 12
    assert chunk_size(32 * 96, 32, "policies") == 8
    assert chunk_size(900, 4, "policies") == 19
    assert chunk_size(5, 2, "policies") == 1  # 1 아래로 내려가지 않습니다


def test_default_chunk_size_is_one_per_worker_on_the_scenario_axis() -> None:
    """시나리오로 나누면 샤드마다 계약의 상태를 다시 계산하므로 워커마다 하나씩만 만듭니다."""
    assert chunk_size(1000, 8, "scenarios") == 125
    assert chunk_size(2, 2, "scenarios") == 1


def test_explicit_chunk_size_wins_and_must_be_positive() -> None:
    assert chunk_size(900, 4, "policies", explicit=5) == 5
    with pytest.raises(ValueError, match="--chunk-size"):
        chunk_size(900, 4, "policies", explicit=0)


# =============================================================================
# 나눌 축 고르기
# =============================================================================
def test_plan_axis_prefers_the_policy_axis() -> None:
    axis, pieces = plan_axis((0, 900), (0, 2), 4)

    assert axis == "policies"
    assert len(pieces) == 4


def test_plan_axis_falls_back_to_scenarios_when_policies_are_few() -> None:
    """계약이 1건이면 시나리오로 나눕니다."""
    axis, pieces = plan_axis((0, 1), (0, 8), 4)

    assert axis == "scenarios"
    assert pieces == [(0, 2), (2, 4), (4, 6), (6, 8)]


def test_plan_axis_caps_at_the_scenario_span() -> None:
    axis, pieces = plan_axis((0, 1), (0, 2), 8)

    assert axis == "scenarios"
    assert pieces == [(0, 1), (1, 2)]


def test_plan_axis_yields_one_piece_when_nothing_divides() -> None:
    """나눌 수 없으면 샤드가 하나이고, 호출자는 워커 없이 실행합니다."""
    _axis, pieces = plan_axis((0, 1), (0, 1), 8)

    assert len(pieces) == 1


def test_plan_chunks_cuts_the_policy_axis_into_many_small_pieces() -> None:
    axis, pieces, count = plan_chunks((0, 900), (0, 2), 4)

    assert axis == "policies"
    assert count == 4
    assert len(pieces) == 48 and pieces[0] == (0, 19) and pieces[-1] == (893, 900)


def test_plan_chunks_keeps_one_piece_per_worker_on_the_scenario_axis() -> None:
    axis, pieces, count = plan_chunks((0, 1), (0, 8), 4)

    assert axis == "scenarios"
    assert pieces == [(0, 2), (2, 4), (4, 6), (6, 8)] and count == 4


def test_plan_chunks_never_uses_more_workers_than_pieces() -> None:
    """계약 5건을 워커 8개로 나누면 시나리오로 나눠 샤드 2개와 워커 2개가 됩니다."""
    axis, pieces, count = plan_chunks((0, 5), (0, 2), 8)

    assert axis == "scenarios"
    assert pieces == [(0, 1), (1, 2)] and count == 2


def test_plan_chunks_honours_an_explicit_size() -> None:
    _axis, pieces, count = plan_chunks((0, 10), (0, 2), 2, explicit=3)

    assert pieces == [(0, 3), (3, 6), (6, 9), (9, 10)] and count == 2


# =============================================================================
# 오래 걸리는 샤드 찾기
# =============================================================================
def test_stragglers_need_enough_finished_samples() -> None:
    assert straggler_chunks({3: 0.0}, [1.0, 1.0, 1.0], now=100.0) == []


def test_stragglers_exceed_the_median_multiple_and_come_longest_first() -> None:
    durations = [1.0, 1.0, 1.0, 1.0]  # 중앙값이 1 이므로 기준은 2 입니다
    running = {3: 97.0, 4: 99.0, 5: 97.5}  # 걸린 시간은 3, 1, 2.5 입니다

    assert straggler_chunks(running, durations, now=100.0) == [3, 5]


# =============================================================================
# 샤드 폴더 지우기
# =============================================================================
def test_clear_parts_ignores_a_missing_folder(tmp_path) -> None:
    clear_parts(tmp_path / "parts")  # 오류가 나지 않습니다


def test_clear_parts_removes_our_own_leftovers(tmp_path) -> None:
    """워커의 로그나 샤드의 기록이 있는 폴더는 이 명령이 만든 것입니다."""
    parts = tmp_path / "parts"
    (parts / "0" / "3").mkdir(parents=True)
    (parts / "0" / "worker.log").write_bytes(b"")
    (parts / "0" / "3" / "shard.json").write_text("{}", encoding="utf-8")
    (parts / "1").mkdir()  # 워커를 시작하다 중단하면 빈 폴더가 남습니다
    (parts / "2").mkdir()
    (parts / "2" / "worker.log").write_bytes(b"")  # 워커가 중간에 끝나면 기록이 없습니다

    clear_parts(parts)

    assert not parts.exists()


def test_clear_parts_refuses_foreign_entries(tmp_path) -> None:
    """로그도 기록도 없는 폴더는 이 명령이 만든 것이 아니므로 지우지 않습니다."""
    parts = tmp_path / "parts"
    (parts / "keep").mkdir(parents=True)
    (parts / "keep" / "important.txt").write_text("!", encoding="utf-8")

    with pytest.raises(ValueError, match="an entry this command did not create"):
        clear_parts(parts)
    assert (parts / "keep" / "important.txt").exists()
