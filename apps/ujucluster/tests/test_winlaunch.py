"""사용자로 로그온해 실행하는 Windows 전용 코드를 가짜 Win32 모듈로 실행합니다.

호출 순서, 오류의 분류, 핸들을 닫는 순서만 확인합니다. 실제 동작은 노드에서 확인합니다.
"""

from __future__ import annotations

import importlib
import os
import sys
import types
from collections.abc import Iterator
from pathlib import Path

import pytest

from ujucluster.agent.launcher import LogonError


class FakeError(Exception):
    """`pywintypes.error` 입니다. `OSError` 가 아닙니다."""

    def __init__(self, winerror: int, strerror: str = "error") -> None:
        super().__init__(winerror, strerror)
        self.winerror = winerror
        self.strerror = strerror


class FakeHandle:
    """pywin32 의 핸들 객체입니다. 닫거나 떼어 낸 것을 `calls` 에 적습니다."""

    def __init__(self, name: str, calls: list[str], fd: int | None = None) -> None:
        self.name = name
        self.calls = calls
        self.fd = fd

    def Close(self) -> None:
        self.calls.append(f"close {self.name}")
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def Detach(self) -> int | None:
        self.calls.append(f"detach {self.name}")
        fd, self.fd = self.fd, None
        return fd


class Win32:
    """에이전트가 부르는 pywin32 함수들입니다. 부른 순서를 `calls` 에 적습니다.

    `failures` 에 함수 이름과 오류 코드를 넣으면 그 함수가 실패합니다. 프로세스는 `exit_code` 를 정하면 끝납니다.
    """

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.failures: dict[str, int] = {}
        self.exit_code: int | None = None
        self.logon: tuple = ()
        self.process: types.SimpleNamespace | None = None

    def call(self, name: str) -> None:
        self.calls.append(name)
        if name in self.failures:
            raise FakeError(self.failures[name], f"{name} failed")

    def handle(self, name: str, fd: int | None = None) -> FakeHandle:
        return FakeHandle(name, self.calls, fd)

    def LogonUser(self, user, domain, password, logon_type, provider) -> FakeHandle:
        self.call("LogonUser")
        self.logon = (user, domain, password, logon_type)
        return self.handle("token")

    def LoadUserProfile(self, token, info) -> FakeHandle:
        self.call("LoadUserProfile")
        return self.handle("profile")

    def UnloadUserProfile(self, token, profile) -> None:
        self.call("UnloadUserProfile")

    def CreateEnvironmentBlock(self, token, inherit) -> dict[str, str]:
        return {"USERNAME": "alice", "PYTHONIOENCODING": ""}

    def CreateJobObject(self, attributes, name) -> FakeHandle:
        return self.handle("job")

    def QueryInformationJobObject(self, job, kind) -> dict:
        return {"BasicLimitInformation": {"LimitFlags": 0}}

    def SetInformationJobObject(self, job, kind, info) -> None:
        assert info["BasicLimitInformation"]["LimitFlags"] == 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        self.call("SetInformationJobObject")

    def AssignProcessToJobObject(self, job, process) -> None:
        self.call("AssignProcessToJobObject")

    def TerminateJobObject(self, job, code) -> None:
        self.call("TerminateJobObject")

    def CreatePipe(self, attributes, size) -> tuple[FakeHandle, FakeHandle]:
        reader, writer = os.pipe()
        return self.handle("reader", reader), self.handle("writer", writer)

    def CreateFile(self, name, *options) -> FakeHandle:
        assert name == "NUL"
        return self.handle("no input")

    def CreateProcessAsUser(self, token, app, command, psa, tsa, inherit, flags, environment, folder, startup) -> tuple:
        self.call("CreateProcessAsUser")
        self.process = types.SimpleNamespace(
            command=command, inherit=inherit, flags=flags, environment=environment, desktop=startup.lpDesktop
        )
        os.write(startup.hStdOutput.fd, b"hello\n")
        return self.handle("process"), self.handle("thread"), 1234, 5678

    def ResumeThread(self, thread) -> None:
        self.call("ResumeThread")

    def TerminateProcess(self, process, code) -> None:
        self.call("TerminateProcess")

    def WaitForSingleObject(self, process, timeout) -> int:
        return 258 if self.exit_code is None else 0

    def GetExitCodeProcess(self, process) -> int:
        return self.exit_code


#: 모듈마다 에이전트가 쓰는 상수입니다. 함수는 :class:`Win32` 에서 가져옵니다.
CONSTANTS = {
    "pywintypes": {"error": FakeError, "SECURITY_ATTRIBUTES": types.SimpleNamespace},
    "win32api": {"SetHandleInformation": lambda handle, mask, flags: None},
    "win32con": {
        "LOGON32_LOGON_SERVICE": 5,
        "LOGON32_LOGON_BATCH": 4,
        "LOGON32_PROVIDER_DEFAULT": 0,
        "HANDLE_FLAG_INHERIT": 1,
        "STARTF_USESTDHANDLES": 0x100,
    },
    "win32event": {"WAIT_OBJECT_0": 0},
    "win32file": {"GENERIC_READ": 1, "FILE_SHARE_READ": 1, "FILE_SHARE_WRITE": 2, "OPEN_EXISTING": 3},
    "win32job": {"JobObjectExtendedLimitInformation": 9, "JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE": 0x2000},
    "win32pipe": {},
    "win32process": {
        "CREATE_SUSPENDED": 4,
        "CREATE_NO_WINDOW": 0x08000000,
        "CREATE_UNICODE_ENVIRONMENT": 0x400,
        "STARTUPINFO": types.SimpleNamespace,
    },
    "win32profile": {},
    "win32security": {},
    "msvcrt": {"open_osfhandle": lambda handle, flags: handle},
}


@pytest.fixture
def win32(monkeypatch: pytest.MonkeyPatch) -> Iterator[Win32]:
    fake = Win32()
    functions = {name: getattr(fake, name) for name in dir(fake) if name[0].isupper()}
    for name, constants in CONSTANTS.items():
        module = types.ModuleType(name)
        module.__dict__.update(functions | constants)
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.delitem(sys.modules, "ujucluster.agent.winlaunch", raising=False)
    yield fake
    sys.modules.pop("ujucluster.agent.winlaunch", None)


def start(tmp_path: Path, *argv: str, logon_type: str = "service"):
    winlaunch = importlib.import_module("ujucluster.agent.winlaunch")
    launcher = winlaunch.WindowsUserLauncher(logon_type)
    return launcher.start(
        list(argv) or ["x"], account="CORP\\alice", password="pw", local_log=tmp_path / "logs" / "task.log"
    )


def test_the_process_starts_inside_its_job_as_the_user(win32: Win32, tmp_path: Path) -> None:
    start(tmp_path, "C:\\py.exe", "-m", "x", "a b")
    assert win32.logon == ("alice", "CORP", "pw", 5)
    assert win32.calls == [
        "LogonUser",
        "LoadUserProfile",
        "SetInformationJobObject",
        "CreateProcessAsUser",
        "close writer",
        "close no input",
        "AssignProcessToJobObject",
        "ResumeThread",
        "close thread",
        "detach reader",
    ]
    assert win32.process.command == 'C:\\py.exe -m x "a b"'
    assert win32.process.flags & 4, "Job 에 넣기 전에 실행을 시작하면 안 됩니다"
    assert win32.process.inherit is True
    assert win32.process.environment["PYTHONIOENCODING"] == "utf-8"
    assert win32.process.desktop == ""


def test_an_ended_process_closes_every_handle_once(win32: Win32, tmp_path: Path) -> None:
    handle = start(tmp_path)
    assert handle.poll() is None
    handle.kill()
    assert win32.calls[-1] == "TerminateJobObject"

    win32.calls.clear()
    win32.exit_code = 3
    assert handle.poll() == 3
    # 프로필의 핸들은 UnloadUserProfile 이 닫습니다. 객체가 같은 번호를 다시 닫으면 다른 핸들이 닫힙니다.
    assert win32.calls == ["UnloadUserProfile", "detach profile", "close job", "close process", "close token"]
    handle.wait_output(timeout=5)
    assert handle.lines() == ["hello\n"]

    win32.calls.clear()
    handle.kill()
    assert handle.poll() == 3
    assert win32.calls == []


def test_one_handle_that_does_not_close_leaves_the_rest_closed(
    win32: Win32, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    handle = start(tmp_path)
    close = FakeHandle.Close

    def broken(self: FakeHandle) -> None:
        if self.name == "job":
            raise FakeError(6, "The handle is invalid")
        close(self)

    monkeypatch.setattr(FakeHandle, "Close", broken)
    win32.exit_code = 0
    assert handle.poll() == 0
    assert win32.calls[-2:] == ["close process", "close token"]
    assert "Cannot close the Job handle of the task" in caplog.text


def test_an_abandoned_process_closes_nothing(win32: Win32, tmp_path: Path) -> None:
    handle = start(tmp_path)
    win32.calls.clear()
    handle.abandon()
    handle.kill()
    assert win32.calls == ["detach profile", "detach job", "detach process", "detach token"]


def test_a_process_that_does_not_fit_its_job_is_terminated(win32: Win32, tmp_path: Path) -> None:
    win32.failures["AssignProcessToJobObject"] = 5
    with pytest.raises(LogonError, match="Cannot create a process as CORP") as raised:
        start(tmp_path)
    assert not raised.value.credential_problem
    # 프로필은 토큰이 열려 있어야 내릴 수 있습니다.
    assert win32.calls[win32.calls.index("TerminateProcess") :] == [
        "TerminateProcess",
        "close process",
        "close thread",
        "close reader",
        "close job",
        "UnloadUserProfile",
        "detach profile",
        "close token",
    ]


def test_a_user_without_a_profile_still_runs(win32: Win32, tmp_path: Path) -> None:
    win32.failures["LoadUserProfile"] = 2
    handle = start(tmp_path)
    win32.exit_code = 0
    assert handle.poll() == 0
    assert "UnloadUserProfile" not in win32.calls


@pytest.mark.parametrize(
    ("code", "credential_problem"),
    [(1326, True), (1330, True), (1909, True), (1385, False), (5, False)],
)
def test_only_a_wrong_credential_is_a_credential_problem(
    win32: Win32, tmp_path: Path, code: int, credential_problem: bool
) -> None:
    win32.failures["LogonUser"] = code
    with pytest.raises(LogonError) as raised:
        start(tmp_path, logon_type="batch")
    assert raised.value.credential_problem is credential_problem
    if code == 1385:
        assert "does not have the 'Log on as a batch job' right" in str(raised.value)


def test_an_account_is_split_into_user_and_domain(win32: Win32) -> None:
    winlaunch = importlib.import_module("ujucluster.agent.winlaunch")
    assert winlaunch.split_account("CORP\\alice") == ("alice", "CORP")
    assert winlaunch.split_account("alice@corp.example") == ("alice@corp.example", None)
