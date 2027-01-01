"""PowerShell 로 MS HPC Pack 헤드노드의 노드 상태를 조회하고 바꿉니다.

`Set-HpcNodeState` 와 `Get-HpcNode` 는 HPC Pack 관리자만 실행할 수 있으므로 조정자를 실행하는 계정이 HPC Pack 관리자여야
합니다. 조정자를 Windows 서비스(SYSTEM)로 실행하고 헤드노드가 다른 서버이면, 헤드노드에는 조정자 서버의 컴퓨터
계정(`SERVER$`) 으로 접속하므로 그 계정을 관리자로 등록합니다. 조정자 서버에는 HPC Pack 클라이언트 도구(PowerShell
스냅인 `Microsoft.HPC`)가 있어야 합니다.

스크립트는 `-EncodedCommand` 로, 헤드노드와 노드의 이름은 환경 변수의 JSON 으로 넘깁니다. 명령행에 값을 붙이지 않으므로
따옴표를 처리하지 않아도 됩니다. 이름의 형식은 설정을 읽을 때 검사합니다(`ujucluster.settings`).
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol

from ..errors import ClusterError

#: PowerShell 호출 하나의 시간 한도(초)입니다.
CALL_TIMEOUT = 120.0

#: 뒤에 붙인 스크립트를 실행하는 명령입니다.
_COMMAND = ("powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand")

#: 스크립트에 값을 넘기는 환경 변수입니다.
ARGS_ENV = "UJUCLUSTER_HPCPACK_ARGS"

#: 스크립트의 틀입니다. HPC Pack 명령을 불러온 뒤 `%s` 의 스크립트를 실행하고, 그 결과를 JSON 한 줄로 출력합니다.
#: 실패하면 `{"error": ...}` 를 출력하고 종료 코드 1 로 끝냅니다.
_FRAME = r"""
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
try {
    if (-not (Get-Command Set-HpcNodeState -ErrorAction SilentlyContinue)) {
        if (Get-PSSnapin -Registered -Name Microsoft.HPC -ErrorAction SilentlyContinue) {
            Add-PSSnapin Microsoft.HPC
        } else {
            $module = Get-Module -ListAvailable -Name 'Microsoft.Hpc', 'HPCPack*' | Select-Object -First 1
            if ($null -eq $module) {
                throw 'The HPC Pack client tools (PowerShell Microsoft.HPC) are not installed on this server. ' +
                    'Install the client utilities from the HPC Pack setup of the same version as the head node.'
            }
            Import-Module $module
        }
    }
    $a = $env:UJUCLUSTER_HPCPACK_ARGS | ConvertFrom-Json
    $s = [string]$a.scheduler
    $names = @($a.nodes | ForEach-Object { [string]$_ })
    function Measure-HpcJob([hashtable]$query) {
        # Get-HpcJob 은 조건에 맞는 작업이 없으면 'Cannot find any job.' 오류를 냅니다. 그 오류만 0 개로 셉니다.
        try { return @(Get-HpcJob -Scheduler $s @query).Count }
        catch { if ($_.Exception.Message -match 'find any job') { return 0 }; throw }
    }
    $result = & {
%s
    }
    [Console]::Out.WriteLine((ConvertTo-Json -InputObject $result -Compress -Depth 4))
} catch {
    [Console]::Out.WriteLine((ConvertTo-Json -InputObject @{ error = $_.Exception.Message } -Compress))
    exit 1
}
"""

#: 노드의 상태와 대기 작업 수를 조회합니다. 노드 이름은 NetBIOS 이름의 대문자입니다. `Get-HpcJob` 은 `-State` 를 주어야
#: 다른 사용자의 작업도 조회합니다.
_SNAPSHOT = r"""
        $states = @{}
        foreach ($node in @(Get-HpcNode -Scheduler $s)) {
            $name = [string]$node.NetBiosName
            if (-not $name) { $name = ([string]$node.Name).Split('.')[0] }
            $states[$name.ToUpper()] = [string]$node.NodeState
        }
        @{ states = $states; queued = Measure-HpcJob @{ State = 'Queued' } }
"""

#: HPC Pack 작업이 없는 노드만 오프라인으로 바꿉니다. `-Force` 를 주지 않으므로, 조회한 뒤에 HPC Pack 이 작업을 배정한
#: 노드는 그 작업이 끝날 때까지 `Draining` 입니다. `-Async` 는 그 작업을 기다리지 않습니다. 노드마다 따로 실행하므로 한
#: 노드가 실패해도 나머지는 바꿉니다.
_TAKE = r"""
        $done = @(); $errors = @{}
        foreach ($name in $names) {
            try {
                if ((Measure-HpcJob @{ NodeName = $name }) -eq 0) {
                    Set-HpcNodeState -Scheduler $s -Name $name -State Offline -Async | Out-Null
                    $done += $name
                }
            } catch { $errors[$name] = $_.Exception.Message }
        }
        @{ done = $done; errors = $errors }
"""

#: 노드를 온라인으로 돌려놓습니다. 노드마다 따로 실행합니다.
_GIVE_BACK = r"""
        $done = @(); $errors = @{}
        foreach ($name in $names) {
            try {
                Set-HpcNodeState -Scheduler $s -Name $name -State Online | Out-Null
                $done += $name
            } catch { $errors[$name] = $_.Exception.Message }
        }
        @{ done = $done; errors = $errors }
"""


class HpcPackError(ClusterError):
    """HPC Pack 호출이 실패했습니다."""


@dataclass(frozen=True)
class Snapshot:
    """HPC Pack 에서 조회한 상태입니다."""

    #: 노드 이름(대문자)과 그 `NodeState`(`Online`, `Offline`, `Draining` 등)입니다. HPC Pack 에 없는 노드는 빠집니다.
    states: dict[str, str]
    #: HPC Pack 에서 대기(`Queued`) 중인 작업 수입니다. 0 이 아니면 노드를 새로 빌리지 않습니다.
    queued: int


@dataclass(frozen=True)
class Outcome:
    """노드 상태를 바꾼 결과입니다. HPC Pack 작업이 있어 `take` 가 건너뛴 노드는 어느 쪽에도 없습니다."""

    #: 상태를 바꾼 노드입니다.
    done: list[str] = field(default_factory=list)
    #: 바꾸지 못한 노드와 그 오류입니다.
    errors: dict[str, str] = field(default_factory=dict)


class HpcPack(Protocol):
    """조정자가 쓰는 HPC Pack 호출입니다."""

    def snapshot(self, nodes: list[str]) -> Snapshot:
        """노드의 상태와 대기 작업 수를 조회합니다. 실패하면 `HpcPackError` 를 발생시킵니다."""
        ...

    def take(self, nodes: list[str]) -> Outcome:
        """HPC Pack 작업이 없는 노드를 오프라인으로 바꿉니다. 실패는 `Outcome.errors` 에 적습니다."""
        ...

    def give_back(self, nodes: list[str]) -> Outcome:
        """노드를 온라인으로 바꿉니다. 실패는 `Outcome.errors` 에 적습니다."""
        ...


class PowerShellHpcPack:
    """Windows PowerShell 로 헤드노드 `scheduler` 의 HPC Pack 명령을 실행합니다."""

    def __init__(self, scheduler: str, *, runner: Callable[..., subprocess.CompletedProcess] = subprocess.run) -> None:
        self._scheduler = scheduler
        self._runner = runner

    def snapshot(self, nodes: list[str]) -> Snapshot:
        result = self._call(_SNAPSHOT, nodes)
        states = {name: state for name, state in result["states"].items() if name in nodes}
        return Snapshot(states, queued=result["queued"])

    def take(self, nodes: list[str]) -> Outcome:
        return self._change(_TAKE, nodes)

    def give_back(self, nodes: list[str]) -> Outcome:
        return self._change(_GIVE_BACK, nodes)

    def _change(self, body: str, nodes: list[str]) -> Outcome:
        """노드 상태를 바꾸는 스크립트를 실행합니다. 스크립트가 실패하면 모든 노드가 실패한 것입니다."""
        try:
            result = self._call(body, nodes)
        except HpcPackError as error:
            return Outcome(errors=dict.fromkeys(nodes, str(error)))
        done = result["done"] or []
        # Windows PowerShell 의 ConvertTo-Json 은 원소가 하나인 배열을 값 하나로 출력하기도 합니다.
        return Outcome(done if isinstance(done, list) else [done], result["errors"] or {})

    def _call(self, body: str, nodes: list[str]) -> dict:
        """스크립트 하나를 실행하고 출력한 JSON 을 반환합니다. 실패하면 `HpcPackError` 입니다."""
        script = base64.b64encode((_FRAME % body).encode("utf-16-le")).decode("ascii")
        try:
            completed = self._runner(
                [*_COMMAND, script],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=CALL_TIMEOUT,
                env={**os.environ, ARGS_ENV: json.dumps({"scheduler": self._scheduler, "nodes": nodes})},
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise HpcPackError(f"Cannot run HPC Pack PowerShell ({self._scheduler}): {error}") from None
        try:
            result = json.loads(completed.stdout.strip().splitlines()[-1])
        except (IndexError, json.JSONDecodeError):
            # 스크립트를 시작하지 못했거나 도중에 끊겼습니다.
            result = {"error": completed.stderr.strip() or f"exit code {completed.returncode}"}
        if "error" in result:
            raise HpcPackError(f"The HPC Pack call failed ({self._scheduler}): {result['error']}")
        return result
