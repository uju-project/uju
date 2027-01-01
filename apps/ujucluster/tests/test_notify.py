"""작업이 끝났을 때 보내는 메일을 확인합니다."""

from __future__ import annotations

from typing import Self

import pytest
from fakecluster import ADMIN, ALICE, exited

from ujucluster.coordinator import mail
from ujucluster.coordinator.notices import MAX_ATTEMPTS
from ujucluster.settings import CoordinatorSettings

JOB = {
    "id": 12,
    "name": "202602",
    "owner": "corp\\alice",
    "label": "Finished (some policies failed)",
    "hpc_label": "Finished",
    "work_dir": "\\\\server\\work\\202602",
    "out_dir": "\\\\server\\work\\202602\\out",
    "message": "",
    "runs_total": 4,
    "runs_done": 4,
}

SETTINGS = CoordinatorSettings(
    smtp_host="mail",
    smtp_port=587,
    smtp_starttls=True,
    mail_from="ujucluster@corp.example",
    mail_domain="corp.example",
    public_url="https://HEAD01/ujucluster/",
)


def _unreachable(_job: dict) -> None:
    raise OSError("refused")


def test_a_notice_is_sent_once_after_the_job_ends(one_node) -> None:
    one_node.configure(notify=True)
    deliver = one_node.coordinator.notices.deliver
    job = one_node.submit(merge=False, notify=True)
    quiet = one_node.submit(work_dir="/share/work/202603")
    sent: list[dict] = []
    assert deliver(sent.append) == 0
    one_node.beat("NODE01", exited(one_node.split("NODE01", (0, 10))))
    one_node.coordinator.jobs.cancel(ALICE, quiet["id"])

    assert deliver(_unreachable) == 0
    assert deliver(sent.append) == 0  # 실패하면 1분 뒤에 다시 보냅니다.
    one_node.clock.advance(61)
    assert deliver(sent.append) == 1
    assert deliver(sent.append) == 0
    assert [(item["id"], item["state"]) for item in sent] == [(job["id"], "finished")]


def test_a_notice_that_keeps_failing_is_given_up(cluster) -> None:
    cluster.configure(notify=True)
    job = cluster.submit(notify=True)
    cluster.coordinator.jobs.cancel(ALICE, job["id"])
    for _ in range(MAX_ATTEMPTS + 2):
        cluster.coordinator.notices.deliver(_unreachable)
        cluster.clock.advance(60 * 2**MAX_ATTEMPTS)
    [failed] = [row for row in cluster.coordinator.audit_events(ADMIN) if row["event"] == "notify_failed"]
    assert failed["detail"] == f"Gave up after {MAX_ATTEMPTS} failures: refused"


@pytest.mark.parametrize("owner", ["corp\\alice", "alice@corp.local"])
def test_the_address_is_the_user_name_at_the_mail_domain(owner) -> None:
    assert mail.address_of(owner, "corp.example") == "alice@corp.example"


def test_the_mail_has_the_state_paths_and_link() -> None:
    message = mail.compose(SETTINGS, JOB)
    assert message["To"] == "alice@corp.example"
    assert message["Subject"] == "[ujucluster] Job 12 202602: Finished (some policies failed)"
    body = message.get_content()
    assert "\\\\server\\work\\202602\\out" in body
    assert "https://HEAD01/ujucluster/#/jobs/12" in body
    assert "4/4" in body


def test_the_mail_goes_through_the_smtp_server(monkeypatch) -> None:
    calls: list[tuple] = []

    class FakeSmtp:
        def __init__(self, host: str, port: int, timeout: float) -> None:
            calls.append(("connect", host, port))

        def __enter__(self) -> Self:
            return self

        def __exit__(self, *_error: object) -> None:
            pass

        def starttls(self) -> None:
            calls.append(("starttls",))

        def send_message(self, message) -> None:
            calls.append(("send", message["To"]))

    monkeypatch.setattr(mail.smtplib, "SMTP", FakeSmtp)
    mail.send(SETTINGS, JOB)
    assert calls == [("connect", "mail", 587), ("starttls",), ("send", "alice@corp.example")]
