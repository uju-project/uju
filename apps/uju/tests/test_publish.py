"""`uju publish` 가 모델 패키지를 버전 폴더에 놓고 명세를 쓰는지 확인합니다.

- 버전은 패키지 `__init__.py` 의 `__version__` 입니다. 없으면 중단합니다.
- 발행이 쓰는 이름은 패키지, `RELEASE.md`, `publish.json` 셋입니다. 하나라도 이미 있으면 중단합니다. 버전 폴더의 다른
  파일은 건드리지 않습니다. 임시 폴더에 모두 쓴 뒤 `os.replace` 로 옮기므로 일부만 복사된 패키지가 남지 않습니다.
- 명세에는 파일마다 지문이 있습니다. 읽는 쪽이 폴더와 비교해 다른 파일의 이름을 적습니다.
- `RELEASE.md` 의 내용은 프로젝트 `CHANGELOG.md` 의 그 버전 절입니다. 없으면 발행하지 않습니다.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import re
import shutil
from pathlib import Path

import pytest

from uju import config as uju_config
from uju import modelpackage, publish
from uju.build import cache as buildcache
from uju.cli import publish_cmd
from uju.modelpackage import model_version_literal
from uju.publish import PublishError

PACKAGE = "pubmodel"

MODEL_SOURCE = '''\
"""예시 모델입니다."""
from uju import Uju, ModelSpec

__version__ = "1.4.1"


class Model(Uju):
    uju_spec = ModelSpec(calc_origin="")

    @property
    def rate(self) -> float:
        return 0.03

    def factor(self, t: int) -> float:
        if t <= 0:
            return 1.0
        return self.factor(t - 1) / (1.0 + self.rate / 12.0)
'''


#: 발행할 버전의 절과 그 앞뒤의 다른 절이 있는 릴리스 노트입니다.
CHANGELOG = """# 변경 기록

## 1.4.2 — 다음 릴리스

- 아직 내지 않은 변경

## 1.4.1 — 첫 발행

- 첫 발행 내용

## 1.4.0

- 옛 절
"""

#: `CHANGELOG` 에서 꺼낸 1.4.1 절입니다.
NOTES = "## 1.4.1 — 첫 발행\n\n- 첫 발행 내용\n"


def _write_package(root, source: str = MODEL_SOURCE):
    package = root / PACKAGE
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(source, encoding="utf-8")
    (package / "records.py").write_text("from uju import Record  # noqa: F401\n", encoding="utf-8")
    (package / "enums.py").write_text("from enum import IntEnum  # noqa: F401\n", encoding="utf-8")
    return package


@pytest.fixture()
def project(tmp_path):
    """패키지와 `CHANGELOG.md` 만 있는 모델 프로젝트입니다. 발행에는 `uju.toml` 이 필요하지 않습니다."""
    root = tmp_path / "proj"
    package = _write_package(root)
    (root / publish.CHANGELOG_FILENAME).write_text(CHANGELOG, encoding="utf-8")
    uju_config.set_app_root(root)
    importlib.invalidate_caches()

    return {"root": root, "package": package, "out": tmp_path / "published"}


def _args(out, check: bool = False) -> argparse.Namespace:
    return argparse.Namespace(out=str(out), check=check)


# =============================================================================
# 버전 읽기
# =============================================================================
def test_version_literal_reads_the_string_and_is_none_when_absent(tmp_path) -> None:
    package = _write_package(tmp_path / "a")
    assert model_version_literal(package) == "1.4.1"

    bare = _write_package(tmp_path / "b", MODEL_SOURCE.replace('__version__ = "1.4.1"\n', ""))
    assert model_version_literal(bare) is None


def test_version_literal_rejects_a_computed_value(tmp_path) -> None:
    """계산한 값은 읽는 곳마다 다를 수 있으므로 문자열 리터럴만 받습니다."""
    package = _write_package(tmp_path / "a", MODEL_SOURCE.replace('"1.4.1"', '"1.4" + ".1"'))
    with pytest.raises(ValueError, match="string literal"):
        model_version_literal(package)


# =============================================================================
# 명령
# =============================================================================
def test_publish_places_the_package_under_the_version_and_writes_the_manifest(project, capsys) -> None:
    package, out = project["package"], project["out"]
    # `__pycache__` 는 빌드할 때처럼 복사하지 않습니다.
    (package / "__pycache__").mkdir()
    (package / "__pycache__" / "x.pyc").write_bytes(b"\x00")

    assert publish_cmd.run(_args(out)) == 0

    version_dir = out / "1.4.1"
    copied = version_dir / PACKAGE
    assert (copied / "__init__.py").read_text(encoding="utf-8") == MODEL_SOURCE
    assert (copied / "records.py").is_file() and (copied / "enums.py").is_file()
    assert not (copied / "__pycache__").exists()
    # 임시 폴더는 남지 않습니다.
    assert [child.name for child in out.iterdir()] == ["1.4.1"]

    assert publish.MANIFEST_FILENAME == "publish.json"
    manifest = json.loads((version_dir / publish.MANIFEST_FILENAME).read_text(encoding="utf-8"))
    assert manifest["format_version"] == publish.PUBLISH_FORMAT_VERSION == 1
    assert manifest["package"] == PACKAGE
    assert manifest["version"] == "1.4.1"
    sources = modelpackage.hash_sources(copied)
    assert manifest["sources"] == [[name, digest] for name, digest in sources]
    assert manifest["model_digest"] == modelpackage.sources_digest(sources)
    assert manifest["uju_version"] and manifest["uju_source"] and manifest["published_at"]
    assert "git" in manifest
    # 노트는 패키지 밖, 명세의 옆에 있습니다. 명세에는 노트의 sha256 을 적습니다.
    notes = (version_dir / publish.RELEASE_NOTES_FILENAME).read_text(encoding="utf-8")
    assert notes == NOTES
    assert manifest["release_notes"] == hashlib.sha256(NOTES.encode("utf-8")).hexdigest()
    assert not (copied / publish.CHANGELOG_FILENAME).exists()

    printed = capsys.readouterr().out
    assert "[done] Published:" in printed
    assert f"path = '{version_dir}'" in printed


def test_a_relative_out_prints_an_absolute_model_path(project, capsys, monkeypatch) -> None:
    """`--out pub` 처럼 상대 경로로 발행해도, 마지막에 안내하는 `[model] path` 는 절대 경로입니다.

    `uju.toml` 의 상대 경로는 그 작업 폴더가 기준이므로, 실행한 폴더 기준의 경로를 옮겨 적으면 다른 폴더를 가리킵니다.
    """
    out = project["out"]
    monkeypatch.chdir(out.parent)

    assert publish_cmd.run(_args(out.name)) == 0

    printed = capsys.readouterr().out
    assert f"path = '{out / '1.4.1'}'" in printed
    assert "path = 'published" not in printed


def test_publish_refuses_a_package_without_a_version(project) -> None:
    """버전은 사용자가 적습니다. 그래야 발행한 파일이 커밋한 파일과 같습니다."""
    (project["package"] / "__init__.py").write_text(
        MODEL_SOURCE.replace('__version__ = "1.4.1"\n', ""), encoding="utf-8"
    )
    with pytest.raises(PublishError, match="has no __version__"):
        publish_cmd.run(_args(project["out"]))
    assert not project["out"].exists()


def test_publish_refuses_a_version_that_cannot_be_a_folder_name(project) -> None:
    (project["package"] / "__init__.py").write_text(MODEL_SOURCE.replace("1.4.1", "1.4/1"), encoding="utf-8")
    with pytest.raises(PublishError, match="cannot be used as a folder name"):
        publish_cmd.run(_args(project["out"]))


def test_publish_refuses_an_existing_publication(project) -> None:
    """이미 발행한 버전은 다시 발행하지 않습니다. 다시 발행하려면 사용자가 세 이름을 지웁니다."""
    assert publish_cmd.run(_args(project["out"])) == 0
    (project["package"] / "records.py").write_text("# changed\n", encoding="utf-8")

    with pytest.raises(PublishError, match="entries that block publishing"):
        publish_cmd.run(_args(project["out"]))
    # 이미 있던 파일은 그대로입니다.
    assert (project["out"] / "1.4.1" / PACKAGE / "records.py").read_text(encoding="utf-8").startswith("from uju")


def _source_folder(version_dir):
    """다른 파일과 표가 있는 버전 폴더를 만들고 그 내용을 반환합니다."""
    (version_dir / "tables" / "rates").mkdir(parents=True)
    (version_dir / "tables" / "rates" / "RATE.parquet").write_bytes(b"PAR1")
    (version_dir / "notes.txt").write_bytes(b"DATA")
    return {"notes.txt": b"DATA", "tables/rates/RATE.parquet": b"PAR1"}


def test_publish_adds_the_model_to_a_folder_with_source_and_tables(project, capsys) -> None:
    """다른 파일과 표가 있는 버전 폴더에 발행하면 그 파일들은 바뀌지 않습니다."""
    version_dir = project["out"] / "1.4.1"
    kept = _source_folder(version_dir)

    assert publish_cmd.run(_args(project["out"])) == 0

    assert sorted(child.name for child in version_dir.iterdir()) == sorted(
        [PACKAGE, "notes.txt", "tables", publish.MANIFEST_FILENAME, publish.RELEASE_NOTES_FILENAME]
    )
    for name, content in kept.items():
        assert (version_dir / name).read_bytes() == content
    assert "The version folder already exists. The 2 other entries in it are not touched" in capsys.readouterr().out
    # 명세는 패키지의 파일만 확인합니다. 다른 파일과 표는 확인하지 않습니다.
    copied = version_dir / PACKAGE
    assert publish.verify(version_dir, copied, modelpackage.hash_sources(copied)) is not None


@pytest.mark.parametrize("name", [PACKAGE, publish.RELEASE_NOTES_FILENAME, publish.MANIFEST_FILENAME])
def test_any_one_owned_name_blocks_the_publication(project, name) -> None:
    """세 이름 가운데 하나만 남아 있어도 중단합니다."""
    version_dir = project["out"] / "1.4.1"
    _source_folder(version_dir)
    if name == PACKAGE:
        (version_dir / name).mkdir()
    else:
        (version_dir / name).write_text("남은 것\n", encoding="utf-8")

    with pytest.raises(PublishError, match=f"entries that block publishing(.|\\n)*{name}"):
        publish_cmd.run(_args(project["out"]))
    assert sorted(child.name for child in version_dir.iterdir()) == sorted(["notes.txt", "tables", name])


def test_another_model_package_blocks_the_publication(project) -> None:
    """버전 폴더 하나에 모델은 하나입니다. 이름이 다른 모델 패키지가 있으면 중단합니다."""
    version_dir = project["out"] / "1.4.1"
    _write_package(version_dir / "other").rename(version_dir / "othermodel")
    (version_dir / "other").rmdir()

    with pytest.raises(PublishError, match="othermodel"):
        publish_cmd.run(_args(project["out"]))
    assert not (version_dir / PACKAGE).exists()


def test_republishing_the_same_label_needs_only_the_three_names_removed(project) -> None:
    """같은 버전을 다시 발행하려면 패키지, 노트, 명세를 지웁니다. 다른 파일과 표는 남습니다."""
    version_dir = project["out"] / "1.4.1"
    kept = _source_folder(version_dir)
    assert publish_cmd.run(_args(project["out"])) == 0
    first = json.loads((version_dir / publish.MANIFEST_FILENAME).read_text(encoding="utf-8"))["model_digest"]

    (project["package"] / "records.py").write_text("# changed\n", encoding="utf-8")
    shutil.rmtree(version_dir / PACKAGE)
    (version_dir / publish.RELEASE_NOTES_FILENAME).unlink()
    (version_dir / publish.MANIFEST_FILENAME).unlink()
    assert publish_cmd.run(_args(project["out"])) == 0

    second = json.loads((version_dir / publish.MANIFEST_FILENAME).read_text(encoding="utf-8"))["model_digest"]
    assert second != first
    for name, content in kept.items():
        assert (version_dir / name).read_bytes() == content


def test_publish_stops_without_a_changelog(project) -> None:
    """`CHANGELOG.md` 가 없으면 모델을 읽기 전에 중단하고 아무것도 쓰지 않습니다."""
    (project["root"] / publish.CHANGELOG_FILENAME).unlink()
    with pytest.raises(PublishError, match="Release notes file not found"):
        publish_cmd.run(_args(project["out"], check=True))
    assert not project["out"].exists()


def test_publish_stops_without_the_section_of_its_version(project) -> None:
    (project["root"] / publish.CHANGELOG_FILENAME).write_text(
        CHANGELOG.replace("## 1.4.1", "## 1.4.9"), encoding="utf-8"
    )
    with pytest.raises(PublishError, match="has no `## 1.4.1` section, or it is empty"):
        publish_cmd.run(_args(project["out"]))
    assert not project["out"].exists()


def test_a_dev_build_uses_the_section_of_its_planned_release(project) -> None:
    """개발 버전의 절이 없으면 예정한 정식 버전의 절을 씁니다."""
    (project["package"] / "__init__.py").write_text(MODEL_SOURCE.replace("1.4.1", "1.4.2.dev3"), encoding="utf-8")
    assert publish_cmd.run(_args(project["out"])) == 0
    notes = (project["out"] / "1.4.2.dev3" / publish.RELEASE_NOTES_FILENAME).read_text(encoding="utf-8")
    assert notes.startswith("## 1.4.2 — 다음 릴리스")


def test_check_runs_the_gates_but_writes_nothing(project, capsys) -> None:
    assert publish_cmd.run(_args(project["out"], check=True)) == 0
    assert not project["out"].exists()
    assert "[skip]" in capsys.readouterr().out


def test_the_gate_stops_on_a_model_that_breaks_the_contract(project) -> None:
    """계산 구간 이름이 모델에 없으면 `uju build` 가 중단될 것이므로 발행도 여기서 중단합니다."""
    (project["package"] / "__init__.py").write_text(
        MODEL_SOURCE.replace('calc_origin=""', 'calc_origin="NO_SUCH_NAME"'), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="NO_SUCH_NAME"):
        publish_cmd.run(_args(project["out"]))
    assert not project["out"].exists()


# =============================================================================
# 명세의 확인
# =============================================================================
def _published(tmp_path):
    package = _write_package(tmp_path / "src")
    manifest = publish.make_publication(
        package, "1.4.1", modelpackage.hash_sources(package), buildcache.uju_source_digest(), NOTES
    )
    version_dir = publish.place(package, tmp_path / "published", manifest, NOTES)
    return version_dir, version_dir / PACKAGE


def test_verify_passes_an_intact_publication(tmp_path) -> None:
    version_dir, copied = _published(tmp_path)
    publication = publish.verify(version_dir, copied, modelpackage.hash_sources(copied))
    assert publication is not None
    assert publication.version == "1.4.1"
    assert publication.digest == modelpackage.sources_digest(modelpackage.hash_sources(copied))


@pytest.mark.parametrize("value", [None, 2])
def test_a_publication_without_a_known_format_version_is_refused(tmp_path, value) -> None:
    """형식 버전이 없거나 다른 명세는 읽지 않고, 지금 uju 로 다시 발행하라고 안내합니다."""
    version_dir, copied = _published(tmp_path)
    path = version_dir / publish.MANIFEST_FILENAME
    document = json.loads(path.read_text(encoding="utf-8"))
    if value is None:
        del document["format_version"]
    else:
        document["format_version"] = value
    path.write_text(json.dumps(document), encoding="utf-8")

    with pytest.raises(publish.PublishError, match="The publish manifest is not accepted") as caught:
        publish.read_publication(version_dir)
    assert str(path) in str(caught.value)
    assert "published again" in str(caught.value)
    with pytest.raises(publish.PublishError, match="The publish manifest is not accepted"):
        publish.verify(version_dir, copied, modelpackage.hash_sources(copied))


def test_verify_names_the_files_that_drifted(tmp_path) -> None:
    """발행한 뒤 바뀐 파일의 이름을 적습니다."""
    version_dir, copied = _published(tmp_path)
    (copied / "records.py").write_text("# edited in place\n", encoding="utf-8")
    (copied / "extra.py").write_text("X = 1\n", encoding="utf-8")
    (copied / "enums.py").unlink()

    with pytest.raises(publish.PublishError) as caught:
        publish.verify(version_dir, copied, modelpackage.hash_sources(copied))
    message = str(caught.value)
    assert "changed  records.py" in message
    assert "new      extra.py" in message
    assert "removed  enums.py" in message
    assert "1.4.1" in message


def test_verify_is_silent_for_a_folder_without_a_manifest(tmp_path) -> None:
    """명세가 없는 폴더는 개발 중인 폴더이므로 확인하지 않습니다."""
    package = _write_package(tmp_path / "dev")
    assert publish.verify(tmp_path / "dev", package, modelpackage.hash_sources(package)) is None


def _manifest_for(package):
    return publish.make_publication(
        package, "1.4.1", modelpackage.hash_sources(package), buildcache.uju_source_digest()
    )


def test_place_leaves_no_staging_folder(tmp_path) -> None:
    package = _write_package(tmp_path / "src")
    version_dir = tmp_path / "published" / "1.4.1"
    version_dir.mkdir(parents=True)

    assert publish.place(package, tmp_path / "published", _manifest_for(package), NOTES) == version_dir
    assert sorted(child.name for child in version_dir.iterdir()) == sorted(
        [PACKAGE, publish.MANIFEST_FILENAME, publish.RELEASE_NOTES_FILENAME]
    )


def test_place_refuses_a_file_where_the_version_folder_goes(tmp_path) -> None:
    package = _write_package(tmp_path / "src")
    (tmp_path / "published").mkdir()
    (tmp_path / "published" / "1.4.1").write_text("", encoding="utf-8")

    with pytest.raises(publish.PublishError, match="There is a file where the version folder should be"):
        publish.place(package, tmp_path / "published", _manifest_for(package), NOTES)


def test_a_failed_place_removes_only_what_it_made(tmp_path, monkeypatch) -> None:
    """패키지를 옮기다 실패하면 먼저 쓴 노트와 명세를 지웁니다. 이미 있던 파일은 그대로 둡니다."""
    package = _write_package(tmp_path / "src")
    version_dir = tmp_path / "published" / "1.4.1"
    kept = _source_folder(version_dir)
    real = os.replace

    def fail_on_package(src, dst):
        if Path(dst).name == PACKAGE:
            raise OSError("디스크가 찼습니다")
        real(src, dst)

    monkeypatch.setattr(publish.os, "replace", fail_on_package)
    with pytest.raises(publish.PublishError, match="Could not place the package folder"):
        publish.place(package, tmp_path / "published", _manifest_for(package), NOTES)

    assert sorted(child.name for child in version_dir.iterdir()) == ["notes.txt", "tables"]
    for name, content in kept.items():
        assert (version_dir / name).read_bytes() == content


def test_the_package_appears_after_the_manifest(tmp_path, monkeypatch) -> None:
    """패키지는 명세 다음에 옮깁니다. 패키지가 있는 버전 폴더에는 언제나 명세가 있습니다."""
    package = _write_package(tmp_path / "src")
    seen = []
    real = os.replace

    def record(src, dst):
        if Path(dst).name == PACKAGE:
            seen.append((Path(dst).parent / publish.MANIFEST_FILENAME).is_file())
        real(src, dst)

    monkeypatch.setattr(publish.os, "replace", record)
    publish.place(package, tmp_path / "published", _manifest_for(package), NOTES)
    assert seen == [True]


def test_a_concurrent_publication_stops_at_the_release_notes(tmp_path, monkeypatch) -> None:
    """검사한 뒤에 다른 발행이 노트를 먼저 썼으면 덮어쓰지 않고 중단합니다."""
    package = _write_package(tmp_path / "src")
    version_dir = tmp_path / "published" / "1.4.1"
    version_dir.mkdir(parents=True)
    (version_dir / publish.RELEASE_NOTES_FILENAME).write_text("먼저 쓴 노트\n", encoding="utf-8")
    monkeypatch.setattr(publish, "check_target", lambda *_: None)

    with pytest.raises(publish.PublishError, match="A file appeared in the meantime"):
        publish.place(package, tmp_path / "published", _manifest_for(package), NOTES)
    assert sorted(child.name for child in version_dir.iterdir()) == [publish.RELEASE_NOTES_FILENAME]
    assert (version_dir / publish.RELEASE_NOTES_FILENAME).read_text(encoding="utf-8") == "먼저 쓴 노트\n"


def test_the_staging_folder_stays_out_of_the_version_folder(tmp_path, monkeypatch) -> None:
    """복사 중인 패키지는 발행 루트의 임시 폴더에 있어 노드가 읽는 버전 폴더에 나타나지 않습니다."""
    package = _write_package(tmp_path / "src")
    version_dir = tmp_path / "published" / "1.4.1"
    seen = []
    real = shutil.copytree

    def record(src, dst, **kwargs):
        result = real(src, dst, **kwargs)
        seen.append((Path(dst).parent.parent, sorted(child.name for child in version_dir.iterdir())))
        return result

    monkeypatch.setattr(publish.shutil, "copytree", record)
    publish.place(package, tmp_path / "published", _manifest_for(package), NOTES)

    assert seen == [(tmp_path / "published", [])]
    assert [child.name for child in (tmp_path / "published").iterdir()] == ["1.4.1"]


def test_a_failed_place_into_a_new_folder_leaves_nothing(tmp_path, monkeypatch) -> None:
    """버전 폴더를 이번에 만들었으면 실패할 때 그 폴더도 지웁니다."""
    package = _write_package(tmp_path / "src")
    real = os.replace

    def fail_on_package(src, dst):
        if Path(dst).name == PACKAGE:
            raise OSError("디스크가 찼습니다")
        real(src, dst)

    monkeypatch.setattr(publish.os, "replace", fail_on_package)
    with pytest.raises(publish.PublishError, match="Could not place the package folder"):
        publish.place(package, tmp_path / "published", _manifest_for(package), NOTES)
    assert list((tmp_path / "published").iterdir()) == []


def test_place_refuses_empty_notes(tmp_path) -> None:
    package = _write_package(tmp_path / "src")
    manifest = publish.make_publication(
        package, "1.4.1", modelpackage.hash_sources(package), buildcache.uju_source_digest()
    )
    with pytest.raises(publish.PublishError, match="The release notes are empty"):
        publish.place(package, tmp_path / "published", manifest, "  \n")
    assert not (tmp_path / "published").exists()


# =============================================================================
# 릴리스 노트의 절
# =============================================================================
def test_the_section_runs_from_its_heading_to_the_next_heading() -> None:
    assert publish.release_notes(CHANGELOG, "1.4.1") == NOTES
    # 마지막 절은 파일 끝까지입니다.
    assert publish.release_notes(CHANGELOG, "1.4.0") == "## 1.4.0\n\n- 옛 절\n"
    assert publish.release_notes(CHANGELOG, "1.4") is None


def test_a_heading_may_wrap_the_version_in_brackets() -> None:
    assert publish.release_notes("## [1.2.0] - 2026-10-10\n\n- x\n", "1.2.0") == "## [1.2.0] - 2026-10-10\n\n- x\n"


def test_an_empty_section_is_no_notes() -> None:
    assert publish.release_notes("## 1.2.0\n\n## 1.1.0\n\n- x\n", "1.2.0") is None


def test_a_dev_build_prefers_its_own_section() -> None:
    changelog = "## 1.4.0.dev3\n\n- 시험 내용\n\n## 1.4.0\n\n- 릴리스 내용\n"
    assert publish.release_notes(changelog, "1.4.0.dev3") == "## 1.4.0.dev3\n\n- 시험 내용\n"
    assert publish.release_notes(changelog, "1.4.0.dev4") == "## 1.4.0\n\n- 릴리스 내용\n"


# =============================================================================
# 발행이 읽는 것
# =============================================================================
def test_publish_reads_no_config_and_bakes_nothing(project) -> None:
    """`uju.toml` 을 읽을 수 없거나 `[model] path` 가 다른 폴더여도 발행은 같습니다.

    발행은 모델의 소스만 복사하고 빌드하지 않습니다. 명세에 빌드 지문이 없고, 버전 폴더에는 세 이름만 생깁니다.
    """
    root, out = project["root"], project["out"]
    (root / "uju.toml").write_text("[model\npath = ", encoding="utf-8")
    uju_config.reload()

    assert publish_cmd.run(_args(out)) == 0

    version_dir = out / "1.4.1"
    assert sorted(child.name for child in version_dir.iterdir()) == sorted(
        [PACKAGE, publish.MANIFEST_FILENAME, publish.RELEASE_NOTES_FILENAME]
    )
    manifest = json.loads((version_dir / publish.MANIFEST_FILENAME).read_text(encoding="utf-8"))
    assert "artifact" not in manifest


def test_publish_takes_the_project_from_the_model_option(project, tmp_path, monkeypatch) -> None:
    """다른 폴더에서 `uju --model <프로젝트> publish` 로 발행하면 그 프로젝트의 `CHANGELOG.md` 를 씁니다."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    uju_config.set_app_root(elsewhere)
    uju_config.set_model_dir(project["root"])
    assert publish_cmd.run(_args(project["out"])) == 0

    assert (project["out"] / "1.4.1" / PACKAGE / "__init__.py").is_file()


def test_publish_refuses_a_published_version_folder(project) -> None:
    """발행한 버전 폴더를 다시 발행하지 않습니다."""
    assert publish_cmd.run(_args(project["out"])) == 0
    uju_config.set_model_dir(project["out"] / "1.4.1")
    with pytest.raises(SystemExit, match="published version folder"):
        publish_cmd.run(_args(project["out"]))


#: 복사하지 않는 파일을 적은 README 가 있는 폴더입니다.
APP_DIR = Path(modelpackage.__file__).resolve().parents[2]


def _documented_exclusions(text: str, anchor: str) -> list[str]:
    """`anchor` 가 있는 문단에서 백틱으로 적은 이름들을 꺼냅니다. 복사하지 않는다고 적은 파일의 이름입니다."""
    paragraph = next((block for block in re.split(r"\n\s*\n", text) if anchor in block), None)
    assert paragraph is not None, f"{anchor!r} 를 담은 문단이 없습니다"
    sentence = re.sub(r"\s+", " ", paragraph).split(anchor)[0].rsplit("as the build:", 1)[-1]
    return re.findall(r"`([^`]+)`", sentence)


def _sample(name: str) -> str:
    """문서에 적은 이름(`__pycache__`, `.pyc`, `fast*`)에 맞는 파일 이름을 하나 만듭니다."""
    if name.startswith("."):
        return f"module{name}"
    return name.replace("*", "_sample")


def test_the_documented_copy_exclusions_are_what_the_copy_skips() -> None:
    """문서에 복사하지 않는다고 적은 이름은 `modelpackage.model_copy_ignore` 가 빼는 이름과 같습니다."""
    text = (APP_DIR / "README.md").read_text(encoding="utf-8")
    names = _documented_exclusions(text, "are left out of the copy")
    assert names, "README.md 에 복사 제외 이름이 없습니다"
    documented = {_sample(name) for name in names}
    probe = [*documented, "module.py", "fast_cache.py", "data.csv"]

    assert modelpackage.model_copy_ignore(".", probe) == documented
