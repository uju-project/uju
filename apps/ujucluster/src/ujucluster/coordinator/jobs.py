"""작업의 제출, 조회, 취소, 다시 실행입니다."""

from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace

from uju.run.manifest import EXIT_PARTIAL

from .. import paths
from ..errors import ClusterError, ConflictError
from ..states import JOB_ENDED, PRIORITY_NAMES, JobState, TaskKind, TaskState, parse_priority
from .credentials import first_state, is_valid
from .placement import approved_nodes, candidates
from .policy import Policy, account_key
from .progress import IS_ACTIVE, add_task, advance, find_job, merge_problem
from .store import Store, Transaction, one_of
from .views import job_label, job_view, listed_nodes, task_view


@dataclass(frozen=True)
class JobSpec:
    """제출 요청 하나입니다. 무엇을 계산할지는 작업 폴더의 `uju.toml` 이 정하고, 여기에는 배정하는 방법만 있습니다."""

    work_dir: str
    #: 비우면 `<작업 폴더>\\out` 입니다.
    out_dir: str = ""
    #: 비우면 작업 폴더의 이름입니다.
    name: str = ""
    #: 동시에 쓸 노드 수입니다. 0 이면 `nodes` 의 노드를 모두 씁니다.
    node_count: int = 0
    #: 쓸 노드의 이름입니다. 비우면 아무 노드나 씁니다.
    nodes: list[str] = field(default_factory=list)
    #: 나눌 구간 수입니다. 0 이면 `node_count` 와 같습니다.
    pieces: int = 0
    #: 노드 안의 병렬 수(`uju run -j`)입니다. 0 이면 노드의 코어 수에 맞춥니다.
    jobs: int = 0
    merge: bool = True
    #: 비어 있지 않은 산출물 폴더를 덮어씁니다.
    force: bool = False
    priority: str = "normal"
    #: 계산할 uju 버전입니다. 비우면 구간을 나눈 노드의 버전으로 정합니다.
    uju_version: str = ""
    #: 작업이 끝나면 소유자에게 메일을 보냅니다(HPC Pack 의 Notify on completion).
    notify: bool = False


class Jobs:
    """사용자가 작업을 제출하고 다룹니다. 작업을 바꾸는 요청은 소유자와 관리자만 할 수 있습니다."""

    def __init__(self, store: Store, policy: Policy) -> None:
        self._store = store
        self._policy = policy

    # ---- 조회 ------------------------------------------------------------------------------------

    def get(self, job_id: int) -> dict:
        """작업 하나와 그 태스크 전부입니다."""
        with self._store.tx() as tx:
            job = find_job(tx, job_id)
            tasks = tx.all("SELECT * FROM tasks WHERE job_id = ? ORDER BY id", (job_id,))
        return {**job_view(job, tasks), "tasks": [task_view(task, job["out_dir"]) for task in tasks]}

    def recent(self, *, owner: str = "", states: Iterable[str] = (), limit: int = 200) -> list[dict]:
        """작업을 최근 것부터 반환합니다. `owner` 와 `states` 를 주면 그 사람과 그 상태의 작업만입니다."""
        with self._store.tx() as tx:
            jobs = tx.all(
                "SELECT * FROM jobs WHERE :owner IN ('', owner) "
                "AND (:states = '[]' OR state IN (SELECT value FROM json_each(:states))) ORDER BY id DESC LIMIT :limit",
                {"owner": account_key(owner), "states": json.dumps(list(states)), "limit": limit},
            )
            tasks = tx.all(
                "SELECT job_id, kind, state, progress FROM tasks WHERE job_id IN (SELECT value FROM json_each(?))",
                (json.dumps([job["id"] for job in jobs]),),
            )
        by_job = defaultdict(list)
        for task in tasks:
            by_job[task["job_id"]].append(task)
        return [job_view(job, by_job[job["id"]]) for job in jobs]

    # ---- 제출 ------------------------------------------------------------------------------------

    def submit(self, account: str, spec: JobSpec) -> dict:
        """작업 하나를 대기열에 넣고 그 작업을 반환합니다."""
        owner = account_key(account)
        spec = _completed(spec, self._policy)
        with self._store.tx() as tx:
            missing, approved = _missing_nodes(tx, spec.nodes)
            if missing:
                raise ClusterError(
                    f"The given nodes {missing} do not exist or are not approved (approved nodes: {approved}).\n"
                    "  → Check the node names with `ujucluster nodes`."
                )
            _require_free_out_dir(
                tx, spec.out_dir, hint="Submit after that job ends, or submit with another output folder (--out)."
            )
            state, message = first_state(tx, owner)
            job_id = tx.insert(
                "jobs",
                name=spec.name,
                owner=owner,
                work_dir=spec.work_dir,
                out_dir=spec.out_dir,
                pieces=spec.pieces,
                node_count=spec.node_count,
                nodes=",".join(spec.nodes),
                jobs_arg=spec.jobs,
                merge=spec.merge,
                force=spec.force,
                notify=spec.notify,
                priority=parse_priority(spec.priority),
                uju_version=spec.uju_version,
                state=state,
                message=message,
                created_at=tx.now,
            )
            add_task(tx, job_id, TaskKind.PLAN)
            tx.audit("job_submit", actor=owner, owner=owner, job_id=job_id, detail=spec.work_dir)
        return self.get(job_id)

    def resubmit(self, account: str, job_id: int, *, out_dir: str = "", force: bool = False) -> dict:
        """같은 설정으로 새 작업을 제출합니다. 새 작업의 소유자는 요청한 사람이고, uju 버전은 새로 정합니다."""
        with self._store.tx() as tx:
            job = find_job(tx, job_id)
            missing, approved = _missing_nodes(tx, listed_nodes(job))
        out_dir = out_dir or job["out_dir"]
        if missing:
            # 이 명령으로는 노드 목록을 바꿀 수 없으므로, 다른 노드로 제출하는 명령을 안내합니다.
            options = "" if out_dir == paths.default_out_dir(job["work_dir"]) else f" --out {out_dir}"
            options += " --force" if force else ""
            raise ClusterError(
                f"The nodes {missing} given for job {job_id} do not exist or are not approved "
                f"(approved nodes: {approved}). resubmit uses the node list of the original job as is.\n"
                f"  → Submit with approved nodes: `ujucluster submit {job['work_dir']} --nodes NAME[,NAME]{options}`."
            )
        return self.submit(
            account,
            JobSpec(
                work_dir=job["work_dir"],
                out_dir=out_dir,
                name=job["name"],
                node_count=job["node_count"],
                nodes=listed_nodes(job),
                pieces=job["pieces"],
                jobs=job["jobs_arg"],
                merge=bool(job["merge"]),
                force=force,
                priority=PRIORITY_NAMES[job["priority"]],
                notify=bool(job["notify"]) and self._policy.notify,
            ),
        )

    # ---- 진행 중인 작업 --------------------------------------------------------------------------

    def cancel(self, account: str, job_id: int) -> dict:
        """작업을 취소합니다. 대기 태스크는 바로 취소하고, 실행 중인 태스크는 에이전트에 종료를 요청합니다."""
        actor = account_key(account)
        with self._store.tx() as tx:
            job = self._owned_job(tx, account, job_id)
            if job["state"] in JOB_ENDED:
                raise ConflictError(f"Job {job_id} has already ended ({job_label(job)}).")
            tx.execute(
                "UPDATE tasks SET state = ?, ended_at = ? WHERE job_id = ? AND state = ?",
                (TaskState.CANCELED, tx.now, job_id, TaskState.QUEUED),
            )
            tx.execute(f"UPDATE tasks SET cancel_requested = 1 WHERE job_id = ? AND {IS_ACTIVE}", (job_id,))
            tx.update("jobs", job_id, state=JobState.CANCELING, message=f"Canceled by {actor}.")
            tx.audit("job_cancel", actor=actor, owner=job["owner"], job_id=job_id)
            advance(tx, job_id)
        return self.get(job_id)

    def set_priority(self, account: str, job_id: int, priority: str) -> dict:
        """우선순위를 바꿉니다. 아직 배정하지 않은 태스크부터 적용되고, 실행 중인 태스크는 그대로 실행합니다."""
        value = parse_priority(priority)
        with self._store.tx() as tx:
            job = self._owned_job(tx, account, job_id)
            if job["state"] in JOB_ENDED:
                raise ConflictError(
                    f"Job {job_id} has already ended ({job_label(job)}). The priority can be changed only for "
                    "unfinished jobs."
                )
            if value != job["priority"]:
                tx.update("jobs", job_id, priority=value)
                tx.audit(
                    "job_priority",
                    actor=account_key(account),
                    owner=job["owner"],
                    job_id=job_id,
                    detail=f"{PRIORITY_NAMES[job['priority']]} → {PRIORITY_NAMES[value]}",
                )
        return self.get(job_id)

    # ---- 끝난 작업 -------------------------------------------------------------------------------

    def requeue(self, account: str, job_id: int) -> dict:
        """실패하거나 취소된 작업에서 끝내지 못한 태스크만 다시 실행합니다."""
        with self._store.tx() as tx:
            job = self._owned_job(tx, account, job_id)
            if job["state"] not in (JobState.FAILED, JobState.CANCELED):
                raise ConflictError(
                    f"Job {job_id} is in state {job_label(job)}. Only failed or canceled jobs can be run again."
                )
            _require_resumable(tx, job, hint="Run it again after that job ends.")
            if job["merge"] and job["axis"] and (problem := merge_problem(tx, job_id)):
                raise ConflictError(problem)
            unfinished = tx.all(
                "SELECT id, kind FROM tasks WHERE job_id = ? AND state IN (?, ?)",
                (job_id, TaskState.FAILED, TaskState.CANCELED),
            )
            for task in unfinished:
                tx.update(
                    "tasks",
                    task["id"],
                    state=TaskState.QUEUED,
                    node="",
                    auto_retries=0,
                    cancel_requested=0,
                    exit_code=None,
                    message="",
                    dispatched_at=None,
                    started_at=None,
                    ended_at=None,
                )
            if any(task["kind"] == TaskKind.RUN for task in unfinished):
                # 구간을 다시 계산하면 병합도 새로 합니다.
                tx.execute("DELETE FROM tasks WHERE job_id = ? AND kind = ?", (job_id, TaskKind.MERGE))
            _reopen(tx, job, JobState.QUEUED)
            tx.audit("job_requeue", actor=account_key(account), owner=job["owner"], job_id=job_id)
            advance(tx, job_id)
        return self.get(job_id)

    def retry(self, account: str, job_id: int) -> dict:
        """일부 계약이 실패한 작업에서 그 계약만 `uju retry` 로 다시 계산합니다.

        병합한 작업은 합친 산출물 하나를 고칩니다. 실패한 계약의 목록이 그 산출물에 있으므로 구간을 다시 합치지
        않습니다. 병합하지 않은 작업은 실패한 계약이 있는 구간마다 태스크 하나입니다.
        """
        with self._store.tx() as tx:
            job = self._owned_job(tx, account, job_id)
            if job["state"] != JobState.PARTIAL:
                raise ConflictError(
                    f"Job {job_id} is in state {job_label(job)}. Failed policies can be recomputed only for a job in "
                    "which some policies failed."
                )
            _require_resumable(tx, job, hint="Recompute after that job ends.")
            tx.execute("DELETE FROM tasks WHERE job_id = ? AND kind = ?", (job_id, TaskKind.RETRY))
            if job["merge"]:
                add_task(tx, job_id, TaskKind.RETRY, target="merged")
            else:
                partial_runs = tx.all(
                    "SELECT idx FROM tasks WHERE job_id = ? AND kind = ? AND exit_code = ? ORDER BY idx",
                    (job_id, TaskKind.RUN, EXIT_PARTIAL),
                )
                for run in partial_runs:
                    add_task(tx, job_id, TaskKind.RETRY, run["idx"], target="part")
            _reopen(tx, job, JobState.RUNNING)
            tx.audit("job_retry", actor=account_key(account), owner=job["owner"], job_id=job_id)
        return self.get(job_id)

    def _owned_job(self, tx: Transaction, account: str, job_id: int) -> sqlite3.Row:
        """요청한 사람이 바꿀 수 있는 작업의 행입니다."""
        job = find_job(tx, job_id)
        self._policy.require_owner(account, job)
        return job


def _completed(spec: JobSpec, policy: Policy) -> JobSpec:
    """제출 요청의 값을 검사하고 생략한 값을 채웁니다."""
    work_dir = spec.work_dir.strip()
    if not work_dir:
        raise ClusterError("The work folder is empty.\n  → Give the path of the shared folder that holds uju.toml.")
    if not paths.is_absolute(work_dir):
        raise ClusterError(f"The work folder must be an absolute path: {work_dir}")
    if policy.require_unc and not paths.is_unc(work_dir):
        raise ClusterError(
            f"The work folder must be a UNC path (\\\\server\\share\\…): {work_dir}\n"
            "  → Nodes are other machines and cannot read drive letters or local paths."
        )
    out_dir = spec.out_dir.strip() or paths.default_out_dir(work_dir)
    if policy.require_unc and not paths.is_unc(out_dir):
        raise ClusterError(f"The output folder must be a UNC path: {out_dir}")
    nodes = sorted({name.strip().upper() for name in spec.nodes if name.strip()})
    node_count = spec.node_count or len(nodes)
    if node_count < 1:
        raise ClusterError(
            "Choose the nodes to use.\n  → Give either the number of nodes (--node-count) or the node list (--nodes)."
        )
    if nodes and node_count > len(nodes):
        raise ClusterError(
            f"The number of nodes ({node_count}) is larger than the given node list ({len(nodes)} nodes)."
        )
    pieces = spec.pieces or node_count
    if pieces < 1:
        raise ClusterError(f"The number of pieces must be 1 or above: {pieces}")
    if spec.jobs < 0:
        raise ClusterError(f"The -j value must be 0 (auto) or above: {spec.jobs}")
    if spec.notify and not policy.notify:
        raise ClusterError(
            "This coordinator has no mail settings and cannot send a completion notice.\n  → Ask an admin to set "
            "[coordinator] smtp_host."
        )
    return replace(
        spec,
        work_dir=work_dir,
        out_dir=out_dir,
        name=spec.name.strip() or paths.folder_name(work_dir),
        nodes=nodes,
        node_count=node_count,
        pieces=pieces,
        uju_version=spec.uju_version.strip(),
    )


def _missing_nodes(tx: Transaction, names: list[str]) -> tuple[str, str]:
    """`names` 가운데 등록되지 않았거나 승인되지 않은 노드와, 승인된 노드 전부입니다. 메시지에 쓸 문자열입니다."""
    approved = approved_nodes(tx)
    return ", ".join(name for name in names if name not in approved), ", ".join(approved) or "none"


def _require_free_out_dir(tx: Transaction, out_dir: str, *, hint: str) -> None:
    """끝나지 않은 다른 작업이 쓰는 산출물 폴더를 거절합니다.

    두 작업이 한 폴더에 쓰면 구간 결과가 섞이고, 덮어쓰는 제출(`force`)은 실행 중인 작업의 결과를 지웁니다.
    """
    for job in tx.all(f"SELECT id, state, out_dir FROM jobs WHERE NOT {one_of('state', JOB_ENDED)} ORDER BY id"):
        if paths.is_same_folder(job["out_dir"], out_dir):
            raise ConflictError(
                f"The output folder is in use by unfinished job {job['id']} ({job_label(job)}): {job['out_dir']}\n"
                f"  → {hint}"
            )


def _require_resumable(tx: Transaction, job: sqlite3.Row, *, hint: str) -> None:
    """끝난 작업을 이어서 계산해도 되는지 확인합니다. 결과가 섞이거나 배정할 수 없으면 거절합니다."""
    job_id, pin = job["id"], job["uju_version"]
    if pin and not candidates(tx, job):
        # 다른 버전으로 이어서 계산하면 한 작업의 구간들이 서로 다른 코드의 값이 됩니다.
        raise ConflictError(
            f"Job {job_id} is pinned to uju {pin}, but no approved node reports that version.\n"
            f"  → Deploy uju {pin} to the nodes again, or compute from the start on the current version with "
            f"`ujucluster resubmit {job_id} --force`."
        )
    _require_free_out_dir(tx, job["out_dir"], hint=hint)
    # 뒤에 제출한 작업이 구간을 나눴으면 산출물 폴더의 빌드와 구간 결과는 그 작업의 것입니다.
    later_jobs = tx.all("SELECT id, out_dir FROM jobs WHERE id > ? AND axis != '' ORDER BY id DESC", (job_id,))
    for later in later_jobs:
        if paths.is_same_folder(later["out_dir"], job["out_dir"]):
            raise ConflictError(
                f"The output folder of job {job_id} was written again by job {later['id']}, submitted after it: "
                f"{job['out_dir']}\n"
                "  → Continuing would mix the results of the two jobs. Compute from the start with "
                f"`ujucluster resubmit {job_id} --force`."
            )


def _reopen(tx: Transaction, job: sqlite3.Row, state: JobState) -> None:
    """끝난 작업을 다시 배정합니다. 쓸 수 있는 자격 증명이 없으면 등록할 때까지 기다립니다."""
    if not is_valid(tx, job["owner"]):
        state = JobState.CREDENTIAL_REQUIRED
    tx.update("jobs", job["id"], state=state, message="", ended_at=None)
