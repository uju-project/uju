"""테스트가 쓰는 조정자와 가짜 노드입니다. 노드 대신 하트비트를 직접 보내 태스크를 받고 끝냅니다."""

from __future__ import annotations

import base64
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from ujucluster import __version__
from ujucluster.agent.keys import FileKey
from ujucluster.coordinator.jobs import JobSpec
from ujucluster.coordinator.policy import Policy
from ujucluster.coordinator.service import Coordinator
from ujucluster.coordinator.store import Store

ALICE = "CORP\\alice"
BOB = "corp\\bob"
ADMIN = "corp\\admin"


class Clock:
    """테스트가 직접 움직이는 시계입니다."""

    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class Cluster:
    """메모리 DB 를 쓰는 조정자 하나와 파일 키를 가진 가짜 노드들입니다."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.clock = Clock()
        self.store = Store(":memory:", clock=self.clock)
        self.coordinator = Coordinator(self.store, Policy(require_unc=False, admins=frozenset({ADMIN})))
        self.keys: dict[str, FileKey] = {}

    def configure(self, **changes: object) -> None:
        """같은 DB 를 쓰면서 설정만 바꾼 조정자로 다시 시작합니다."""
        self.coordinator = Coordinator(self.store, replace(self.coordinator.policy, **changes))

    # ---- 노드 ------------------------------------------------------------------------------------

    def enroll(self, name: str) -> FileKey:
        """노드가 새 키로 등록을 요청합니다."""
        key = FileKey(self.tmp_path / f"{name}-{len(list(self.tmp_path.iterdir()))}.pem")
        self.keys[name] = key
        self.coordinator.nodes.enroll(name, public_key=key.public_key_pem(), key_storage=key.storage)
        return key

    def add_node(
        self, name: str, *, approve: bool = True, uju_version: str = "0.40.0", agent_version: str = __version__
    ) -> FileKey:
        """노드를 등록하고 승인합니다."""
        key = self.enroll(name)
        self.beat(name, facts={"uju_version": uju_version, "cores": 32, "agent_version": agent_version})
        if approve:
            self.coordinator.nodes.approve(ADMIN, name)
        return key

    def status(self, name: str) -> str:
        """`ujucluster nodes` 에 나오는 노드의 상태입니다."""
        return next(node["status"] for node in self.coordinator.nodes.all() if node["name"] == name)

    def beat(
        self,
        node: str,
        *tasks: dict,
        facts: dict | None = None,
        decrypts: Sequence[dict] = (),
        rewraps: Sequence[dict] = (),
    ) -> dict:
        """하트비트 하나를 보내고 응답을 반환합니다. `tasks` 는 :func:`running` 과 :func:`exited` 로 만듭니다."""
        report = {"facts": facts or {}, "tasks": list(tasks), "decrypts": list(decrypts), "rewraps": list(rewraps)}
        return self.coordinator.agents.heartbeat(node, report)

    def assigned(self, node: str, *tasks: dict) -> dict | None:
        """하트비트 하나를 보내고 새로 배정받은 태스크를 반환합니다. 없으면 `None` 입니다."""
        started = self.beat(node, *tasks)["start"]
        return started[0] if started else None

    def password_of(self, node: str, spec: dict) -> str:
        """배정받은 태스크의 자격 증명을 노드 키로 복호화합니다."""
        return self.keys[node].decrypt(base64.b64decode(spec["credential"])).decode("utf-8")

    # ---- 작업 ------------------------------------------------------------------------------------

    def submit(self, account: str = ALICE, *, work_dir: str = "/share/work/202602", **options: object) -> dict:
        """작업 하나를 제출합니다. 노드를 정하지 않으면 한 대를 씁니다."""
        if not options.keys() & {"node_count", "nodes"}:
            options["node_count"] = 1
        return self.coordinator.jobs.submit(account, JobSpec(work_dir=work_dir, **options))

    def job(self, job_id: int) -> dict:
        """작업 하나와 그 태스크입니다."""
        return self.coordinator.jobs.get(job_id)

    def split(self, node: str, *slices: Sequence[int]) -> dict:
        """`node` 에서 `plan` 을 끝내 구간을 나누고, 그 노드가 이어서 받은 `run` 을 반환합니다."""
        plan = self.assigned(node)
        assert plan["kind"] == "plan"
        return self.assigned(node, exited(plan, result=plan_result(*slices)))


def running(spec: dict, **extra: object) -> dict:
    """태스크가 실행 중이라는 보고입니다."""
    return {"id": spec["task_id"], "attempt": spec["attempt"], "state": "running", **extra}


def exited(spec: dict, exit_code: int = 0, **extra: object) -> dict:
    """태스크가 끝났다는 보고입니다."""
    return {"id": spec["task_id"], "attempt": spec["attempt"], "state": "exited", "exit_code": exit_code, **extra}


def plan_result(*slices: Sequence[int], **changes: object) -> dict:
    """구간을 `slices` 로 나눈 `plan` 의 결과입니다. 계산하는 구간은 `slices` 전체입니다."""
    return {
        "axis": "policies",
        "slices": [list(span) for span in slices],
        "policies": [slices[0][0], slices[-1][1]],
        "scenarios": [0, 1],
        "build_dir": "/share/work/202602/out/build/0123456789abcdef",
        **changes,
    }
