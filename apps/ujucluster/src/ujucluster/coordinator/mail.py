"""작업이 끝났을 때 소유자에게 보내는 메일입니다(HPC Pack 의 Notify on completion).

`[coordinator] smtp_host` 를 적었을 때만 보냅니다. 메일 주소는 소유자 계정(`DOMAIN\\user`)의 사용자 이름에 `mail_domain`
을 붙여 만듭니다. 메일에는 작업의 상태와 경로만 있고 로그나 자격 증명은 없습니다.
"""

from __future__ import annotations

import smtplib
from email.message import EmailMessage

from ..settings import CoordinatorSettings

#: 메일 서버와 통신하는 시간 한도(초)입니다.
SMTP_TIMEOUT = 30.0


def send(settings: CoordinatorSettings, job: dict) -> None:
    """설정의 SMTP 서버로 작업 하나의 완료 알림을 보냅니다."""
    message = compose(settings, job)
    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=SMTP_TIMEOUT) as smtp:
        if settings.smtp_starttls:
            smtp.starttls()
        smtp.send_message(message)


def compose(settings: CoordinatorSettings, job: dict) -> EmailMessage:
    """작업 하나(`ujucluster.coordinator.views.job_view`)의 완료 알림을 만듭니다."""
    message = EmailMessage()
    message["From"] = settings.mail_from
    message["To"] = address_of(job["owner"], settings.mail_domain)
    message["Subject"] = f"[ujucluster] Job {job['id']} {job['name']}: {job['label']}"
    lines = [
        f"Job {job['id']} ({job['name']}) has ended: {job['label']} ({job['hpc_label']})",
        "",
        f"Work folder: {job['work_dir']}",
        f"Output folder: {job['out_dir']}",
    ]
    if job["message"]:
        lines.append(f"Reason: {job['message']}")
    if job["runs_total"]:
        lines.append(f"Pieces: {job['runs_done']}/{job['runs_total']} done")
    if settings.public_url:
        lines += ["", f"Details: {settings.public_url.rstrip('/')}/#/jobs/{job['id']}"]
    lines += [
        "",
        (
            "This mail was sent by the ujucluster coordinator. Turn off the notification when submitting to stop "
            "receiving it."
        ),
    ]
    message.set_content("\n".join(lines))
    return message


def address_of(owner: str, mail_domain: str) -> str:
    """계정(`DOMAIN\\user` 또는 `user@upn`)을 메일 주소로 바꿉니다."""
    user = owner.rsplit("\\", 1)[-1].split("@", 1)[0]
    return f"{user}@{mail_domain}"
