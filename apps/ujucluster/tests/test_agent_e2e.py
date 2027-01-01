"""조정자 서버와 에이전트를 함께 실행해 작업을 제출부터 끝까지 확인합니다.

노드의 `uju` 는 가짜 실행 파일이고, 에이전트의 계정으로 실행하며, 노드 키는 파일에 보관합니다. `plan` 은 실제로
실행하지만 빌드를 정하는 함수(`uju.cli.target.job_build`)만 `sitecustomize` 로 바꿉니다. 로그온, Job Object, TPM 은
노드에서 확인합니다.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from fakecluster import ADMIN, ALICE, Cluster

import uju
from ujucluster.agent.keys import FileKey
from ujucluster.agent.launcher import LocalLauncher
from ujucluster.agent.node import Agent
from ujucluster.client import Client
from ujucluster.settings import AgentSettings
from ujucluster.states import JOB_ENDED, TaskKind

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="가짜 uju 는 POSIX 의 실행 스크립트입니다")

#: 받은 인자를 출력하는 `uju` 입니다. `run` 은 작업 폴더에 `PARTIAL` 이 있으면 일부 계약이 실패한 것으로 끝나고, `SLOW`
#: 가 있으면 자식 프로세스를 하나 시작하고 끝나지 않습니다.
FAKE_UJU = f"""#!{sys.executable}
import subprocess, sys, time
from pathlib import Path

args = sys.argv[1:]
if args == ["--version"]:
    print("uju {uju.__version__}")
    sys.exit()
print("uju", *args, flush=True)
if args[0] == "-C" and args[2] == "run":
    work = Path(args[1])
    Path(args[args.index("--out") + 1]).mkdir(parents=True, exist_ok=True)
    if (work / "SLOW").exists():
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        (work / "child.pid").write_text(str(child.pid))
        time.sleep(120)
    if (work / "PARTIAL").exists() and args[4] == "5:10":
        sys.exit(3)
"""

FAKE_JOB_BUILD = """
import sys
from pathlib import Path

if "ujucluster.agent.taskrun" in sys.orig_argv and "plan" in sys.orig_argv:
    import uju.cli.target

    uju.cli.target.job_build = lambda folder: Path(folder, "0123456789abcdef")
"""


@pytest.fixture
def work(tmp_path: Path) -> Path:
    """계약 열 건과 빈 모델이 있는 작업 폴더입니다."""
    folder = tmp_path / "work"
    (folder / "policies").mkdir(parents=True)
    pq.write_table(pa.table({"policy_id": list(range(10))}), folder / "policies" / "a.parquet")
    (folder / "uju.toml").write_text("[run]\npolicy_dir = 'policies'\nnum_scenarios = 1\n", encoding="utf-8")
    (folder / "mymodel").mkdir()
    (folder / "mymodel" / "__init__.py").write_text("from .model import Model\n", encoding="utf-8")
    (folder / "mymodel" / "model.py").write_text("class Model:\n    pass\n", encoding="utf-8")
    return folder


@pytest.fixture
def start_agent(
    cluster: Cluster, server: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Callable[[str], Agent]:
    """노드의 에이전트를 만들어 등록하고 승인하는 함수입니다."""
    site = tmp_path / "site"
    site.mkdir()
    (site / "sitecustomize.py").write_text(FAKE_JOB_BUILD, encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(site))
    fake_uju = tmp_path / "fake-uju"
    fake_uju.write_text(FAKE_UJU, encoding="utf-8")
    fake_uju.chmod(0o755)

    def start(node: str) -> Agent:
        settings = AgentSettings(url=server, node=node, uju_exe=str(fake_uju), state_dir=str(tmp_path / node))
        client = Client(server, auth="header", user=f"CORP\\{node}$")
        agent = Agent(settings, client, FileKey(tmp_path / f"{node}.pem"), LocalLauncher(), require_unc=False)
        agent.enroll()
        cluster.coordinator.nodes.approve(ADMIN, node)
        return agent

    return start


@pytest.fixture
def alice(server: str) -> Client:
    return Client(server, auth="header", user=ALICE)


def wait_until(read: Callable[[], object], agents: list[Agent]) -> object:
    """`read` 가 참인 값을 반환할 때까지 에이전트들의 하트비트를 되풀이합니다."""
    deadline = time.monotonic() + 60
    while not (value := read()):
        assert time.monotonic() < deadline, "제한 시간 안에 끝나지 않았습니다"
        for agent in agents:
            agent.step()
        time.sleep(0.05)
    return value


def finish(alice: Client, job: dict, *agents: Agent) -> dict:
    """작업이 끝날 때까지 기다립니다."""

    def ended() -> dict | None:
        current = alice.get(f"/api/jobs/{job['id']}")
        return current if current["state"] in JOB_ENDED else None

    return wait_until(ended, list(agents))


def output_of(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_a_job_runs_on_two_nodes_and_merges(alice: Client, start_agent, work: Path) -> None:
    agents = [start_agent("NODE01"), start_agent("NODE02")]
    assert alice.put("/api/credentials", {"password": "pw"})["nodes"] == ["NODE01", "NODE02"]
    job = finish(alice, alice.post("/api/jobs", {"work_dir": str(work), "node_count": 2}), *agents)
    assert job["state"] == "finished", job

    out = work / "out"
    build = out / "build" / "0123456789abcdef"
    assert job["build_dir"] == str(build)
    assert [(task["kind"], task["slice"]) for task in job["tasks"]] == [
        (TaskKind.PLAN, None),
        (TaskKind.RUN, [0, 5]),
        (TaskKind.RUN, [5, 10]),
        (TaskKind.MERGE, None),
    ]
    for index, span in enumerate(["0:5", "5:10"]):
        part = out / "parts" / str(index)
        command = f"uju -C {work} run --policies {span} --out {part} --build-dir {build} -j\n"
        assert output_of(part / "task.out.log") == command
    parts = f"{out / 'parts' / '0'} {out / 'parts' / '1'}"
    assert output_of(out / "merge.out.log") == f"uju merge {parts} --out {out} --policies 0:10 --scenarios 0:1\n"
    decrypts = alice.get("/api/credentials")["decrypts"]
    assert len(decrypts) == 4 and not any(event["alert"] for event in decrypts)
    assert alice.get("/api/nodes")[0]["uju_version"] == uju.__version__


def test_failed_policies_are_computed_again(alice: Client, start_agent, work: Path) -> None:
    agent = start_agent("NODE01")
    alice.put("/api/credentials", {"password": "pw"})
    (work / "PARTIAL").touch()
    submitted = alice.post("/api/jobs", {"work_dir": str(work), "node_count": 1, "pieces": 2})
    assert finish(alice, submitted, agent)["state"] == "partial"
    assert finish(alice, alice.post(f"/api/jobs/{submitted['id']}/retry"), agent)["state"] == "finished"
    assert output_of(work / "out" / "retry.0.out.log") == f"uju -C {work} retry {work / 'out'}\n"


def test_a_failed_plan_says_why_and_runs_again_after_a_fix(alice: Client, start_agent, work: Path) -> None:
    """`plan` 이 출력한 `[failed]` 의 이유가 작업의 메시지입니다."""
    agent = start_agent("NODE01")
    alice.put("/api/credentials", {"password": "pw"})
    (work / "out").mkdir()
    (work / "out" / "old.txt").touch()
    submitted = alice.post("/api/jobs", {"work_dir": str(work), "node_count": 1})
    job = finish(alice, submitted, agent)
    assert job["state"] == "failed"
    assert job["message"].startswith("Splitting into pieces failed: The output folder is not empty")
    assert "→ Give another output folder" in job["message"]

    (work / "out" / "old.txt").unlink()
    alice.post(f"/api/jobs/{submitted['id']}/requeue")
    assert finish(alice, submitted, agent)["state"] == "finished"


def test_canceling_ends_the_process_tree(alice: Client, start_agent, work: Path) -> None:
    agent = start_agent("NODE01")
    alice.put("/api/credentials", {"password": "pw"})
    (work / "SLOW").touch()
    job = alice.post("/api/jobs", {"work_dir": str(work), "node_count": 1})
    pid_file = work / "child.pid"
    child = int(wait_until(lambda: pid_file.exists() and pid_file.read_text(), [agent]))
    assert alice.post(f"/api/jobs/{job['id']}/cancel")["state"] == "canceling"
    assert finish(alice, job, agent)["state"] == "canceled"
    wait_until(lambda: not _is_running(child), [])


def _is_running(pid: int) -> bool:
    try:
        return "State:\tZ" not in Path(f"/proc/{pid}/status").read_text()
    except FileNotFoundError:
        return False


def test_a_removed_node_waits_for_approval_again(cluster: Cluster, start_agent) -> None:
    agent = start_agent("NODE01")
    cluster.coordinator.nodes.remove(ADMIN, "NODE01")

    class Stop(Exception):
        pass

    def stop_after(count: int) -> Callable[[float], None]:
        calls: list[float] = []

        def sleep(seconds: float) -> None:
            calls.append(seconds)
            if len(calls) == count:
                raise Stop

        return sleep

    with pytest.raises(Stop):
        agent.run_forever(sleep=stop_after(2))
    assert [(node["name"], node["status"]) for node in cluster.coordinator.nodes.all()] == [("NODE01", "pending")]
