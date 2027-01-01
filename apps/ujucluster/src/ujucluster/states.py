"""작업, 태스크, 노드의 상태 이름과 우선순위입니다.

상태 값은 DB 와 HTTP API 가 그대로 쓰는 영어 소문자 문자열입니다. 화면에 표시하는 이름은 :data:`JOB_LABELS`,
:data:`TASK_LABELS`, :data:`NODE_LABELS` 에 있습니다. HPC Pack 에 익숙한 사용자가 같은 상태를 같은 이름으로 찾게
HPC Pack 의 이름도 함께 둡니다.
"""

from __future__ import annotations

from enum import StrEnum
from typing import NamedTuple

from .errors import ClusterError


class JobState(StrEnum):
    """작업의 상태입니다."""

    QUEUED = "queued"
    RUNNING = "running"
    MERGING = "merging"
    FINISHED = "finished"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELING = "canceling"
    CANCELED = "canceled"
    CREDENTIAL_REQUIRED = "credential_required"


class TaskState(StrEnum):
    """태스크의 상태입니다. `dispatched` 는 에이전트에 보냈지만 아직 실행 보고를 받지 못한 상태입니다."""

    QUEUED = "queued"
    DISPATCHED = "dispatched"
    RUNNING = "running"
    FINISHED = "finished"
    FAILED = "failed"
    CANCELED = "canceled"


class TaskKind(StrEnum):
    """태스크 종류입니다. 에이전트는 이 넷만 실행합니다(README 「Security boundary」의 고정 템플릿)."""

    PLAN = "plan"
    RUN = "run"
    MERGE = "merge"
    RETRY = "retry"


class TaskError(StrEnum):
    """에이전트가 태스크를 시작하지 못했을 때 보고하는 오류 이름입니다.

    `logon_failed` 는 사용자 로그온 실패입니다. 조정자는 이 보고를 받으면 그 사용자의 자격 증명을 무효로 만듭니다.
    """

    LOGON_FAILED = "logon_failed"
    LAUNCH_FAILED = "launch_failed"
    INVALID_SPEC = "invalid_spec"


class NodeAdminState(StrEnum):
    """관리자가 정하는 노드 상태입니다. 화면에는 하트비트까지 반영한 :class:`NodeStatus` 를 표시합니다."""

    ONLINE = "online"
    DRAINING = "draining"
    OFFLINE = "offline"


class NodeStatus(StrEnum):
    """화면과 CLI 가 표시하는 노드 상태입니다."""

    PENDING = "pending"
    AVAILABLE = "available"
    BUSY = "busy"
    DRAINING = "draining"
    OFFLINE = "offline"
    UNREACHABLE = "unreachable"
    #: 에이전트의 ujucluster 버전이 조정자와 다릅니다. 이 노드에는 배정하지 않습니다.
    MISMATCH = "mismatch"
    #: HPC Pack 과 함께 쓰는 노드이고 지금은 HPC Pack 이 씁니다(`[hpcpack]`). 이 노드에는 배정하지 않습니다.
    HPCPACK = "hpcpack"
    #: HPC Pack 에 오프라인을 요청했고 HPC Pack 이 아직 노드를 비우는 중입니다. 오프라인이 되면 배정합니다.
    BORROWING = "borrowing"
    #: 빌린 노드를 HPC Pack 에 온라인으로 돌려놓는 중입니다. 돌려놓을 때까지 HPC Pack 에서 `Offline` 입니다.
    RETURNING = "returning"


class HpcLease(StrEnum):
    """HPC Pack 에서 빌린 노드의 상태입니다(`ujucluster.coordinator.sharing`). 빌리지 않은 노드는 기록이 없습니다."""

    #: HPC Pack 에 오프라인을 요청했습니다. HPC Pack 이 `Offline` 으로 바꿀 때까지 배정하지 않습니다.
    REQUESTED = "requested"
    #: HPC Pack 이 `Offline` 입니다. 이 상태에서만 배정합니다.
    HELD = "held"
    #: 받을 태스크가 없어 HPC Pack 에 온라인으로 돌려놓는 중입니다. 배정하지 않습니다.
    RETURNING = "returning"


#: 남은 태스크를 노드에 배정하는 작업 상태입니다.
JOB_ASSIGNABLE = frozenset({JobState.QUEUED, JobState.RUNNING, JobState.MERGING})

#: 작업이 더 진행하지 않는 상태입니다. 다시 실행(requeue, retry)은 이 상태에서만 허용합니다.
JOB_ENDED = frozenset({JobState.FINISHED, JobState.PARTIAL, JobState.FAILED, JobState.CANCELED})

#: 태스크가 노드를 쓰고 있는 상태입니다. 노드는 이 상태의 태스크가 없을 때만 새 태스크를 받습니다.
TASK_ACTIVE = frozenset({TaskState.DISPATCHED, TaskState.RUNNING})

#: 태스크가 더 진행하지 않는 상태입니다.
TASK_ENDED = frozenset({TaskState.FINISHED, TaskState.FAILED, TaskState.CANCELED})


class Label(NamedTuple):
    """상태의 표시 이름입니다. 웹 화면의 한국어 이름은 화면 사전에 있습니다."""

    #: CLI 와 API 응답의 `label` 입니다.
    text: str
    #: 같은 상태를 부르는 HPC Pack 의 이름입니다(API 응답의 `hpc_label`).
    hpcpack: str


JOB_LABELS = {
    JobState.QUEUED: Label("Queued", "Queued"),
    JobState.RUNNING: Label("Running", "Running"),
    JobState.MERGING: Label("Merging", "Running"),
    JobState.FINISHED: Label("Finished", "Finished"),
    JobState.PARTIAL: Label("Finished (some policies failed)", "Finished"),
    JobState.FAILED: Label("Failed", "Failed"),
    JobState.CANCELING: Label("Canceling", "Canceling"),
    JobState.CANCELED: Label("Canceled", "Canceled"),
    JobState.CREDENTIAL_REQUIRED: Label("Credential required", "Queued"),
}

TASK_LABELS = {
    TaskState.QUEUED: Label("Queued", "Queued"),
    TaskState.DISPATCHED: Label("Assigned", "Dispatching"),
    TaskState.RUNNING: Label("Running", "Running"),
    TaskState.FINISHED: Label("Finished", "Finished"),
    TaskState.FAILED: Label("Failed", "Failed"),
    TaskState.CANCELED: Label("Canceled", "Canceled"),
}

NODE_LABELS = {
    NodeStatus.PENDING: Label("Awaiting approval", "Unapproved"),
    NodeStatus.AVAILABLE: Label("Available", "Online"),
    NodeStatus.BUSY: Label("Running", "Online"),
    NodeStatus.DRAINING: Label("Draining", "Draining"),
    NodeStatus.OFFLINE: Label("Offline", "Offline"),
    NodeStatus.UNREACHABLE: Label("Disconnected", "Unreachable"),
    NodeStatus.MISMATCH: Label("Version mismatch", "Offline"),
    NodeStatus.HPCPACK: Label("HPC Pack", "Offline"),
    NodeStatus.BORROWING: Label("Borrowing", "Draining"),
    NodeStatus.RETURNING: Label("Returning", "Offline"),
}

#: HPC Pack 과 같은 다섯 단계 우선순위입니다. DB 에는 이 순서의 번호를 적고, 번호가 큰 작업부터 배정합니다.
PRIORITY_NAMES = ("Lowest", "BelowNormal", "Normal", "AboveNormal", "Highest")


def parse_priority(name: str) -> int:
    """우선순위 이름을 번호로 바꿉니다. 대소문자는 가리지 않습니다."""
    for number, known in enumerate(PRIORITY_NAMES):
        if name.strip().casefold() == known.casefold():
            return number
    raise ClusterError(f"Unknown priority: {name} (allowed: {', '.join(PRIORITY_NAMES)})")
