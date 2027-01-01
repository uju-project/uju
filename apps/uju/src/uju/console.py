"""uju 가 출력하는 글의 인코딩을 정하고, 터미널에 보이는 폭을 셉니다.

uju 는 UTF-8 로 출력합니다. 실행 로그 `run.log` 도 UTF-8 입니다. 환경변수 `PYTHONIOENCODING` 이 있으면 그 값을 쓰고,
하위 프로세스에도 같은 값을 넘겨 한 출력에 두 인코딩이 섞이지 않게 합니다.

PowerShell 은 명령의 출력을 `[Console]::OutputEncoding` 으로 읽습니다. 한국어 Windows 에서 이 값은 cp949 라서, UTF-8 로
바꾸지 않으면 한글이 깨집니다.

    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    Get-Content run.log -Encoding UTF8
"""

from __future__ import annotations

import os
import sys
import unicodedata
from collections.abc import Mapping

CONSOLE_ENCODING = "utf-8"

#: 파이썬이 표준 입출력의 인코딩을 읽는 환경변수입니다. 값은 `<인코딩>[:<오류 처리>]` 입니다.
IO_ENCODING_ENV = "PYTHONIOENCODING"


def requested_io_encoding(env: Mapping[str, str] = os.environ) -> str | None:
    """`PYTHONIOENCODING` 의 값입니다. 파이썬처럼 빈 값은 정하지 않은 것으로 봅니다."""
    return env.get(IO_ENCODING_ENV, "").strip() or None


def configure_console() -> None:
    """이 프로세스의 stdout 과 stderr 를 UTF-8 로 바꿉니다. `PYTHONIOENCODING` 이 정한 인코딩은 그대로 둡니다.

    인코딩에 없는 글자는 `?` 로 출력합니다. 파이썬의 기본값은 예외라서, cp949 에 없는 글자 하나가 명령을 끝낼 수
    있습니다. `PYTHONIOENCODING` 에 오류 처리까지 적었으면 그것도 그대로 둡니다.
    """
    requested = requested_io_encoding()
    if requested is None:
        settings = {"encoding": CONSOLE_ENCODING, "errors": "replace"}
    elif requested.partition(":")[2].strip():
        return
    else:
        settings = {"errors": "replace"}
    for stream in (sys.stdout, sys.stderr):
        # 다른 객체로 바꾼 스트림(노트북, 테스트)에는 `reconfigure` 가 없습니다.
        if reconfigure := getattr(stream, "reconfigure", None):
            reconfigure(**settings)


def child_io_env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """하위 파이썬 프로세스가 이 프로세스와 같은 인코딩으로 출력하게 하는 환경변수입니다."""
    env = dict(os.environ if base is None else base)
    return env | {IO_ENCODING_ENV: requested_io_encoding(env) or CONSOLE_ENCODING}


def display_width(text: str) -> int:
    """터미널에 보이는 폭입니다. 한글 같은 전각 글자는 두 칸입니다."""
    return sum(2 if unicodedata.east_asian_width(char) in "WF" else 1 for char in text)
