"""빌드 폴더에 쓰는 파일입니다. 모델 패키지의 사본(`uju.build.files`)과 보드가 읽는 색인(`uju.build.index`)입니다."""

from __future__ import annotations

import json
import os

import pytest

from uju.analysis.analyzer import ModelAnalyzer
from uju.build.files import copy_model_files, write_text_if_changed
from uju.build.index import write_index
from uju.build.layout import INDEX_DIRNAME

MODEL_SOURCE = """from uju import Uju


class Model(Uju):
    @property
    def rate(self) -> float:
        return 0.03

    def cash(self, t: int) -> float:
        return self.rate * t
"""


# =============================================================================
# 파일 쓰기
# =============================================================================
def test_the_same_content_is_not_written_again(tmp_path) -> None:
    """수정 시각만 바뀌어도 파이썬이 바이트코드를 다시 만들므로, 내용이 같으면 쓰지 않습니다."""
    target = tmp_path / "main.py"
    write_text_if_changed(target, "x = 1\n", "Runner")
    past = 10_000_000
    os.utime(target, (past, past))

    write_text_if_changed(target, "x = 1\n", "Runner")
    assert target.stat().st_mtime == past

    write_text_if_changed(target, "x = 2\n", "Runner")
    assert target.stat().st_mtime != past
    assert target.read_bytes() == b"x = 2\n"


def test_different_line_endings_are_different_content(tmp_path) -> None:
    target = tmp_path / "main.py"
    target.write_bytes(b"x = 1\r\n")

    write_text_if_changed(target, "x = 1\n", "Runner")

    assert target.read_bytes() == b"x = 1\n"


# =============================================================================
# 모델 패키지의 사본
# =============================================================================
def test_the_copy_has_the_subpackages_and_no_caches(tmp_path) -> None:
    source = tmp_path / "mymodel"
    for folder in ("tables", "__pycache__"):
        (source / folder).mkdir(parents=True)
    (source / "__init__.py").write_text("x = 1\n", encoding="utf-8")
    (source / "tables" / "lookup.py").write_text("z = 3\n", encoding="utf-8")
    (source / "__pycache__" / "junk.pyc").write_bytes(b"\x00")

    copy_model_files(source, tmp_path / "build", "mymodel")

    copy = tmp_path / "build" / "mymodel"
    files = {path.relative_to(copy).as_posix() for path in copy.rglob("*") if path.is_file()}
    assert files == {"__init__.py", "tables/lookup.py"}
    assert (copy / "tables" / "lookup.py").read_text(encoding="utf-8") == "z = 3\n"


# =============================================================================
# 색인
# =============================================================================
@pytest.fixture()
def analyzer(load_package):
    _module, model_cls = load_package("tinymodel", MODEL_SOURCE)
    return ModelAnalyzer(model_cls)


def test_the_index_has_its_own_folder_and_only_the_current_products(analyzer, tmp_path) -> None:
    """실행은 색인을 읽지 않으므로 `index/` 에 따로 둡니다. 없어진 상품의 파일은 지웁니다."""
    build = tmp_path / "build"
    index = build / INDEX_DIRNAME
    index.mkdir(parents=True)
    (index / "gone.graph.jsonl").write_text("{}\n", encoding="utf-8")

    write_index(build, "tinymodel", [analyzer, analyzer], ["wl", "ul"])

    manifest = json.loads((index / "build.json").read_text(encoding="utf-8"))
    assert manifest["package"] == "tinymodel"
    assert manifest["products"] == ["wl", "ul"]
    assert {path.name for path in index.iterdir()} == {
        "build.json",
        "enums.jsonl",
        "records.jsonl",
        "ul.graph.jsonl",
        "ul.variables.jsonl",
        "wl.graph.jsonl",
        "wl.variables.jsonl",
    }
    assert [path.name for path in build.iterdir()] == [INDEX_DIRNAME]


def test_the_index_is_empty_for_a_missing_standard_file(load_package, tmp_path) -> None:
    """`records.py` 와 `enums.py` 는 없어도 됩니다."""
    module, model_cls = load_package(
        "minimalmodel",
        {"__init__.py": MODEL_SOURCE, "enums.py": "from enum import IntEnum\n\n\nclass Kind(IntEnum):\n    A = 1\n"},
    )
    package = tmp_path.joinpath(module.__file__).parent
    (package / "records.py").unlink()

    write_index(tmp_path / "build", "minimalmodel", [ModelAnalyzer(model_cls)], [None])

    index = tmp_path / "build" / INDEX_DIRNAME
    assert (index / "records.jsonl").read_text(encoding="utf-8") == ""
    assert '"name":"Kind"' in (index / "enums.jsonl").read_text(encoding="utf-8")


def test_the_graph_has_no_coordinates(analyzer, tmp_path) -> None:
    """좌표는 보드가 계산합니다. 큰 모델에서는 수십 초가 걸리므로 빌드가 계산하지 않습니다."""
    write_index(tmp_path / "build", "tinymodel", [analyzer], ["ul"])

    lines = (tmp_path / "build" / INDEX_DIRNAME / "ul.graph.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [json.loads(line) for line in lines]
    assert {row["name"] for row in rows} == {"rate", "cash"}
    assert not any({"x", "y"} & row.keys() for row in rows)
