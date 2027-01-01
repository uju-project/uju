"""사용자로 로그온해 태스크를 실행합니다. Windows 의 연산 노드에서만 임포트합니다.

순서는 HPC Pack 이 태스크를 시작하는 방식과 같습니다.

1. `LogonUserW` 로 사용자의 토큰을 얻습니다. 로그온 종류는 노드가 사용자에게 준 권한에 맞춥니다. 비밀번호로 로그온한
   세션에는 네트워크 자격 증명이 있어 사용자의 권한으로 UNC 폴더에 접근할 수 있습니다.
2. `LoadUserProfileW` 와 `CreateEnvironmentBlock` 으로 사용자의 환경을 준비합니다.
3. `CreateProcessAsUserW` 로 멈춘 상태의 프로세스를 만들고, Job Object 에 넣은 뒤 실행을 시작합니다. 취소할 때
   `TerminateJobObject` 하나로 `uju run -j` 의 워커까지 종료합니다. Job Object 의 핸들이 닫혀도 모두 종료되므로,
   에이전트가 종료된 뒤에 남는 프로세스가 없습니다.

`CreateProcessAsUserW` 에 필요한 권한(SeAssignPrimaryToken, SeIncreaseQuota)은 LocalSystem 에 있습니다.
"""

from __future__ import annotations

import contextlib
import logging
import msvcrt
import os
import subprocess
from pathlib import Path

import pywintypes
import win32api
import win32con
import win32event
import win32file
import win32job
import win32pipe
import win32process
import win32profile
import win32security

from uju.console import child_io_env

from .launcher import Handle, LogonError

#: 자격 증명이 틀렸거나 쓸 수 없는 계정이라는 뜻의 오류 코드입니다.
CREDENTIAL_ERRORS = {
    1326,  # ERROR_LOGON_FAILURE
    1330,  # ERROR_PASSWORD_EXPIRED
    1331,  # ERROR_ACCOUNT_DISABLED
    1793,  # ERROR_ACCOUNT_EXPIRED
    1907,  # ERROR_PASSWORD_MUST_CHANGE
    1909,  # ERROR_ACCOUNT_LOCKED_OUT
}

#: 노드가 이 종류의 로그온을 사용자에게 허용하지 않는다는 오류 코드입니다.
ERROR_LOGON_TYPE_NOT_GRANTED = 1385

#: `[agent] logon_type` 마다 로그온 종류와 그에 필요한 사용자 권한의 이름입니다.
_LOGON_TYPES = {
    "service": (win32con.LOGON32_LOGON_SERVICE, "Log on as a service"),
    "batch": (win32con.LOGON32_LOGON_BATCH, "Log on as a batch job"),
}

log = logging.getLogger("ujucluster.agent")


class WindowsUserLauncher:
    """사용자의 비밀번호로 로그온해 그 사용자로 실행합니다."""

    def __init__(self, logon_type: str) -> None:
        self._logon_type, self._logon_right = _LOGON_TYPES[logon_type]

    def start(self, argv: list[str], *, account: str, password: str, local_log: Path) -> Handle:
        # 실패하면 지금까지 연 것을 연 순서의 반대로 닫습니다. 프로필은 토큰보다 먼저 내려야 합니다.
        with contextlib.ExitStack() as opened:
            token = self._logon(account, password)
            opened.callback(token.Close)
            profile = _load_profile(token, account)
            if profile is not None:
                opened.callback(_unload_profile, token, profile)
            environment = child_io_env(win32profile.CreateEnvironmentBlock(token, False))
            job = _create_job()
            opened.callback(job.Close)
            output, output_writer = _create_output_pipe()
            opened.callback(output.Close)
            try:
                process = _create_process(token, argv, environment, output_writer, job)
            except pywintypes.error as error:
                raise LogonError(
                    f"Cannot create a process as {account} (error {error.winerror}: {error.strerror}).",
                    credential_problem=False,
                ) from None
            opened.pop_all()
        stream = os.fdopen(msvcrt.open_osfhandle(output.Detach(), os.O_RDONLY), "rb")
        return _JobHandle(process, job, token, profile, stream, local_log)

    def _logon(self, account: str, password: str):
        """사용자의 토큰을 얻습니다."""
        user, domain = split_account(account)
        try:
            return win32security.LogonUser(user, domain, password, self._logon_type, win32con.LOGON32_PROVIDER_DEFAULT)
        except pywintypes.error as error:
            if error.winerror == ERROR_LOGON_TYPE_NOT_GRANTED:
                raise LogonError(
                    f"{account} does not have the '{self._logon_right}' right on this node (error 1385).\n"
                    "  → An admin should check the user rights assignment on the node, or change [agent] logon_type.",
                    credential_problem=False,
                ) from None
            raise LogonError(
                f"Cannot log on as {account} (error {error.winerror}: {error.strerror}).",
                credential_problem=error.winerror in CREDENTIAL_ERRORS,
            ) from None


def split_account(account: str) -> tuple[str, str | None]:
    """계정을 사용자와 도메인으로 나눕니다. UPN(`user@corp.example`)은 도메인 없이 그대로 씁니다."""
    if "\\" in account:
        domain, user = account.split("\\", 1)
        return user, domain
    return account, None


# =============================================================================
# 프로세스를 시작하는 단계
# =============================================================================


def _load_profile(token, account: str):
    """사용자의 프로필을 올립니다. 올리지 못해도 실행할 수 있으므로 `None` 을 반환합니다."""
    user, _domain = split_account(account)
    try:
        return win32profile.LoadUserProfile(token, {"UserName": user})
    except pywintypes.error:
        return None


def _unload_profile(token, profile) -> None:
    """프로필을 내리고 프로필의 핸들 객체를 버립니다.

    `UnloadUserProfile` 이 프로필의 핸들을 닫습니다. pywin32 의 핸들 객체는 그 사실을 모르고 소멸할 때 같은 번호를 다시
    닫습니다. 그 사이에 Windows 가 그 번호를 다른 핸들에 쓰면 실행 중인 태스크의 파이프나 Job 이 닫힙니다. 내리지 못해
    핸들이 열려 있어도 두 번 닫는 것보다 하나를 남기는 편이 안전하므로 똑같이 버립니다.
    """
    try:
        win32profile.UnloadUserProfile(token, profile)
    except pywintypes.error as error:
        log.warning(
            "Cannot unload the user profile: %s → If this warning piles up, restart the agent scheduled task on "
            "this node.",
            error,
        )
    profile.Detach()


def _create_job():
    """핸들이 닫히면 안의 프로세스를 모두 종료하는 Job Object 를 만듭니다."""
    job = win32job.CreateJobObject(None, "")
    limits = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
    limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, limits)
    return job


def _create_output_pipe():
    """자식이 출력을 쓸 파이프의 `(읽는 핸들, 쓰는 핸들)` 입니다. 쓰는 핸들만 자식이 물려받습니다."""
    reader, writer = win32pipe.CreatePipe(_inheritable(), 0)
    win32api.SetHandleInformation(reader, win32con.HANDLE_FLAG_INHERIT, 0)
    return reader, writer


def _inheritable():
    attributes = pywintypes.SECURITY_ATTRIBUTES()
    attributes.bInheritHandle = True
    return attributes


def _create_process(token, argv: list[str], environment: dict[str, str], output, job):
    """토큰의 사용자로 명령을 실행하고 Job 에 넣습니다. `output` 은 자식이 출력을 쓸 핸들이고 여기서 닫습니다.

    이쪽의 쓰는 핸들을 닫지 않으면 자식이 끝나도 파이프를 끝까지 읽지 못합니다.
    """
    no_input = win32file.CreateFile(
        "NUL",
        win32file.GENERIC_READ,
        win32file.FILE_SHARE_READ | win32file.FILE_SHARE_WRITE,
        _inheritable(),
        win32file.OPEN_EXISTING,
        0,
        None,
    )
    startup = win32process.STARTUPINFO()
    startup.dwFlags = win32con.STARTF_USESTDHANDLES
    startup.hStdInput = no_input
    startup.hStdOutput = output
    startup.hStdError = output
    # 빈 문자열이면 서비스의 세션에서 만든 프로세스도 사용자의 로그온 세션에 있는 데스크톱을 씁니다.
    startup.lpDesktop = ""
    flags = win32process.CREATE_SUSPENDED | win32process.CREATE_NO_WINDOW | win32process.CREATE_UNICODE_ENVIRONMENT
    try:
        process, thread, _pid, _tid = win32process.CreateProcessAsUser(
            token, None, subprocess.list2cmdline(argv), None, None, True, flags, environment, None, startup
        )
    finally:
        output.Close()
        no_input.Close()
    try:
        win32job.AssignProcessToJobObject(job, process)
        win32process.ResumeThread(thread)
    except pywintypes.error:
        # Job 에 넣지 못한 프로세스는 Job 을 닫아도 멈춘 상태로 남습니다.
        win32process.TerminateProcess(process, 1)
        process.Close()
        raise
    finally:
        thread.Close()
    return process


# =============================================================================
# 실행 중인 프로세스
# =============================================================================


class _JobHandle(Handle):
    """Job Object 안에서 실행 중인 프로세스입니다. 끝난 것을 확인하면 핸들을 모두 닫습니다."""

    def __init__(self, process, job, token, profile, output, local_log: Path) -> None:
        self._process = process
        self._job = job
        self._token = token
        self._profile = profile
        self._closed = False
        self._exit_code: int | None = None
        super().__init__(output, local_log)

    def poll(self) -> int | None:
        if self._exit_code is None and self._has_ended():
            self._exit_code = win32process.GetExitCodeProcess(self._process)
            self._close()
        return self._exit_code

    def _has_ended(self) -> bool:
        return win32event.WaitForSingleObject(self._process, 0) == win32event.WAIT_OBJECT_0

    def kill(self) -> None:
        if not self._closed:
            win32job.TerminateJobObject(self._job, 1)

    def abandon(self) -> None:
        self._closed = True
        for handle in (self._profile, self._job, self._process, self._token):
            if handle is not None:
                handle.Detach()

    def _close(self) -> None:
        """핸들을 한 번씩만 닫습니다. 하나를 닫지 못해도 나머지를 닫습니다."""
        self._closed = True
        if self._profile is not None:
            _unload_profile(self._token, self._profile)
        for name, handle in (("Job", self._job), ("process", self._process), ("token", self._token)):
            try:
                handle.Close()
            except pywintypes.error as error:
                log.warning(
                    "Cannot close the %s handle of the task: %s → If this warning repeats, send agent.log to the "
                    "developers.",
                    name,
                    error,
                )
