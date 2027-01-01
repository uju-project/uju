"""저장소의 행을 HTTP API 가 응답하는 값으로 바꿉니다."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence

from .. import paths
from ..states import JOB_LABELS, PRIORITY_NAMES, TASK_LABELS, TaskKind, TaskState


def job_label(job: sqlite3.Row) -> str:
    """작업 상태의 표시 이름입니다. 사용자가 읽는 문구에는 DB 의 상태 값 대신 이 이름을 씁니다."""
    return JOB_LABELS[job["state"]].text


def listed_nodes(job: sqlite3.Row) -> list[str]:
    """제출할 때 지정한 노드입니다. 지정하지 않은 작업은 빈 목록입니다."""
    return [name for name in job["nodes"].split(",") if name]


def job_view(job: sqlite3.Row, tasks: Sequence[sqlite3.Row]) -> dict:
    """작업 하나와 그 진행률입니다."""
    label = JOB_LABELS[job["state"]]
    runs = [task for task in tasks if task["kind"] == TaskKind.RUN]
    return {
        "id": job["id"],
        "name": job["name"],
        "owner": job["owner"],
        "work_dir": job["work_dir"],
        "out_dir": job["out_dir"],
        "state": job["state"],
        "label": label.text,
        "hpc_label": label.hpcpack,
        "message": job["message"],
        "priority": PRIORITY_NAMES[job["priority"]],
        "node_count": job["node_count"],
        "nodes": listed_nodes(job),
        "pieces": job["pieces"],
        "jobs": job["jobs_arg"],
        "merge": bool(job["merge"]),
        "uju_version": job["uju_version"],
        "axis": job["axis"],
        "build_dir": job["build_dir"],
        "runs_total": len(runs),
        "runs_done": sum(task["state"] == TaskState.FINISHED for task in runs),
        "percent": round(100 * sum(map(_done_share, runs)) / len(runs)) if runs else None,
        "notify": bool(job["notify"]),
        "created_at": job["created_at"],
        "started_at": job["started_at"],
        "ended_at": job["ended_at"],
    }


def _done_share(run: sqlite3.Row) -> float:
    """구간 하나에서 계산을 끝낸 비율입니다. 실행 중인 구간은 `uju run -j` 가 출력한 샤드 수로 정합니다."""
    if run["state"] == TaskState.FINISHED:
        return 1.0
    if run["state"] != TaskState.RUNNING or not run["progress"]:
        return 0.0
    done, total = map(int, run["progress"].split("/"))
    return done / total if total else 0.0


def task_view(task: sqlite3.Row, out_dir: str) -> dict:
    """태스크 하나입니다. `log` 는 출력 전체를 담은 파일의 경로이고 `log_tail` 은 그 끝부분입니다."""
    label = TASK_LABELS[task["state"]]
    return {
        "id": task["id"],
        "kind": task["kind"],
        "index": task["idx"],
        "slice": task_slice(task),
        "node": task["node"],
        "state": task["state"],
        "label": label.text,
        "hpc_label": label.hpcpack,
        "attempt": task["attempt"],
        "exit_code": task["exit_code"],
        "message": task["message"],
        "log": paths.task_log(out_dir, task["kind"], task["idx"]),
        "log_tail": task["log_tail"],
        "progress": task["progress"],
        "cancel_requested": bool(task["cancel_requested"]),
        "dispatched_at": task["dispatched_at"],
        "started_at": task["started_at"],
        "ended_at": task["ended_at"],
    }


def task_slice(task: sqlite3.Row) -> list[int] | None:
    """run 태스크가 계산하는 구간 `[시작, 끝]` 입니다. 다른 종류의 태스크는 `None` 입니다."""
    return None if task["slice_start"] is None else [task["slice_start"], task["slice_stop"]]


def audit_view(row: sqlite3.Row) -> dict:
    """감사 기록 하나입니다."""
    return {**row, "alert": bool(row["alert"])}
