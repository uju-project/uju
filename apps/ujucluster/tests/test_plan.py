"""`plan` 이 작업을 구간으로 나누고, 산출물 폴더를 지키면서 빌드를 준비하는지 확인합니다.

모델을 빌드하지 않습니다. 빌드를 정하는 함수(`uju.cli.target.job_build`)는 가짜로 바꿉니다.
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

import uju
from uju import config
from ujucluster.agent import plan as planning
from ujucluster.agent import taskrun
from ujucluster.agent.buildfolder import OWNER_FILENAME, BuildFolder
from ujucluster.errors import ClusterError

CONFIG = "[run]\npolicy_dir = 'policies'\nnum_scenarios = 4\n"


@pytest.fixture
def work(tmp_path: Path) -> Iterator[Path]:
    """계약 열 건과 빈 모델이 있는 작업 폴더입니다."""
    folder = tmp_path / "work"
    (folder / "policies").mkdir(parents=True)
    pq.write_table(pa.table({"policy_id": list(range(10))}), folder / "policies" / "a.parquet")
    (folder / "mymodel").mkdir()
    (folder / "mymodel" / "__init__.py").write_text("from .model import Model\n", encoding="utf-8")
    (folder / "mymodel" / "model.py").write_text("class Model:\n    pass\n", encoding="utf-8")
    (folder / "uju.toml").write_text(CONFIG, encoding="utf-8")
    yield folder
    config.set_app_root(None)


@pytest.fixture
def builds(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """빌드를 만드는 함수를 바꾸고, 빌드를 두라고 받은 폴더들을 반환합니다."""
    folders: list[Path] = []

    def job_build(folder: str) -> Path:
        folders.append(Path(folder))
        return Path(folder, "0123456789abcdef")

    monkeypatch.setattr(planning, "job_build", job_build)
    return folders


def plan(work: Path, *, pieces: int = 1, job_id: int = 1, force: bool = False) -> dict:
    return planning.plan(work, work / "out", pieces=pieces, job_id=job_id, force=force)


# =============================================================================
# 구간
# =============================================================================


def test_plan_splits_the_policies_and_names_the_build(work: Path, builds: list[Path]) -> None:
    assert plan(work, pieces=3) == {
        "axis": "policies",
        "slices": [[0, 3], [3, 6], [6, 10]],
        "policies": [0, 10],
        "scenarios": [0, 4],
        "build_dir": str(work / "out" / "build" / "0123456789abcdef"),
    }
    assert builds == [work / "out" / "build"]


def test_plan_splits_only_the_range_of_uju_toml(work: Path, builds: list[Path]) -> None:
    (work / "uju.toml").write_text(CONFIG + "policies = [0, 6]\nscenarios = [1, 3]\n", encoding="utf-8")
    result = plan(work, pieces=2)
    assert (result["slices"], result["policies"], result["scenarios"]) == ([[0, 3], [3, 6]], [0, 6], [1, 3])


def test_plan_expands_the_home_folder_like_uju_run(
    work: Path, builds: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (work / "policies").rename(tmp_path / "home")
    # expanduser 는 Windows 에서 HOME 대신 USERPROFILE 을 씁니다.
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    (work / "uju.toml").write_text(CONFIG.replace("'policies'", "'~/home'"), encoding="utf-8")
    assert plan(work)["slices"] == [[0, 10]]


# =============================================================================
# 빌드하기 전에 중단하는 경우
# =============================================================================


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda work: (work / "uju.toml").unlink(), "The work folder has no uju.toml"),
        (lambda work: shutil.rmtree(work / "mymodel"), "No model found to run"),
        (lambda work: shutil.rmtree(work / "policies"), "policy_dir is missing or not a folder"),
        (
            lambda work: (work / "policies" / "a.parquet").write_text("not a parquet file"),
            "Parquet magic bytes not found",
        ),
        (
            lambda work: (work / "uju.toml").write_text(CONFIG + "[run.axis]\nfunds = 1\n"),
            r"entries that are not defined[\s\S]*\[run.axis\] funds",
        ),
        (
            lambda work: (work / "uju.toml").write_text('[run]\npolicy_dir = "C:\\Users\\me"\n'),
            r"Cannot read the config file[\s\S]*Write path values in single quotes",
        ),
        (
            lambda work: (work / "uju.toml").write_text(CONFIG, encoding="utf-8-sig"),
            r"starts with a UTF-8 BOM[\s\S]*Save it again as UTF-8 without BOM",
        ),
    ],
    ids=["no-config", "no-model", "no-policy-dir", "broken-policy-file", "unknown-entry", "double-quoted-path", "bom"],
)
def test_plan_stops_before_building(work: Path, builds: list[Path], change, message: str) -> None:
    change(work)
    with pytest.raises((ClusterError, ValueError, OSError, SystemExit), match=message):
        plan(work)
    assert builds == []
    assert not (work / "out" / "build").exists()


def test_a_failed_copy_names_the_first_file_and_counts_the_rest(work: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def job_build(folder: str) -> Path:
        raise shutil.Error([("/cache/a", "/out/a", "[Errno 28] No space left on device")] * 40)

    monkeypatch.setattr(planning, "job_build", job_build)
    with pytest.raises(ClusterError) as raised:
        plan(work)
    assert str(raised.value) == "Cannot copy a file: /out/a ([Errno 28] No space left on device) and 39 more"


# =============================================================================
# 산출물 폴더와 빌드 폴더
# =============================================================================


def write(path: Path, text: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_plan_does_not_write_into_a_folder_with_other_files(work: Path, builds: list[Path]) -> None:
    write(work / "out" / "old.txt")
    with pytest.raises(ClusterError, match=r"The output folder is not empty: .* \(old\.txt\)"):
        plan(work)
    assert builds == []
    plan(work, force=True)
    assert builds == [work / "out" / "build"]


def test_plan_continues_with_the_folder_its_own_job_left(work: Path, builds: list[Path]) -> None:
    """빌드를 복사하다 실패한 작업은 원인을 고친 뒤 `plan` 을 다시 실행합니다. 복사하다 남긴 임시 폴더는 지웁니다."""
    build = work / "out" / "build"
    staging = write(build / "0123456789abcdef.tmp-4242" / "mymodel" / "core.py").parents[1]
    write(build / OWNER_FILENAME, "3\n")
    write(work / "out" / "plan.out.log")

    plan(work, job_id=3)
    assert builds == [build]
    assert not staging.exists()


def test_plan_claims_an_empty_build_folder(work: Path, builds: list[Path]) -> None:
    build = work / "out" / "build"
    build.mkdir(parents=True)
    plan(work, job_id=5)
    assert (build / OWNER_FILENAME).read_text(encoding="utf-8") == "5\n"


@pytest.mark.parametrize("owner", ["1\n", None], ids=["another-job", "unknown-job"])
def test_plan_leaves_the_build_folder_of_another_job(work: Path, builds: list[Path], owner: str | None) -> None:
    """다른 작업이 빌드를 복사하고 있거나, 실행 태스크가 그 빌드를 읽고 있을 수 있습니다."""
    build = work / "out" / "build"
    staging = build / "0123456789abcdef.tmp-31337"
    staging.mkdir(parents=True)
    write(work / "out" / "plan.out.log")
    if owner is not None:
        write(build / OWNER_FILENAME, owner)

    with pytest.raises(ClusterError, match=r"The output folder is not empty: .* \(build\)"):
        plan(work, job_id=2)
    assert builds == [] and staging.is_dir()

    plan(work, job_id=2, force=True)
    assert (build / OWNER_FILENAME).read_text(encoding="utf-8") == "2\n"
    assert staging.is_dir()


def test_only_one_of_two_jobs_claims_the_same_folder(tmp_path: Path) -> None:
    first, second = BuildFolder(tmp_path, 1), BuildFolder(tmp_path, 2)
    assert first.is_usable() and second.is_usable()
    assert first.claim(force=False)
    assert not second.claim(force=False)
    assert first.claim(force=False)


# =============================================================================
# 명령행
# =============================================================================


@pytest.fixture
def node_uju(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """노드의 uju 가 출력하는 버전입니다. 목록의 값을 바꾸면 다음 호출부터 그 버전입니다."""
    version = [uju.__version__]
    monkeypatch.setattr(taskrun, "read_uju_version", lambda exe: version[0])
    return version


def main(work: Path) -> int:
    command = ["plan", str(work), "--out", str(work / "out"), "--pieces", "1", "--job", "1", "--uju-exe", "uju"]
    return taskrun.main(command)


def test_the_result_is_one_line_the_agent_reads(work: Path, builds: list[Path], node_uju, capsys) -> None:
    assert main(work) == 0
    last = capsys.readouterr().out.splitlines()[-1]
    assert last.startswith(taskrun.RESULT_PREFIX)
    assert json.loads(last.removeprefix(taskrun.RESULT_PREFIX))["slices"] == [[0, 10]]


def test_a_failure_is_reported_like_uju(work: Path, builds: list[Path], node_uju, capsys) -> None:
    (work / "uju.toml").unlink()
    assert main(work) == 1
    captured = capsys.readouterr()
    assert captured.err.startswith("[failed] The work folder has no uju.toml")
    assert taskrun.RESULT_PREFIX not in captured.out


@pytest.mark.parametrize(
    ("version", "shown"), [("0.38.0", "the node's uju 0.38.0"), ("", "the node's uju (version unreadable)")]
)
def test_plan_needs_the_same_uju_as_the_node(
    work: Path, builds: list[Path], node_uju: list[str], capsys, version: str, shown: str
) -> None:
    node_uju[0] = version
    assert main(work) == 1
    assert shown in capsys.readouterr().err
    assert builds == []
