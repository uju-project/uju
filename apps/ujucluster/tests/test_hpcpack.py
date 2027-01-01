"""HPC Pack 헤드노드를 조회하고 바꾸는 PowerShell 호출을 확인합니다. PowerShell 은 실행하지 않습니다."""

from __future__ import annotations

import base64
import json
import subprocess

import pytest

from ujucluster.coordinator.hpcpack import ARGS_ENV, HpcPackError, Outcome, PowerShellHpcPack, Snapshot


class FakePowerShell:
    """정한 출력으로 끝나는 PowerShell 입니다."""

    def __init__(self, stdout: str, returncode: int = 0, stderr: str = "") -> None:
        self._stdout, self._returncode, self._stderr = stdout, returncode, stderr
        self.argv: list[str] = []
        self.env: dict[str, str] = {}

    def __call__(self, argv: list[str], *, env: dict[str, str], **_options: object) -> subprocess.CompletedProcess:
        self.argv, self.env = argv, env
        return subprocess.CompletedProcess(argv, self._returncode, self._stdout, self._stderr)

    @property
    def script(self) -> str:
        """실행한 스크립트입니다."""
        return base64.b64decode(self.argv[-1]).decode("utf-16-le")


def _hpc(powershell: FakePowerShell) -> PowerShellHpcPack:
    return PowerShellHpcPack("HEAD01", runner=powershell)


def test_names_go_through_the_environment_not_the_script() -> None:
    powershell = FakePowerShell('noise\n{"states":{"NODE01":"Offline","OTHER":"Online"},"queued":3}\n')
    assert _hpc(powershell).snapshot(["NODE01"]) == Snapshot({"NODE01": "Offline"}, queued=3)
    assert powershell.argv[0] == "powershell.exe" and "-EncodedCommand" in powershell.argv
    assert json.loads(powershell.env[ARGS_ENV]) == {"scheduler": "HEAD01", "nodes": ["NODE01"]}
    assert "Get-HpcNode -Scheduler $s" in powershell.script and "HEAD01" not in powershell.script


@pytest.mark.parametrize("done", ['"NODE01"', '["NODE01"]'])
def test_take_leaves_running_hpc_pack_jobs_alone(done) -> None:
    """원소가 하나인 배열은 PowerShell 버전에 따라 값 하나로 출력됩니다."""
    powershell = FakePowerShell(f'{{"done":{done},"errors":{{"NODE02":"denied"}}}}')
    assert _hpc(powershell).take(["NODE01", "NODE02"]) == Outcome(["NODE01"], {"NODE02": "denied"})
    assert "-State Offline -Async" in powershell.script and "-Force" not in powershell.script


def test_jobs_are_counted_only_through_the_function_that_allows_none() -> None:
    """`Get-HpcJob` 은 조건에 맞는 작업이 없으면 오류를 냅니다. 그 오류를 0 개로 세는 함수로만 호출합니다."""
    snapshot, take = FakePowerShell('{"states":{},"queued":0}'), FakePowerShell('{"done":[],"errors":{}}')
    _hpc(snapshot).snapshot(["NODE01"])
    _hpc(take).take(["NODE01"])
    assert "Measure-HpcJob @{ State = 'Queued' }" in snapshot.script
    assert "Measure-HpcJob @{ NodeName = $name }" in take.script
    for script in (snapshot.script, take.script):
        _before, _name, function = script.partition("function Measure-HpcJob")
        body, _end, rest = function.partition("\n    }\n")
        assert "'find any job'" in body and "Get-HpcJob" not in rest


@pytest.mark.parametrize(
    ("powershell", "reason"),
    [
        (FakePowerShell('{"error":"Access denied"}', returncode=1), "Access denied"),
        (FakePowerShell("", returncode=1, stderr="execution of scripts is disabled\n"), "scripts is disabled"),
        (FakePowerShell("not json", returncode=5), "exit code 5"),
    ],
)
def test_a_failed_script_is_an_error(powershell, reason) -> None:
    with pytest.raises(HpcPackError, match=reason):
        _hpc(powershell).snapshot(["NODE01"])
    outcome = _hpc(powershell).give_back(["NODE01"])
    assert outcome.done == [] and reason in outcome.errors["NODE01"]


def test_a_missing_powershell_is_an_error() -> None:
    def missing(_argv: list[str], **_options: object) -> subprocess.CompletedProcess:
        raise FileNotFoundError("powershell.exe")

    with pytest.raises(HpcPackError, match="Cannot run HPC Pack PowerShell"):
        PowerShellHpcPack("HEAD01", runner=missing).snapshot(["NODE01"])
