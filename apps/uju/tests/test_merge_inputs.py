"""`uju merge` 에 샤드 기록이 없는 폴더를 주면 그 아래의 샤드를 모두 찾습니다.

`uju run --jobs` 의 `parts/` 에는 폴더 `parts/<워커>/<샤드>` 가 수백 개 있을 수 있어, `parts` 하나만 주어도 됩니다.
기록이 있는 폴더는 그 폴더가 샤드이므로 아래를 찾지 않습니다. `--keep-parts` 로 남은 안쪽 샤드를 두 번 더하지 않습니다.
"""

from __future__ import annotations

from pathlib import Path

from uju.run.manifest import MANIFEST_FILENAME
from uju.run.outputs import expand_inputs


def _manifest_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    (path / MANIFEST_FILENAME).write_text("{}", encoding="utf-8")
    return path


def test_a_folder_with_a_manifest_is_taken_as_is(tmp_path) -> None:
    part = _manifest_dir(tmp_path / "a")
    _manifest_dir(part / "parts" / "0" / "0")  # `--keep-parts` 로 남은 안쪽 샤드

    assert expand_inputs([part]) == [part]


def test_a_parts_root_expands_to_its_slices_in_numeric_order(tmp_path) -> None:
    parts = tmp_path / "parts"
    (parts / "0").mkdir(parents=True)
    (parts / "0" / "worker.log").write_bytes(b"")
    expected = [
        _manifest_dir(parts / "0" / "0"),
        _manifest_dir(parts / "0" / "2"),
        _manifest_dir(parts / "1" / "1"),
        _manifest_dir(parts / "1" / "10"),
        _manifest_dir(parts / "2" / "3"),
    ]
    (parts / "1" / "4").mkdir()  # 워커가 끝내지 못한 샤드에는 기록이 없습니다

    assert expand_inputs([parts]) == expected


def test_a_folder_without_any_manifest_is_left_for_the_reader_to_reject(tmp_path) -> None:
    """샤드를 찾지 못하면 준 폴더를 그대로 반환합니다. `read_manifest` 가 샤드 기록이 없다는 오류를 냅니다."""
    empty = tmp_path / "empty"
    empty.mkdir()

    assert expand_inputs([empty]) == [empty]
