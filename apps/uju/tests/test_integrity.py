"""모델이 import 될 때 uju 의 객체를 바꾸면 `uju check`, `build`, `index` 가 중단합니다.

`uju.idioms.at = …` 이나 `Uju.table_lookup = …` 은 파이썬 경로의 계산만 바꾸고 C 엔진의 계산은 바꾸지 않아 두 결과가
달라집니다. `uju.frameworknames` 는 모델 클래스 안의 재정의만 확인합니다. 모듈에서 대입한 것은 `uju.integrity` 가 import
전후를 비교해 찾습니다. 이 파일의 테스트는 실제로 uju 를 바꾸므로 끝나면 원래 객체로 되돌립니다.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from modelfolder import forget_package, write_work_folder

import uju.idioms
from uju import Uju, integrity
from uju.cli.main import main
from uju.idioms import at

PACKAGE = "patchmodel"
MODEL_SOURCE = '''"""import 될 때 uju 의 객체를 바꾸는 모델입니다."""
import uju.idioms
from uju import Uju

uju.idioms.at = lambda *args: 0.0


class Model(Uju):
    @property
    def age(self) -> float:
        return float(self.policy_field("AGE", default=0))

    def out(self, t: int) -> float:
        return self.age + t
'''


@pytest.fixture()
def originals():
    """테스트가 바꾼 `uju.idioms.at` 과 `Uju` 의 멤버를 되돌립니다."""
    members = set(vars(Uju))
    yield
    uju.idioms.at = at
    for name in set(vars(Uju)) - members:
        delattr(Uju, name)


@pytest.fixture()
def project(tmp_path, originals):
    """uju 를 바꾸는 모델의 작업 폴더입니다."""
    return write_work_folder(tmp_path / PACKAGE, MODEL_SOURCE, vars={"out": [0]}, policies={"P": {"AGE": [30]}}).root


def _uju(root: Path, capsys, *argv: str) -> tuple[int, str, str]:
    uju.idioms.at = at
    forget_package(PACKAGE)
    status = main(["-C", str(root), *argv])
    captured = capsys.readouterr()
    return status, captured.out, captured.err


# =============================================================================
# 스냅샷
# =============================================================================
def test_a_patched_public_name_and_a_patched_method_are_named_the_way_the_model_sees_them(originals) -> None:
    before = integrity.snapshot()
    assert integrity.changed(before) == []

    uju.idioms.at = lambda *args: 0.0
    assert integrity.changed(before) == ["uju.at"]

    Uju.table_lookup = lambda self, *args, **kwargs: 0.0
    assert integrity.changed(before) == ["Uju.table_lookup", "uju.at"]


def test_importing_an_ordinary_model_changes_nothing() -> None:
    before = integrity.snapshot()

    class Model(Uju):
        def out(self, t: int) -> float:
            return float(t)

    Model(valuation_year=2026, valuation_month=1, projection_months=3)
    assert integrity.changed(before) == []


# =============================================================================
# 명령
# =============================================================================
def test_check_fails_with_the_error_line_and_names_the_item_in_json(project, capsys) -> None:
    status, _out, err = _uju(project, capsys, "check")
    assert status == 1
    assert "[error] The model changed the framework: uju.at" in err
    assert "import-time assignments" in err

    status, out, err = _uju(project, capsys, "check", "--json")
    assert status == 1
    document = json.loads(out)
    assert document["passed"] is False and document["exit_code"] == 1
    (item,) = [item for item in document["items"] if item["name"] == "framework_integrity"]
    assert item["status"] == "error" and item["names"] == ["uju.at"]


def test_build_and_index_stop_before_writing(project, capsys) -> None:
    status, _out, err = _uju(project, capsys, "build")
    assert status == 1
    assert "[failed] The model changed the framework: uju.at" in err
    assert not (project / "build").exists()

    status, _out, err = _uju(project, capsys, "index", str(project / "index-out"))
    assert status == 1
    assert "[failed] The model changed the framework: uju.at" in err
    assert not (project / "index-out").exists()
