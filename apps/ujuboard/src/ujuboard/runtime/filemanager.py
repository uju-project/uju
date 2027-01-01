"""폴더를 이 PC 의 파일 탐색기로 엽니다."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from ..errors import BoardError


def open_in_file_manager(folder: Path) -> None:
    """폴더를 열고, 연 프로그램이 끝나기를 기다리지 않습니다. 열지 못하면 `BoardError` 입니다."""
    try:
        if sys.platform == "win32":
            os.startfile(folder)
        else:
            opener = "open" if sys.platform == "darwin" else "xdg-open"
            devnull = subprocess.DEVNULL
            subprocess.Popen(
                [opener, str(folder)], stdin=devnull, stdout=devnull, stderr=devnull, start_new_session=True
            )
    except OSError as error:
        raise BoardError(
            f"Could not open the folder: {folder} ({error}). Copy the path and open it in your file manager."
        ) from error
