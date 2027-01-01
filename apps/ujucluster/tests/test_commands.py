"""조정자가 보낸 명세로 노드가 실행할 명령행을 만들고, 틀린 명세는 거절하는지 확인합니다."""

from __future__ import annotations

import pytest

from ujucluster.agent import commands
from ujucluster.errors import ClusterError

WORK = r"\\server\work\202602"
OUT = rf"{WORK}\out"
BUILD = rf"{OUT}\build\0123456789abcdef"
UJU = r"C:\uju\uju.exe"
PYTHON = r"C:\agent\python.exe"
WRAPPER = [PYTHON, "-m", "ujucluster.agent.taskrun"]

SPECS = {
    "plan": {"index": 0, "job_id": 7, "work_dir": WORK, "out_dir": OUT, "pieces": 3},
    "run": {
        "index": 1,
        "work_dir": WORK,
        "out_dir": OUT,
        "build_dir": BUILD,
        "axis": "policies",
        "slice": [10, 20],
        "jobs": 0,
    },
    "merge": {"index": 0, "out_dir": OUT, "pieces": 3, "policies": [0, 6], "scenarios": [0, 4]},
    "retry": {"index": 1, "work_dir": WORK, "out_dir": OUT, "retry_target": "part"},
}


def argv(kind: str, **changes: object) -> list[str]:
    spec = commands.Spec({"kind": kind, **SPECS[kind], **changes})
    return commands.build(spec, commands.Programs(uju=UJU, python=PYTHON))


def logged(log: str, *command: str) -> list[str]:
    """출력을 `log` 에 남기는 래퍼로 감싼 명령행입니다."""
    return [*WRAPPER, "exec", "--log", log, "--", *command]


def test_plan_splits_the_work_folder_with_the_uju_of_the_node() -> None:
    plan = [*WRAPPER, "plan", WORK, "--out", OUT, "--pieces", "3", "--job", "7", "--uju-exe", UJU]
    assert argv("plan") == logged(rf"{OUT}\plan.out.log", *plan)
    assert argv("plan", force=True) == logged(rf"{OUT}\plan.out.log", *plan, "--force")


def test_run_computes_one_piece_with_the_build_of_the_job() -> None:
    part = rf"{OUT}\parts\1"
    run = [UJU, "-C", WORK, "run", "--policies", "10:20", "--out", part, "--build-dir", BUILD, "-j"]
    assert argv("run") == logged(rf"{part}\task.out.log", *run)
    assert argv("run", jobs=8) == logged(rf"{part}\task.out.log", *run, "8")
    run[4:6] = ["--scenarios", "0:2"]
    assert argv("run", axis="scenarios", slice=[0, 2]) == logged(rf"{part}\task.out.log", *run)


def test_merge_names_the_computed_range() -> None:
    parts = [rf"{OUT}\parts\{index}" for index in range(3)]
    merge = [UJU, "merge", *parts, "--out", OUT, "--policies", "0:6", "--scenarios", "0:4"]
    assert argv("merge") == logged(rf"{OUT}\merge.out.log", *merge)


def test_retry_recomputes_a_part_or_the_merged_output() -> None:
    assert argv("retry") == logged(rf"{OUT}\retry.1.out.log", UJU, "-C", WORK, "retry", rf"{OUT}\parts\1")
    merged = argv("retry", index=0, retry_target="merged")
    assert merged == logged(rf"{OUT}\retry.0.out.log", UJU, "-C", WORK, "retry", OUT)


@pytest.mark.parametrize(
    ("kind", "changes"),
    [
        ("run", {"work_dir": r"C:\local"}),
        ("run", {"work_dir": "relative"}),
        ("run", {"out_dir": f"{WORK}\nx"}),
        ("run", {"build_dir": ""}),
        ("run", {"build_dir": r"relative\build"}),
        ("run", {"build_dir": r"C:\local\build"}),
        ("run", {"axis": "rows"}),
        ("run", {"slice": [5, 5]}),
        ("run", {"slice": ["0", "1"]}),
        ("run", {"slice": None}),
        ("run", {"jobs": -1}),
        ("run", {"jobs": True}),
        ("merge", {"pieces": 0}),
        ("merge", {"policies": None}),
        ("merge", {"policies": [6, 6]}),
        ("merge", {"scenarios": ["0", "1"]}),
        ("retry", {"retry_target": "elsewhere"}),
        ("plan", {"job_id": None}),
        ("plan", {"job_id": 0}),
    ],
)
def test_a_spec_outside_the_templates_is_rejected(kind: str, changes: dict) -> None:
    with pytest.raises(ClusterError):
        argv(kind, **changes)


def test_an_unknown_kind_is_rejected() -> None:
    spec = commands.Spec({**SPECS["run"], "kind": "shell"})
    with pytest.raises(ClusterError, match="kind in the task spec is not one of plan, run, merge, retry: 'shell'"):
        commands.build(spec, commands.Programs(uju=UJU, python=PYTHON))


def test_local_paths_are_accepted_only_when_the_coordinator_allows_them() -> None:
    spec = {"kind": "retry", "index": 0, "work_dir": "/work", "out_dir": "/work/out", "retry_target": "merged"}
    programs = commands.Programs(uju="uju", python="python")
    with pytest.raises(ClusterError, match="not a UNC path"):
        commands.build(commands.Spec(spec), programs)
    command = commands.build(commands.Spec(spec, require_unc=False), programs)
    assert command[-5:] == ["uju", "-C", "/work", "retry", "/work/out"]
