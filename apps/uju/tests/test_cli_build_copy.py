"""모델 패키지를 빌드 폴더에 복사할 때, 내용이 같은 파일은 다시 쓰지 않습니다.

파이썬의 바이트코드 캐시(`__pycache__`)는 소스 파일의 수정 시각과 크기가 바뀌면 다시 컴파일합니다.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from uju import modelpackage
from uju.build import files
from uju.build.files import copy_model_files


def _package(root: Path, name: str, files: dict[str, str]) -> Path:
    """모델 패키지 하나를 만들고 경로를 반환합니다."""
    package = root / name
    (package / "sub").mkdir(parents=True, exist_ok=True)
    for relative, text in files.items():
        (package / relative).write_text(text, encoding="utf-8")
    return package


def test_an_unchanged_file_keeps_its_mtime(tmp_path, capsys) -> None:
    """수정 시각이 그대로이므로 그 파일의 바이트코드 캐시를 계속 씁니다."""
    source = _package(
        tmp_path / "src",
        "mymodel",
        {"__init__.py": "X = 1\n", "sub/leaf.py": "Y = 2\n"},
    )
    build = tmp_path / "build"

    copy_model_files(source, build, "mymodel")
    copied = build / "mymodel" / "__init__.py"
    leaf = build / "mymodel" / "sub" / "leaf.py"
    before = (copied.stat().st_mtime_ns, leaf.stat().st_mtime_ns)

    copy_model_files(source, build, "mymodel")
    capsys.readouterr()

    assert (copied.stat().st_mtime_ns, leaf.stat().st_mtime_ns) == before


def test_a_changed_file_is_copied(tmp_path, capsys) -> None:
    """내용이 바뀐 파일은 다시 복사합니다."""
    source = _package(tmp_path / "src", "mymodel", {"__init__.py": "X = 1\n"})
    build = tmp_path / "build"
    copy_model_files(source, build, "mymodel")

    (source / "__init__.py").write_text("X = 2\n", encoding="utf-8")
    copy_model_files(source, build, "mymodel")
    capsys.readouterr()

    assert (build / "mymodel" / "__init__.py").read_text(encoding="utf-8") == "X = 2\n"


def test_same_size_different_bytes_is_still_copied(tmp_path, capsys) -> None:
    """크기가 같아도 내용을 비교합니다."""
    source = _package(tmp_path / "src", "mymodel", {"__init__.py": "X = 1\n"})
    build = tmp_path / "build"
    copy_model_files(source, build, "mymodel")

    (source / "__init__.py").write_text("X = 9\n", encoding="utf-8")
    copy_model_files(source, build, "mymodel")
    capsys.readouterr()

    assert (build / "mymodel" / "__init__.py").read_text(encoding="utf-8") == "X = 9\n"


def test_the_source_cache_is_not_copied(tmp_path, capsys) -> None:
    """원본의 `__pycache__` 는 가져오지 않습니다."""
    source = _package(tmp_path / "src", "mymodel", {"__init__.py": "X = 1\n"})
    (source / "__pycache__").mkdir()
    (source / "__pycache__" / "stale.pyc").write_bytes(b"stale")

    build = tmp_path / "build"
    copy_model_files(source, build, "mymodel")
    capsys.readouterr()

    assert not (build / "mymodel" / "__pycache__").exists()


def test_a_subpackage_turned_module_leaves_no_orphan(tmp_path, capsys) -> None:
    """원본에서 하위 패키지를 모듈로 바꾸고 같은 폴더에 다시 복사하면 이전 패키지를 지웁니다.

    남아 있으면 파이썬이 모듈 `rmod.py` 보다 패키지 `rmod/` 를 먼저 import 합니다. 바이트코드 캐시(`__pycache__`)는
    지우지 않습니다.
    """
    source = _package(tmp_path / "src", "mymodel", {"__init__.py": "from .rmod import BASE\n", "keep.py": "K = 1\n"})
    (source / "rmod").mkdir()
    (source / "rmod" / "__init__.py").write_text("BASE = 0.03\n", encoding="utf-8")
    (source / "gone.py").write_text("G = 1\n", encoding="utf-8")
    build = tmp_path / "build"
    copy_model_files(source, build, "mymodel")

    # 앞 빌드가 남긴 캐시입니다.
    cache = build / "mymodel" / "__pycache__"
    cache.mkdir()
    (cache / "keep.cpython-312.pyc").write_bytes(b"keep")

    shutil.rmtree(source / "rmod")
    (source / "rmod.py").write_text("BASE = 0.04\n", encoding="utf-8")
    (source / "gone.py").unlink()
    copy_model_files(source, build, "mymodel")
    capsys.readouterr()

    package = build / "mymodel"
    assert not (package / "rmod").exists()
    assert (package / "rmod.py").read_text(encoding="utf-8") == "BASE = 0.04\n"
    assert not (package / "gone.py").exists()
    assert (cache / "keep.cpython-312.pyc").is_file()
    assert modelpackage.hash_sources(package) == modelpackage.hash_sources(source)


def test_a_copy_that_differs_from_the_source_stops_the_build(tmp_path, capsys, monkeypatch) -> None:
    """복사한 사본의 지문이 원본과 다르면 어느 파일인지 적고 중단합니다."""
    source = _package(tmp_path / "src", "mymodel", {"__init__.py": "X = 1\n"})
    build = tmp_path / "build"
    monkeypatch.setattr(files, "_copy_if_changed", lambda src, dst: None)
    with pytest.raises(RuntimeError, match="removed  __init__.py"):
        copy_model_files(source, build, "mymodel")
