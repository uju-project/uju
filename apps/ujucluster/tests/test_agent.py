"""에이전트가 하트비트의 응답대로 태스크를 시작하고, 종료하고, 결과를 보고하는지 확인합니다.

조정자와 프로세스는 가짜입니다. 실제 조정자와 실제 프로세스는 `test_agent_e2e.py` 가 씁니다.
"""

from __future__ import annotations

import base64
from pathlib import Path

import pytest

from ujucluster.agent.keys import FileKey
from ujucluster.agent.launcher import LogonError
from ujucluster.agent.node import MAX_DELAY, Agent
from ujucluster.crypto import encrypt_for
from ujucluster.errors import ClusterError, NotFoundError
from ujucluster.settings import AgentSettings
from ujucluster.states import TaskError


class FakeCoordinator:
    """`answer` 로 정한 응답을 다음 하트비트에 한 번 돌려줍니다. 받은 보고는 `reports` 에 모읍니다."""

    def __init__(self) -> None:
        self.reports: list[dict] = []
        self.enrolled = 0
        self.failure: Exception | None = None
        self._response: dict = {}

    def answer(self, **response: list) -> None:
        self._response = response

    def post(self, path: str, body: dict) -> dict:
        if path.endswith("/enroll"):
            self.enrolled += 1
            return {}
        if self.failure is not None:
            raise self.failure
        self.reports.append(body)
        response, self._response = self._response, {}
        return {"start": [], "cancel": [], "stale": [], "rewrap": [], **response}

    @property
    def tasks(self) -> list[dict]:
        """마지막 하트비트가 보고한 태스크입니다."""
        return self.reports[-1]["tasks"]


class FakeProcess:
    """`code` 를 정하면 끝나는 프로세스입니다."""

    def __init__(self) -> None:
        self.output: list[str] = []
        self.code: int | None = None
        self.killed = False
        self.abandoned = False
        self._broken = False

    def break_handle(self) -> None:
        """핸들을 쓸 수 없게 합니다(Windows 오류 6). 상태를 확인하거나 종료하는 요청이 실패합니다."""
        self._broken = True

    def _use_handle(self) -> None:
        if self._broken:
            raise OSError(6, "The handle is invalid")

    def lines(self) -> list[str]:
        return self.output

    def wait_output(self, timeout: float) -> None:
        pass

    def poll(self) -> int | None:
        self._use_handle()
        return self.code

    def kill(self) -> None:
        self.killed = True
        self._use_handle()

    def abandon(self) -> None:
        self.abandoned = True


class FakeLauncher:
    """시작한 프로세스와 받은 인자를 모읍니다. `failure` 를 정하면 시작하지 못합니다."""

    def __init__(self) -> None:
        self.started: list[dict] = []
        self.processes: list[FakeProcess] = []
        self.failure: Exception | None = None

    def start(self, argv: list[str], *, account: str, password: str, local_log: Path) -> FakeProcess:
        if self.failure is not None:
            raise self.failure
        self.started.append({"argv": argv, "account": account, "password": password, "local_log": local_log})
        self.processes.append(FakeProcess())
        return self.processes[-1]


@pytest.fixture
def coordinator() -> FakeCoordinator:
    return FakeCoordinator()


@pytest.fixture
def launcher() -> FakeLauncher:
    return FakeLauncher()


@pytest.fixture
def agent(tmp_path: Path, coordinator: FakeCoordinator, launcher: FakeLauncher) -> Agent:
    settings = AgentSettings(node="NODE01", uju_exe="missing-uju", state_dir=str(tmp_path / "state"))
    return Agent(settings, coordinator, FileKey(tmp_path / "node.pem"), launcher, require_unc=False)


def spec(agent: Agent, task_id: int = 7, attempt: int = 1, password: str = "pw", **changes: object) -> dict:
    """합친 산출물을 다시 계산하는 태스크의 명세입니다."""
    sealed = encrypt_for(agent.key.public_key_pem(), password.encode("utf-8"))
    return {
        "task_id": task_id,
        "job_id": 3,
        "attempt": attempt,
        "kind": "retry",
        "index": 0,
        "owner": "CORP\\alice",
        "work_dir": "/work",
        "out_dir": "/work/out",
        "retry_target": "merged",
        "credential": base64.b64encode(sealed).decode("ascii"),
        **changes,
    }


def start(agent: Agent, coordinator: FakeCoordinator, *specs: dict) -> None:
    coordinator.answer(start=list(specs))
    agent.step()


# =============================================================================
# 시작하고 보고하기
# =============================================================================


def test_a_task_runs_as_its_owner_and_reports_until_it_ends(
    agent: Agent, coordinator: FakeCoordinator, launcher: FakeLauncher, tmp_path: Path
) -> None:
    start(agent, coordinator, spec(agent))
    [started] = launcher.started
    assert (started["account"], started["password"]) == ("CORP\\alice", "pw")
    assert started["argv"][-4:] == ["-C", "/work", "retry", "/work/out"]
    assert started["local_log"] == tmp_path / "state" / "logs" / "job-3" / "task-7.log"

    [process] = launcher.processes
    process.output = ["Parallel run: 8 workers\n", "  progress: 3/24 shards done\n", "  progress: 5/24 shards done\n"]
    agent.step()
    assert coordinator.tasks == [
        {"id": 7, "attempt": 1, "state": "running", "log_tail": "".join(process.output), "progress": [5, 24]}
    ]
    assert coordinator.reports[-1]["decrypts"] == [{"task_id": 7, "attempt": 1}]

    process.output, process.code = ['UJUCLUSTER-RESULT {"axis": "policies"}\n', "done\n"], 0
    agent.step()
    assert coordinator.tasks == [
        {
            "id": 7,
            "attempt": 1,
            "state": "exited",
            "exit_code": 0,
            "error": "",
            "message": "",
            "result": {"axis": "policies"},
            "log_tail": "".join(process.output),
        }
    ]
    agent.step()
    assert coordinator.tasks == [] and coordinator.reports[-1]["decrypts"] == []


def test_a_report_the_coordinator_did_not_get_is_sent_again(
    agent: Agent, coordinator: FakeCoordinator, launcher: FakeLauncher
) -> None:
    start(agent, coordinator, spec(agent))
    launcher.processes[0].code = 0
    coordinator.failure = ClusterError("Cannot connect to the coordinator")
    with pytest.raises(ClusterError):
        agent.step()
    coordinator.failure = None
    agent.step()
    assert [task["state"] for task in coordinator.tasks] == ["exited"]
    assert coordinator.reports[-1]["decrypts"] == [{"task_id": 7, "attempt": 1}]


@pytest.mark.parametrize("line", ["UJUCLUSTER-RESULT {broken\n", "no result\n"])
def test_an_unreadable_result_is_reported_as_none(
    agent: Agent, coordinator: FakeCoordinator, launcher: FakeLauncher, line: str
) -> None:
    start(agent, coordinator, spec(agent))
    launcher.processes[0].output, launcher.processes[0].code = [line], 0
    agent.step()
    assert coordinator.tasks[0]["result"] is None


# =============================================================================
# 종료하기
# =============================================================================


def test_a_canceled_task_is_reported_when_it_ends(
    agent: Agent, coordinator: FakeCoordinator, launcher: FakeLauncher
) -> None:
    start(agent, coordinator, spec(agent))
    coordinator.answer(cancel=[7, 99])
    agent.step()
    [process] = launcher.processes
    assert process.killed
    process.code = 1
    agent.step()
    assert [(task["id"], task["state"], task["exit_code"]) for task in coordinator.tasks] == [(7, "exited", 1)]


def test_a_replaced_attempt_ends_and_is_not_reported(
    agent: Agent, coordinator: FakeCoordinator, launcher: FakeLauncher
) -> None:
    start(agent, coordinator, spec(agent))
    coordinator.answer(stale=[{"id": 7, "attempt": 1}, {"id": 8, "attempt": 1}])
    agent.step()
    assert launcher.processes[0].killed
    agent.step()
    assert coordinator.tasks == []


def test_a_new_attempt_starts_after_the_earlier_one_is_terminated(
    agent: Agent, coordinator: FakeCoordinator, launcher: FakeLauncher
) -> None:
    """두 시도가 같은 산출물 폴더에 함께 쓰면 안 됩니다."""
    start(agent, coordinator, spec(agent, attempt=1))
    start(agent, coordinator, spec(agent, attempt=2))
    first, second = launcher.processes
    assert first.killed and not second.killed
    # 이미 바뀐 시도를 종료하라는 응답은 새 시도를 종료하지 않습니다.
    coordinator.answer(stale=[{"id": 7, "attempt": 1}])
    agent.step()
    assert not second.killed
    assert [task["attempt"] for task in coordinator.tasks] == [2]


def test_the_agent_ends_its_tasks_when_it_ends(
    agent: Agent, coordinator: FakeCoordinator, launcher: FakeLauncher
) -> None:
    start(agent, coordinator, spec(agent, task_id=1), spec(agent, task_id=2))
    launcher.processes[0].break_handle()
    agent.kill_all()
    assert [process.killed for process in launcher.processes] == [True, True]


# =============================================================================
# 태스크 하나의 실패는 그 태스크에만 영향을 줍니다
# =============================================================================


def test_a_task_with_a_broken_handle_fails_alone(
    agent: Agent, coordinator: FakeCoordinator, launcher: FakeLauncher
) -> None:
    start(agent, coordinator, spec(agent, task_id=1), spec(agent, task_id=2))
    launcher.processes[0].break_handle()
    agent.step()
    broken, running = coordinator.tasks
    assert (broken["state"], broken["error"]) == ("exited", TaskError.LAUNCH_FAILED)
    assert "The handle is invalid" in broken["message"]
    assert running["state"] == "running"
    assert launcher.processes[0].killed and launcher.processes[0].abandoned


@pytest.mark.parametrize(
    ("failure", "error"),
    [
        (LogonError("wrong password", credential_problem=True), TaskError.LOGON_FAILED),
        (LogonError("no right on this node", credential_problem=False), TaskError.LAUNCH_FAILED),
        (RuntimeError("pywin32 error"), TaskError.LAUNCH_FAILED),
    ],
)
def test_a_task_that_cannot_start_fails_with_the_reason(
    agent: Agent, coordinator: FakeCoordinator, launcher: FakeLauncher, failure: Exception, error: TaskError
) -> None:
    launcher.failure = failure
    start(agent, coordinator, spec(agent))
    agent.step()
    [task] = coordinator.tasks
    assert (task["state"], task["exit_code"], task["error"]) == ("exited", None, error)
    assert str(failure) in task["message"]


def test_a_spec_outside_the_templates_is_not_decrypted(
    agent: Agent, coordinator: FakeCoordinator, launcher: FakeLauncher
) -> None:
    start(agent, coordinator, spec(agent, kind="shell"))
    agent.step()
    assert coordinator.tasks[0]["error"] == TaskError.INVALID_SPEC
    assert coordinator.reports[-1]["decrypts"] == [] and launcher.started == []


def test_a_spec_with_a_missing_value_fails_alone(agent: Agent, coordinator: FakeCoordinator) -> None:
    """실패하지 않고 예외를 올리면 다음 하트비트부터 다른 태스크도 보고하지 못합니다."""
    incomplete = spec(agent, task_id=1)
    del incomplete["credential"]
    start(agent, coordinator, incomplete, spec(agent, task_id=2))
    agent.step()
    failed, running = coordinator.tasks
    assert (failed["error"], running["state"]) == (TaskError.LAUNCH_FAILED, "running")


def test_a_credential_for_another_key_fails_the_task(
    agent: Agent, coordinator: FakeCoordinator, launcher: FakeLauncher, tmp_path: Path
) -> None:
    earlier = spec(agent)
    agent.key = FileKey(tmp_path / "new.pem")
    start(agent, coordinator, earlier)
    agent.step()
    assert coordinator.tasks[0]["error"] == TaskError.LAUNCH_FAILED
    assert "Cannot decrypt the credential with this node's key" in coordinator.tasks[0]["message"]
    assert coordinator.reports[-1]["decrypts"] == [] and launcher.started == []


# =============================================================================
# 자격 증명을 다시 암호화하기
# =============================================================================


def test_a_credential_is_encrypted_again_for_another_node(
    agent: Agent, coordinator: FakeCoordinator, tmp_path: Path
) -> None:
    target = FileKey(tmp_path / "target.pem")
    request = {
        "owner": "corp\\alice",
        "target_node": "NODE02",
        "target_public_key": target.public_key_pem(),
        "oaep_hash": "sha256",
        "ciphertext": spec(agent)["credential"],
    }
    unreadable = {**request, "owner": "corp\\bob", "ciphertext": base64.b64encode(b"x" * 256).decode("ascii")}
    coordinator.answer(rewrap=[unreadable, request])
    agent.step()
    agent.step()
    [sealed] = coordinator.reports[-1]["rewraps"]
    assert (sealed["owner"], sealed["target_node"]) == ("corp\\alice", "NODE02")
    assert target.decrypt(base64.b64decode(sealed["ciphertext"])) == b"pw"
    agent.step()
    assert coordinator.reports[-1]["rewraps"] == []


# =============================================================================
# 되풀이
# =============================================================================


class Stop(Exception):
    """테스트가 `run_forever` 를 끝냅니다."""


def run(agent: Agent, coordinator: FakeCoordinator, failures: list[Exception | None]) -> list[float]:
    """하트비트마다 `failures` 의 예외로 실패하게 하고, 그 사이에 기다린 시간을 반환합니다."""
    delays: list[float] = []

    def sleep(seconds: float) -> None:
        delays.append(seconds)
        if len(delays) == len(failures):
            raise Stop
        coordinator.failure = failures[len(delays)]

    coordinator.failure = failures[0]
    with pytest.raises(Stop):
        agent.run_forever(sleep=sleep)
    return delays


def test_the_delay_grows_while_heartbeats_fail(agent: Agent, coordinator: FakeCoordinator) -> None:
    agent.settings.poll_interval = 5.0
    down = ClusterError("Cannot connect to the coordinator")
    delays = run(agent, coordinator, [None, down, RuntimeError("bug"), down, down, down, None])
    assert delays == [5.0, 10.0, 20.0, 40.0, MAX_DELAY, MAX_DELAY, 5.0]
    assert coordinator.enrolled == 1


def test_a_removed_node_enrolls_again(
    agent: Agent, coordinator: FakeCoordinator, caplog: pytest.LogCaptureFixture
) -> None:
    run(agent, coordinator, [None, NotFoundError("Node NODE01 is not enrolled."), None, None])
    assert coordinator.enrolled == 2
    [warning] = [
        record.getMessage()
        for record in caplog.records
        if record.levelname == "WARNING" and "enrolled" in record.getMessage()
    ]
    assert "`ujucluster node approve NODE01`" in warning
