"""조정자에 요청하는 `ujucluster` 명령을 실제 HTTP 서버로 실행합니다."""

from __future__ import annotations

import getpass
import io
import json
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from fakecluster import ADMIN, ALICE, Cluster, exited, plan_result

from ujucluster.cli import node_cmd, submit_cmd
from ujucluster.cli.main import main
from ujucluster.settings import CONFIG_NAME

#: 명령을 실행하고 종료 코드를 반환하는 함수입니다.
Command = Callable[..., int]


@pytest.fixture
def run_as(server: str, tmp_path: Path) -> Callable[[str], Command]:
    """계정마다 설정 파일을 만들고, 그 계정으로 `ujucluster` 를 실행하는 함수를 반환합니다."""

    def user(account: str) -> Command:
        folder = tmp_path / account.replace("\\", "_")
        folder.mkdir()
        (folder / CONFIG_NAME).write_text(
            f"format_version = 1\n[client]\nurl = '{server}'\nauth = 'header'\nuser = '{account}'\n", encoding="utf-8"
        )
        return lambda *args: main(["-C", str(folder), *args])

    return user


@pytest.fixture
def alice(run_as) -> Command:
    return run_as(ALICE)


@pytest.fixture
def admin(run_as) -> Command:
    return run_as(ADMIN)


# =============================================================================
# 작업
# =============================================================================


def test_a_user_follows_a_job_with_commands(one_node: Cluster, alice: Command, capsys) -> None:
    assert alice("submit", "/share/work/a", "--node-count", "1", "--json") == 0
    job = json.loads(capsys.readouterr().out)["job"]
    assert job["state"] == "queued"
    assert alice("jobs") == 0
    listing = capsys.readouterr().out
    assert "Queued" in listing and "corp\\alice" in listing
    assert alice("show", "1") == 0
    assert "plan 0" in capsys.readouterr().out
    assert alice("modify", "1", "--priority", "highest") == 0
    assert "priority Highest" in capsys.readouterr().out
    assert alice("cancel", "1") == 0
    assert "[done] Job 1 a: Canceled" in capsys.readouterr().out
    assert alice("modify", "1", "--priority", "Lowest") == 1
    assert "has already ended" in capsys.readouterr().err
    assert alice("requeue", "1") == 0
    assert alice("resubmit", "1", "--out", "/share/work/b") == 0
    assert "outputs /share/work/b" in capsys.readouterr().out
    assert alice("show", "999") == 1
    assert "999" in capsys.readouterr().err


def test_show_log_prints_the_output_of_each_task(one_node: Cluster, alice: Command, capsys) -> None:
    job = one_node.submit()
    one_node.beat("NODE01", exited(one_node.assigned("NODE01"), 1, log_tail="[failed] No model found to run\n"))
    assert alice("show", str(job["id"])) == 0
    assert "--- plan 0" not in capsys.readouterr().out
    assert alice("show", str(job["id"]), "--log") == 0
    assert "\n--- plan 0 (NODE01) ---\n[failed] No model found to run\n" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("toml", "out", "warned"),
    [
        ("out_dir = 'data/runs'", None, True),
        ("out_dir = 'out'", None, False),
        ("", None, False),
        ("out_dir = 'data/runs'", "data/runs", False),
    ],
    ids=["another-folder", "the-default", "no-out_dir", "explicit-out"],
)
def test_submit_says_that_out_dir_of_uju_toml_is_not_used(
    one_node: Cluster, alice: Command, tmp_path: Path, capsys, toml: str, out: str | None, warned: bool
) -> None:
    """`uju run` 은 `[run] out_dir` 에 쓰지만 작업의 산출물 폴더는 언제나 `<작업 폴더>/out` 이 기본값입니다."""
    work = tmp_path / "work"
    work.mkdir()
    (work / "uju.toml").write_text(f"[run]\n{toml}\n", encoding="utf-8")
    options = ["--out", str(work / out)] if out else []
    assert alice("submit", str(work), "--node-count", "1", *options) == 0
    captured = capsys.readouterr()
    assert f"\n  outputs {work / (out or 'out')}\n" in captured.out
    if warned:
        configured = work / "data" / "runs"
        assert f"[warning] Outputs go to {work / 'out'}. [run] out_dir ({configured})" in captured.err
        assert f"run `ujucluster cancel 1` and submit again with --out '{configured}'" in captured.err
    else:
        assert "out_dir" not in captured.err


def test_a_work_folder_given_as_the_config_folder_is_named(tmp_path: Path, capsys) -> None:
    """`uju -C 작업폴더` 처럼 적은 사용자에게 작업 폴더에 설정을 만들라고 안내하지 않습니다."""
    (tmp_path / "uju.toml").write_text("[run]\n", encoding="utf-8")
    assert main(["-C", str(tmp_path), "submit", str(tmp_path), "--node-count", "1"]) == 1
    err = capsys.readouterr().err
    assert "is a work folder that holds uju.toml" in err and "config init" not in err


# =============================================================================
# submit --wait
# =============================================================================


@pytest.mark.parametrize(
    ("plan_code", "run_code", "exit_code", "out", "err"),
    [
        (0, 0, 0, ["[done] Job 1 a: Finished (", "\n  outputs /share/a/out\n"], []),
        (
            0,
            3,
            3,
            ["[done] Job 1 a: Finished (some policies failed)", "\n  outputs /share/a/out\n"],
            ["[warning] Some policies failed in job 1", "ujucluster retry 1"],
        ),
        (
            1,
            0,
            1,
            [],
            ["[failed] Job 1 a: Failed", "Splitting into pieces failed: The work folder has no", "show 1 --log"],
        ),
    ],
    ids=["finished", "partial", "failed"],
)
def test_submit_wait_ends_with_the_result_of_the_job(
    one_node: Cluster, alice: Command, monkeypatch, capsys, plan_code, run_code, exit_code, out, err
) -> None:
    def finish_tasks(_seconds: float) -> None:
        plan = one_node.assigned("NODE01")
        if plan_code:
            failure = "[failed] The work folder has no uju.toml: /share/a/uju.toml\n"
            one_node.beat("NODE01", exited(plan, plan_code, log_tail=failure))
            return
        run = one_node.assigned("NODE01", exited(plan, result=plan_result([0, 10])))
        merge = one_node.assigned("NODE01", exited(run, run_code))
        one_node.beat("NODE01", exited(merge))

    monkeypatch.setattr(submit_cmd.time, "sleep", finish_tasks)
    assert alice("submit", "/share/a", "--node-count", "1", "--wait") == exit_code
    captured = capsys.readouterr()
    for text in out:
        assert text in captured.out
    for text in err:
        assert text in captured.err
    assert ("[failed]" in captured.err) == (exit_code == 1) == ("[done]" not in captured.out)


@pytest.mark.parametrize("options", [[], ["--json"]])
def test_ctrl_c_during_submit_wait_says_that_the_job_continues(
    one_node: Cluster, alice: Command, monkeypatch, capsys, options: list[str]
) -> None:
    def interrupt(_seconds: float) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(submit_cmd.time, "sleep", interrupt)
    assert alice("submit", "/share/a", "--node-count", "1", "--wait", *options) == 130
    captured = capsys.readouterr()
    assert captured.err.splitlines()[-3:] == [
        "[failed] Stopped waiting on Ctrl-C. The job is not canceled and continues on the coordinator.",
        "  Check the state: `ujucluster show 1`",
        "  Cancel: `ujucluster cancel 1`",
    ]
    if options:
        assert captured.out == ""
    assert one_node.job(1)["state"] == "queued"


# =============================================================================
# 자격 증명
# =============================================================================


class Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def test_a_job_without_a_credential_says_how_to_register_it(
    cluster: Cluster, alice: Command, monkeypatch, capsys
) -> None:
    cluster.add_node("NODE01")
    assert alice("submit", "/share/a", "--node-count", "1") == 0
    assert "→ Register the credential with `ujucluster creds set`." in capsys.readouterr().err
    assert alice("creds", "show") == 0
    assert "has no credential" in capsys.readouterr().out

    monkeypatch.setattr(sys, "stdin", io.StringIO("pw\n"))
    assert alice("creds", "set", "--password-stdin") == 0
    assert "on 1 node" in capsys.readouterr().out
    assert cluster.job(1)["state"] == "queued"
    assert cluster.password_of("NODE01", cluster.assigned("NODE01")) == "pw"

    assert alice("creds", "show") == 0
    assert "corp\\alice: valid" in capsys.readouterr().out
    assert alice("creds", "delete") == 0
    assert "[done] Deleted the credential of CORP\\alice." in capsys.readouterr().out


def test_creds_set_names_the_account_whose_password_it_reads(
    cluster: Cluster, alice: Command, monkeypatch, capsys
) -> None:
    cluster.add_node("NODE01")
    prompts: list[str] = []
    answers = ["pw", "pw", "pw", "typo"]
    monkeypatch.setattr(getpass, "getpass", lambda prompt: prompts.append(prompt) or answers.pop(0))
    monkeypatch.setattr(sys, "stdin", Terminal())
    assert alice("creds", "set") == 0
    assert prompts[0] == f"Domain password of {ALICE}: "
    assert "it is not a new password" in capsys.readouterr().out
    assert alice("creds", "set") == 1
    assert "[failed] The two passwords differ." in capsys.readouterr().err


def test_creds_set_without_a_terminal_points_to_password_stdin(alice: Command, monkeypatch, capsys) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO("pw\n"))
    assert alice("creds", "set") == 1
    err = capsys.readouterr().err
    assert "[failed] stdin is not a terminal" in err and "--password-stdin" in err


# =============================================================================
# 노드
# =============================================================================


def test_an_admin_manages_the_nodes(cluster: Cluster, alice: Command, admin: Command, capsys) -> None:
    cluster.add_node("NODE01", approve=False)
    cluster.add_node("NODE02")
    assert alice("node", "approve", "NODE01") == 1
    assert "Only an admin" in capsys.readouterr().err
    assert admin("node", "approve", "node01") == 0
    assert "[done] Node NODE01: Available" in capsys.readouterr().out
    assert admin("node", "drain", "node01,NODE02", "--wait") == 0
    assert "[done] 2 nodes are offline." in capsys.readouterr().out
    assert admin("node", "online", "NODE01") == 0
    assert admin("node", "remove", "NODE02") == 0
    capsys.readouterr()
    assert alice("nodes") == 0
    listing = capsys.readouterr().out
    assert "NODE01" in listing and "NODE02" not in listing
    assert admin("audit", "--json") == 0
    events = {row["event"] for row in json.loads(capsys.readouterr().out)["audit"]}
    assert {"node_enroll", "node_approve", "node_state", "node_remove"} <= events


def test_ctrl_c_during_drain_wait_says_that_draining_continues(
    one_node: Cluster, admin: Command, monkeypatch, capsys
) -> None:
    def interrupt(_seconds: float) -> None:
        raise KeyboardInterrupt

    one_node.submit()
    one_node.assigned("NODE01")
    monkeypatch.setattr(node_cmd.time, "sleep", interrupt)
    assert admin("node", "drain", "NODE01", "--wait") == 130
    assert "[failed] Stopped waiting on Ctrl-C. Drained nodes go offline" in capsys.readouterr().err
    assert one_node.status("NODE01") == "draining"
