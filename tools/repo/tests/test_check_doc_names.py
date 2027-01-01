"""문서에 적힌 이름 가운데 코드에 없는 것을 찾습니다."""

from __future__ import annotations

from pathlib import Path

import check_doc_names
import pytest
from check_doc_names import CodeNames, documented_names


@pytest.fixture
def code(tmp_path: Path) -> CodeNames:
    package = tmp_path / "sample"
    (package / "run").mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "run" / "__init__.py").write_text("", encoding="utf-8")
    (package / "run" / "pool.py").write_text(
        """\
import os

if os.name == "nt":
    LIMIT = 1

class Base:
    def close(self): ...

class Pool(Base):
    size: int = 1

    def start(self):
        self.workers = []
""",
        encoding="utf-8",
    )
    return CodeNames([package])


@pytest.mark.parametrize(
    "name",
    [
        "sample.run.pool",
        "sample.run.pool.Pool",
        "sample.run.pool.LIMIT",
        "pool.Pool.close",
        "pool.start",
        "Pool.size",
        "Pool.workers",
        "sample.run.__file__",
        "pool.py",
        "dict.get",
        "numpy.pool",
    ],
)
def test_names_in_the_code_and_other_words_pass(code: CodeNames, name: str) -> None:
    assert code.missing(name) is None


@pytest.mark.parametrize(
    ("name", "problem"),
    [
        ("sample.pool.Pool", "모듈 sample 에 pool"),
        ("sample.run.pool.Queue", "모듈 sample.run.pool 에 Queue"),
        ("pool.Pool.stop", "클래스 Pool 에 stop"),
        ("Pool.stop", "클래스 Pool 에 stop"),
        ("uju.pool", "없는 모듈"),
    ],
)
def test_names_that_are_gone_are_explained(code: CodeNames, name: str, problem: str) -> None:
    assert problem in code.missing(name)


def test_names_are_read_from_code_spans_and_bare_uju_names() -> None:
    text = "`a.b` 와 `f(c.d)`, c.d, uju.run.job 입니다.\n```\n`x.y`\n```\n`e.f`"
    assert list(documented_names(text)) == [(1, "a.b"), (1, "c.d"), (1, "uju.run.job"), (5, "e.f")]


def test_main_names_the_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    document = tmp_path / "sample.md"
    document.write_text("첫 줄\n`uju.run.manifest` 와 `uju.shard`\n", encoding="utf-8")
    assert check_doc_names.main([str(document)]) == 1
    assert f"{document.as_posix()}:2 uju.shard: 모듈 uju 에 shard" in capsys.readouterr().err


def test_the_documents_name_only_what_the_code_has() -> None:
    assert check_doc_names.main([]) == 0
