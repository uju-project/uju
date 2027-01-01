"""빌드가 끝까지 갔다는 표식인 `build.done.json` 을 읽고 씁니다.

`main.py` 는 C 라이브러리보다 먼저 쓰므로 `main.py` 만 보고는 도중에 중단한 빌드를 구별할 수 없습니다. 빌드는 첫 파일을
쓰기 전에 표식을 지우고 모든 파일을 쓴 뒤에 다시 씁니다. 표식이 없는 폴더는 실행하지
않습니다(:func:`uju.build.layout.rejection`).
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from uju.fileformat import check_format_version, read_document, write_document

MARKER_FILENAME = "build.done.json"
#: 표식의 형식 버전입니다. 키를 빼거나 뜻을 바꾸면 올리고, 키를 더할 때는 올리지 않습니다.
MARKER_FORMAT_VERSION = 1


def marker_path(build_dir: str | Path) -> Path:
    return Path(build_dir) / MARKER_FILENAME


def clear(build_dir: str | Path) -> None:
    """표식을 지웁니다. 빌드가 폴더에 첫 파일을 쓰기 전에 부릅니다."""
    marker_path(build_dir).unlink(missing_ok=True)


def write(build_dir: str | Path, fields: Mapping[str, object]) -> Path:
    """표식을 씁니다. 빌드가 모든 파일을 쓴 뒤에 부릅니다. `fields` 는 빌드의 출처입니다."""
    return write_document(marker_path(build_dir), MARKER_FORMAT_VERSION, fields)


def read(build_dir: str | Path) -> dict[str, object]:
    """표식을 읽습니다. 없거나 읽을 수 없으면 빈 사전입니다."""
    return read_document(marker_path(build_dir))


def build_command(build_dir: str | Path) -> str:
    """이 폴더를 다시 빌드하는 명령입니다."""
    from uju import config

    return f"uv run uju -C {config.app_root()} build {Path(build_dir)}"


def incomplete_message(build_dir: str | Path) -> str | None:
    """빌드가 끝나지 않은 폴더이면 이유와 다시 빌드할 명령입니다. 끝난 폴더이면 `None` 입니다."""
    path = marker_path(build_dir)
    if path.is_file():
        reason = check_format_version(read(build_dir), MARKER_FORMAT_VERSION, path)
    else:
        reason = f"The build in this folder did not finish (no completion marker {MARKER_FILENAME}): {Path(build_dir)}"
    if reason is None:
        return None
    return (
        f"{reason}\n"
        f"  → Run {build_command(build_dir)} again. The marker is written only when the build runs to the end."
    )
