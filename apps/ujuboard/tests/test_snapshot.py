"""모델 폴더를 캐시에 복사해 색인과 좌표를 만듭니다. 모델 폴더에는 아무것도 쓰지 않습니다."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest
from boards import MODEL, PACKAGE, WorkFolder

from uju.build.layout import RUNNER_FILENAME
from ujuboard import settings as board_settings
from ujuboard.errors import BoardError
from ujuboard.runtime import snapshot


def _tree(folder: Path) -> dict[Path, float]:
    return {path: path.stat().st_mtime for path in folder.rglob("*")}


def test_the_copy_has_an_index_and_the_model_folder_is_unchanged(work: WorkFolder) -> None:
    before = _tree(work.model_dir)
    built = []

    model = snapshot.prepare(work.model_dir, on_build=built.append)

    assert _tree(work.model_dir) == before
    assert (model.model_dir, model.package, model.version) == (work.model_dir, PACKAGE, "1.0")
    assert built == [model.folder] and model.folder.parent == board_settings.cache_root()
    assert model.folder.name.startswith(f"{PACKAGE}-1.0-")
    for file in (f"{PACKAGE}/__init__.py", "index/build.json", "board/positions.jsonl", snapshot.MARKER_NAME):
        assert (model.folder / file).is_file(), file


def test_the_same_model_uses_the_same_copy(work: WorkFolder) -> None:
    first = snapshot.prepare(work.model_dir)
    built = []
    assert snapshot.prepare(work.model_dir, on_build=built.append) == first
    assert built == []


def test_a_changed_model_gets_another_copy(work: WorkFolder) -> None:
    """버전을 그대로 두고 내용만 바꾼 폴더도 다른 모델입니다."""
    first = snapshot.prepare(work.model_dir)
    assert not snapshot.is_outdated(first)

    work.write_model(a="2.0")

    assert snapshot.is_outdated(first)
    second = snapshot.prepare(work.model_dir)
    assert second.digest != first.digest and second.folder != first.folder
    assert first.folder.is_dir()


def test_settings_that_change_the_index_get_another_copy(work: WorkFolder) -> None:
    first = snapshot.prepare(work.model_dir)
    second = snapshot.prepare(work.model_dir, run_inputs={"num_scenarios": 4})
    assert second.digest == first.digest and second.folder != first.folder


def test_an_unfinished_copy_is_built_again(work: WorkFolder) -> None:
    model = snapshot.prepare(work.model_dir)
    (model.folder / snapshot.MARKER_NAME).unlink()
    (model.folder / "stray.txt").touch()

    snapshot.prepare(work.model_dir)

    assert (model.folder / snapshot.MARKER_NAME).is_file() and not (model.folder / "stray.txt").exists()


def test_a_copy_of_another_format_is_built_again(work: WorkFolder) -> None:
    marker = snapshot.prepare(work.model_dir).folder / snapshot.MARKER_NAME
    current = f'"format": {snapshot.FORMAT}'
    marker.write_text(marker.read_text(encoding="utf-8").replace(current, '"format": 0'), encoding="utf-8")

    snapshot.prepare(work.model_dir)

    assert current in marker.read_text(encoding="utf-8")


def test_a_failed_build_leaves_nothing(work: WorkFolder) -> None:
    """모델 코드의 예외를 그대로 발생시키고, 만들다 만 사본과 import 한 모듈을 남기지 않습니다."""
    work.write_model(f"import missing_module\n{MODEL}")

    with pytest.raises(ModuleNotFoundError):
        snapshot.prepare(work.model_dir)

    assert not list(board_settings.cache_root().glob("*"))
    assert PACKAGE not in sys.modules


def test_old_copies_are_removed(tmp_path) -> None:
    """지금 연 사본과 최근에 연 사본, 다른 보드가 만들고 있는 임시 폴더는 남깁니다."""
    copies = [tmp_path / f"m-{number}" for number in range(snapshot.KEEP_RECENT + 3)]
    for number, copy in enumerate(copies):
        copy.mkdir()
        (copy / snapshot.MARKER_NAME).touch()
        os.utime(copy / snapshot.MARKER_NAME, (1000 + number, 1000 + number))
    abandoned, building = tmp_path / "m-8.tmp-1", tmp_path / "m-9.tmp-2"
    abandoned.mkdir()
    os.utime(abandoned, (0, 0))
    building.mkdir()

    removed = snapshot.prune(tmp_path, keep=copies[0])

    assert set(removed) == {*copies[1:3], abandoned}
    assert set(tmp_path.iterdir()) == {copies[0], *copies[3:], building}


# =============================================================================
# 모델 폴더
# =============================================================================
def test_the_model_folder_comes_from_uju_toml(work: WorkFolder) -> None:
    """`uju run` 과 같은 순서로 찾습니다. `[model] path` 가 작업 폴더의 모델 패키지보다 앞섭니다."""
    assert snapshot.resolve_model_folder() == work.model_dir

    work.model_dir.rename(work.root / "moved")
    with pytest.raises(BoardError, match="Model folder not found"):
        snapshot.resolve_model_folder()


def test_a_work_folder_without_a_model_says_what_to_pass(tmp_path) -> None:
    with pytest.raises(BoardError, match="There is no model to open: no --model"):
        snapshot.resolve_model_folder()


def test_a_folder_without_a_package_is_refused(work: WorkFolder) -> None:
    for folder, message in (
        (work.root / "nowhere", "Model folder not found"),
        (work.tables, "Model package not found"),
        (work.model_dir / PACKAGE, "Model package not found"),
    ):
        with pytest.raises(BoardError, match=message):
            snapshot.prepare(folder)


def test_a_build_folder_is_refused(work: WorkFolder) -> None:
    (work.model_dir / "index").mkdir()
    (work.model_dir / "index" / "build.json").write_text("{}", encoding="utf-8")
    (work.model_dir / RUNNER_FILENAME).touch()
    with pytest.raises(BoardError, match="This is a build folder"):
        snapshot.prepare(work.model_dir)


def test_two_packages_in_a_folder_are_refused(work: WorkFolder) -> None:
    other = work.model_dir / "othermodel" / "__init__.py"
    other.parent.mkdir()
    other.write_bytes(work.model_file.read_bytes())
    with pytest.raises(BoardError, match=f"More than one model package: .*: {PACKAGE}, othermodel"):
        snapshot.prepare(work.model_dir)
