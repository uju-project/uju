"""명령 모듈들이 함께 쓰는 함수입니다. 조정자 클라이언트를 만들고, 표와 시각과 작업의 요약을 출력합니다."""

from __future__ import annotations

import argparse
import datetime as dt

from uju.cli import output
from uju.console import display_width

from ..client import Client
from ..settings import load


def client_from(args: argparse.Namespace) -> Client:
    """설정 파일의 `[client]` 로 조정자 클라이언트를 만듭니다."""
    settings = load(args.app_dir).client
    return Client(settings.url, auth=settings.auth, user=settings.user)


def add_job_id_argument(parser: argparse.ArgumentParser, help_text: str = "Job ID") -> None:
    """작업 번호 인자를 추가합니다."""
    parser.add_argument("job_id", type=int, metavar="JOB_ID", help=help_text)


def when(timestamp: float | None) -> str:
    """유닉스 시각(초)을 이 컴퓨터의 시간대로 `MM-DD HH:MM` 처럼 씁니다. 없으면 `-` 입니다."""
    if not timestamp:
        return "-"
    return dt.datetime.fromtimestamp(timestamp, tz=dt.UTC).astimezone().strftime("%m-%d %H:%M")


def table(headers: list[str], rows: list[list[object]]) -> str:
    """고정폭 표를 만듭니다. 열의 너비는 터미널에 표시되는 너비로 맞춥니다."""
    lines = [headers, *([str(value) for value in row] for row in rows)]
    widths = [max(map(display_width, column)) for column in zip(*lines, strict=True)]
    lines.insert(1, ["-" * width for width in widths])
    return "\n".join(
        "  ".join(value + " " * (width - display_width(value)) for value, width in zip(line, widths, strict=True))
        for line in lines
    ).rstrip()


def progress_text(job: dict) -> str:
    """끝난 구간의 수와, 실행 중인 구간의 진행까지 더한 백분율입니다. 아직 나누지 않았으면 `-` 입니다."""
    if not job["runs_total"]:
        return "-"
    percent = "" if job["percent"] is None else f", {job['percent']}%"
    return f"{job['runs_done']}/{job['runs_total']}{percent}"


def job_summary(job: dict) -> str:
    """작업 하나를 `Job 12 이름: 상태 (pieces 3/8)` 처럼 한 줄로 씁니다."""
    return f"Job {job['id']} {job['name']}: {job['label']} (pieces {progress_text(job)})"


def with_out_dir(job: dict) -> str:
    """작업의 요약과 결과를 쓰는 폴더입니다."""
    return f"{job_summary(job)}\n  outputs {job['out_dir']}"


def post_job_action(args: argparse.Namespace, action: str) -> int:
    """작업의 동작(`cancel`, `requeue`, `retry`)을 조정자에 요청하고 작업의 요약을 출력합니다."""
    output.done(job_summary(client_from(args).post(f"/api/jobs/{args.job_id}/{action}")))
    return 0
