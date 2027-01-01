"""연산 노드의 에이전트입니다. 조정자에 하트비트를 보내고, 맡은 태스크를 사용자의 신원으로 실행합니다.

노드에 하나이고 LocalSystem 으로 실행합니다. 하트비트 하나(:meth:`Agent.step`)는 다음 순서입니다.

1. 노드의 사실, 태스크의 상태, 자격 증명을 복호화한 기록, 다시 암호화한 자격 증명을 보고합니다. 보내지 못한 보고는 다음
   번에 다시 보냅니다.
2. 응답대로 태스크를 종료하고, 자격 증명을 다시 암호화하고, 새 태스크를 시작합니다.

조정자가 멈춰도 실행 중인 태스크는 끝까지 실행합니다.
"""

from __future__ import annotations

import base64
import logging
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import NoReturn

from ..client import Client
from ..crypto import encrypt_for
from ..errors import ClusterError, NotFoundError
from ..settings import AgentSettings
from ..states import TaskError
from . import commands
from .attempt import Attempt
from .facts import NodeFacts
from .keys import NodeKey
from .launcher import Launcher, LogonError

#: 하트비트가 계속 실패할 때 늘리는 간격의 상한(초)입니다.
MAX_DELAY = 60.0

log = logging.getLogger("ujucluster.agent")


class Agent:
    """노드 에이전트 하나입니다."""

    def __init__(
        self,
        settings: AgentSettings,
        client: Client,
        key: NodeKey,
        launcher: Launcher,
        *,
        require_unc: bool = True,
    ) -> None:
        self.settings = settings
        self.client = client
        self.key = key
        self.launcher = launcher
        self.node = settings.node_name()
        self._require_unc = require_unc
        self._programs = commands.Programs(uju=settings.uju_exe, python=settings.python_exe or sys.executable)
        self._facts = NodeFacts(settings.uju_exe)
        self._enrolled = False
        #: 맡은 태스크의 번호와 지금 시도입니다. 끝난 시도는 조정자가 보고를 받을 때까지 둡니다.
        self._attempts: dict[int, Attempt] = {}
        #: 다른 시도로 넘어가 종료한 시도입니다. 프로세스가 끝나는 것을 확인할 때까지 둡니다.
        self._retired: list[Attempt] = []
        #: 조정자에 아직 알리지 못한 복호화 기록과, 다시 암호화한 자격 증명입니다.
        self._decrypts: list[dict] = []
        self._rewraps: list[dict] = []

    # ---- 하트비트 --------------------------------------------------------------------------------

    def run_forever(self, *, sleep: Callable[[float], object] = time.sleep) -> NoReturn:
        """하트비트를 되풀이합니다. 실패가 이어지면 간격을 :data:`MAX_DELAY` 까지 늘립니다."""
        delay = self.settings.poll_interval
        while True:
            delay = self.settings.poll_interval if self._beat() else min(delay * 2, MAX_DELAY)
            sleep(delay)

    def _beat(self) -> bool:
        """등록하지 않았으면 등록하고 하트비트 하나를 보냅니다. 실패하면 로그에 남기고 거짓을 반환합니다."""
        try:
            if not self._enrolled:
                self.enroll()
            self.step()
        except ClusterError as error:
            if self._enrolled and isinstance(error, NotFoundError):
                self._enrolled = False
                log.warning(
                    "This node is not enrolled with the coordinator (removed with `ujucluster node remove`, or the "
                    "coordinator DB was recreated). Enrolling again; it gets tasks again once an admin approves it "
                    "with `ujucluster node approve %s`.",
                    self.node,
                )
            else:
                log.warning("Heartbeat failed: %s", error)
            return False
        except Exception:
            # 응답 하나를 처리하지 못했다고 노드의 서비스가 끝나면 안 됩니다.
            log.exception("Unexpected error while handling the heartbeat")
            return False
        return True

    def enroll(self) -> None:
        """노드의 공개 키를 조정자에 등록합니다. 이미 등록한 키이면 아무것도 바뀌지 않습니다."""
        self.client.post(
            "/api/agent/enroll",
            {
                "public_key": self.key.public_key_pem(),
                "key_storage": self.key.storage,
                "oaep_hash": self.key.oaep_hash,
            },
        )
        self._enrolled = True
        log.info("Enrolled with the coordinator: %s (%s)", self.node, self.key.storage)

    def step(self) -> None:
        """하트비트 하나를 보내고 응답이 시키는 일을 합니다."""
        response = self.client.post("/api/agent/heartbeat", self._report())
        # 응답을 받았으므로 조정자도 보고를 받았습니다.
        self._attempts = {task_id: task for task_id, task in self._attempts.items() if task.outcome is None}
        self._decrypts, self._rewraps = [], []
        for item in response["stale"]:
            log.warning("Task %s, attempt %s, was replaced by another attempt.", item["id"], item["attempt"])
            self._retire(item["id"], item["attempt"])
        for task_id in response["cancel"]:
            if task_id in self._attempts:
                log.info("Canceling task %s.", task_id)
                self._attempts[task_id].kill()
        for request in response["rewrap"]:
            self._rewrap(request)
        for spec in response["start"]:
            self._start(spec)

    def _report(self) -> dict:
        self._retired = [attempt for attempt in self._retired if not attempt.has_ended()]
        return {
            "facts": self._facts.read(),
            "tasks": [attempt.report() for attempt in self._attempts.values()],
            "decrypts": self._decrypts,
            "rewraps": self._rewraps,
        }

    def _retire(self, task_id: int, number: int) -> None:
        """이 시도를 종료하고 더는 보고하지 않습니다. 같은 산출물 폴더에 두 프로세스가 쓰지 않게 합니다."""
        attempt = self._attempts.get(task_id)
        if attempt is not None and attempt.number == number:
            attempt.kill()
            self._retired.append(self._attempts.pop(task_id))

    def kill_all(self) -> None:
        """실행 중인 태스크를 모두 종료합니다. 에이전트가 끝날 때 부릅니다."""
        for attempt in self._attempts.values():
            attempt.kill()

    # ---- 응답이 시키는 일 ------------------------------------------------------------------------

    def _start(self, spec: dict) -> None:
        """태스크 하나를 시작합니다. 시작하지 못하면 그 태스크만 실패로 보고합니다."""
        task_id = spec["task_id"]
        if task_id in self._attempts:
            self._retire(task_id, self._attempts[task_id].number)
        attempt = self._attempts[task_id] = Attempt(task_id, spec["attempt"])
        try:
            argv = commands.build(commands.Spec(spec, require_unc=self._require_unc), self._programs)
            password = self._password(spec["credential"])
            self._decrypts.append({"task_id": task_id, "attempt": attempt.number})
            local_log = Path(self.settings.state_dir, "logs", f"job-{spec['job_id']}", f"task-{task_id}.log")
            attempt.handle = self.launcher.start(argv, account=spec["owner"], password=password, local_log=local_log)
        except ClusterError as error:
            attempt.fail(TaskError.INVALID_SPEC, str(error))
        except LogonError as error:
            attempt.fail(TaskError.LOGON_FAILED if error.credential_problem else TaskError.LAUNCH_FAILED, str(error))
        except Exception as error:
            # pywin32 의 오류(`pywintypes.error`)는 `OSError` 가 아닙니다. 명세에 빠진 값이 있는 경우도 여기서 끝냅니다.
            log.exception("Cannot start the process of task %s.", task_id)
            attempt.fail(TaskError.LAUNCH_FAILED, f"Cannot start the process: {error!r}")
        else:
            log.info("Started task %s (%s).", task_id, spec["kind"])

    def _password(self, credential: str) -> str:
        """자격 증명을 이 노드의 키로 복호화합니다. 이전 키로 암호화한 자격 증명이면 `LogonError` 입니다."""
        try:
            return self.key.decrypt(base64.b64decode(credential)).decode("utf-8")
        except (ValueError, OSError) as error:
            log.warning("Cannot decrypt a credential with this node's key: %s", error)
            message = f"Cannot decrypt the credential with this node's key: {error}"
            raise LogonError(message, credential_problem=False) from error

    def _rewrap(self, request: dict) -> None:
        """다른 노드가 쓸 수 있도록 자격 증명을 그 노드의 키로 다시 암호화합니다.

        원문은 이 함수 밖으로 나가지 않습니다.
        """
        try:
            password = self.key.decrypt(base64.b64decode(request["ciphertext"]))
            sealed = encrypt_for(request["target_public_key"], password, request["oaep_hash"])
        except (ValueError, OSError) as error:
            log.warning("Re-encryption failed (%s → %s): %s", request["owner"], request["target_node"], error)
            return
        self._rewraps.append(
            {
                "owner": request["owner"],
                "target_node": request["target_node"],
                "ciphertext": base64.b64encode(sealed).decode("ascii"),
            }
        )
