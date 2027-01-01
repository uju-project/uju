"""모델 패키지의 발행입니다. 패키지를 버전 폴더에 복사하고 명세를 저장합니다.

발행 루트의 `<버전>/` 폴더에 셋을 만듭니다(:func:`owned_names`).

- `<패키지>/`: 모델 패키지의 사본입니다.
- `RELEASE.md`: 프로젝트의 `CHANGELOG.md` 에서 그 버전의 절을 옮긴 릴리스 노트입니다.
- `publish.json`: 명세입니다. 버전, 파일마다의 sha256, 발행한 uju 와 시각, git 커밋을 저장합니다.

발행한 폴더는 고치지 않습니다. `uju run` 과 `uju check` 가 폴더를 명세와 비교해(:func:`verify`) 다르면 중단하므로, 같은
버전 번호로 다른 값을 계산하지 않습니다. 릴리스 노트와 명세는 패키지 밖에 있습니다. 패키지 안에 있으면 모델의
소스 지문에 들어갑니다.

발행은 컴파일하지 않고 `uju.toml` 도 읽지 않습니다.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from uju import __version__ as UJU_VERSION
from uju import modelpackage
from uju.fileformat import check_format_version, render_document
from uju.modelpackage import VERSION_ATTRIBUTE, Sources

MANIFEST_FILENAME = "publish.json"
RELEASE_NOTES_FILENAME = "RELEASE.md"

#: 프로젝트 루트에서 릴리스 노트를 읽는 파일입니다. 버전마다 `## <버전>` 절이 있습니다.
CHANGELOG_FILENAME = "CHANGELOG.md"

#: 명세의 형식 버전입니다. 항목을 더할 때는 올리지 않습니다. 없는 항목은 빈 값으로 읽습니다.
PUBLISH_FORMAT_VERSION = 1

#: 발행이 중단됐을 때 발행 루트에 남을 수 있는 임시 폴더의 이름입니다(:func:`staging_dir`).
STAGING_NAME = re.compile(r".+\.tmp-\d+")

#: 폴더 이름으로 쓸 수 있는 버전입니다.
_VERSION_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]*")

#: 개발 버전의 꼬리입니다. `1.4.0.dev3` 의 `.dev3` 입니다.
_DEV_SUFFIX = re.compile(r"\.dev\d+$")


class PublishError(ValueError):
    """발행할 수 없거나, 발행한 폴더가 명세와 다릅니다."""


# =============================================================================
# 명세
# =============================================================================
@dataclass(frozen=True)
class Publication:
    """발행한 버전 하나의 명세입니다."""

    package: str
    version: str
    #: 모델의 소스 지문입니다(:func:`uju.modelpackage.sources_digest`).
    digest: str
    sources: Sources
    uju_version: str
    uju_source: str
    published_at: str
    #: 발행할 때의 커밋입니다. 패키지가 git 저장소 밖에 있었으면 빈 문자열입니다.
    git_commit: str = ""
    #: 커밋하지 않은 변경이 있었는지입니다. 있었으면 발행한 내용과 같은 커밋이 없습니다.
    git_dirty: bool = False
    #: 릴리스 노트의 sha256 입니다.
    notes_sha256: str = ""

    def describe(self) -> str:
        return f"release {self.version}, fingerprint {self.digest}"

    def render(self) -> str:
        fields = {
            "package": self.package,
            "version": self.version,
            "model_digest": self.digest,
            "uju_version": self.uju_version,
            "uju_source": self.uju_source,
            "published_at": self.published_at,
            "git": {"commit": self.git_commit, "dirty": self.git_dirty} if self.git_commit else None,
            "release_notes": self.notes_sha256 or None,
            "sources": [list(entry) for entry in self.sources],
        }
        return render_document(PUBLISH_FORMAT_VERSION, fields)


def make_publication(
    package_dir: Path, version: str, sources: Sources, uju_source: str, notes: str = ""
) -> Publication:
    """지금 패키지 폴더의 명세를 만듭니다. 파일에 쓰는 것은 :func:`place` 입니다.

    `uju_source` 는 발행하는 uju 의 소스 지문입니다. `uju.build` 가 이 모듈을 임포트하므로 여기서 계산하지 않고 인자로
    받습니다.
    """
    commit, dirty = _git_state(package_dir)
    return Publication(
        package=package_dir.name,
        version=version,
        digest=modelpackage.sources_digest(sources),
        sources=sources,
        uju_version=UJU_VERSION,
        uju_source=uju_source,
        published_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        git_commit=commit,
        git_dirty=dirty,
        notes_sha256=hashlib.sha256(notes.encode("utf-8")).hexdigest() if notes else "",
    )


def _git_state(package_dir: Path) -> tuple[str, bool]:
    """지금 커밋과, 커밋하지 않은 변경이 있는지입니다. git 저장소가 아니거나 git 이 없으면 `("", False)` 입니다.

    변경은 패키지 폴더와 `CHANGELOG.md` 에서만 찾습니다. 저장소의 다른 파일은 발행하지 않습니다.
    """
    git = shutil.which("git")
    if git is None:
        return "", False

    def run(*arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [git, *arguments], cwd=package_dir, capture_output=True, encoding="utf-8", errors="replace", check=False
        )

    try:
        head = run("rev-parse", "HEAD")
        if head.returncode != 0:
            return "", False
        status = run("status", "--porcelain", "--", ".", f"../{CHANGELOG_FILENAME}")
    except OSError:
        return "", False
    return head.stdout.strip(), status.returncode != 0 or bool(status.stdout.strip())


def read_publication(model_root: Path) -> Publication | None:
    """모델 폴더의 명세를 읽습니다. 발행하지 않은 폴더면 None 입니다."""
    path = Path(model_root) / MANIFEST_FILENAME
    if not path.is_file():
        return None
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise PublishError(f"Cannot read the publish manifest: {path}\n  {error}") from None
    if problem := check_format_version(document, PUBLISH_FORMAT_VERSION, path):
        raise PublishError(
            f"The publish manifest is not accepted: {problem}\n"
            "  → That version folder must be published again with the current uju (`uju publish`). A version "
            "folder is immutable, so remove the old folder or raise __version__."
        )
    git = document.get("git") or {}
    return Publication(
        package=str(document.get("package", "")),
        version=str(document.get("version", "")),
        digest=str(document.get("model_digest", "")),
        sources=tuple((str(name), str(digest)) for name, digest in document.get("sources", [])),
        uju_version=str(document.get("uju_version", "")),
        uju_source=str(document.get("uju_source", "")),
        published_at=str(document.get("published_at", "")),
        git_commit=str(git.get("commit", "")),
        git_dirty=bool(git.get("dirty", False)),
        notes_sha256=str(document.get("release_notes") or ""),
    )


def verify(model_root: Path, package_dir: Path, sources: Sources) -> Publication | None:
    """발행한 폴더가 명세와 같은지 확인하고 명세를 반환합니다. 발행하지 않은 폴더면 None 입니다.

    다르면 다른 파일의 이름을 적어 중단합니다.
    """
    publication = read_publication(model_root)
    if publication is None:
        return None
    problems = modelpackage.diff_sources(publication.sources, sources)
    if publication.package != package_dir.name:
        problems.insert(0, f"The package name differs: manifest {publication.package}, folder {package_dir.name}")
    if problems:
        raise PublishError(
            f"The folder of release {publication.version} differs from the manifest: {model_root}\n"
            f"{_indented(problems)}\n"
            "  → A version folder is immutable. To change something, raise __version__ and publish again."
        )
    return publication


def _indented(lines: list[str]) -> str:
    return "\n".join(f"  {line}" for line in lines)


# =============================================================================
# 버전과 릴리스 노트
# =============================================================================
def read_version(package_dir: Path) -> str:
    """발행할 버전입니다. 패키지의 `__version__` 이 없거나 폴더 이름으로 쓸 수 없으면 중단합니다."""
    version = modelpackage.model_version_literal(package_dir)
    if version is None:
        raise PublishError(
            f"{package_dir / '__init__.py'} has no {VERSION_ATTRIBUTE}.\n"
            f'  → Write {VERSION_ATTRIBUTE} = "1.2.0" or similar at the top level, commit, then publish. '
            "This value becomes the name of the version folder."
        )
    if not _VERSION_PATTERN.fullmatch(version):
        raise PublishError(
            f"{VERSION_ATTRIBUTE} cannot be used as a folder name: {version!r}\n"
            "  → Start with a letter or digit and use only letters, digits, '.', '_', '+' and '-' (for example "
            "1.2.0)."
        )
    return version


def read_release_notes(project_root: Path, version: str) -> str:
    """프로젝트의 `CHANGELOG.md` 에서 이 버전의 릴리스 노트를 읽습니다. 없으면 중단합니다."""
    path = Path(project_root) / CHANGELOG_FILENAME
    if not path.is_file():
        raise PublishError(
            f"Release notes file not found: {path}\n"
            f"  → Create {CHANGELOG_FILENAME} at the project root, write what changed in this version in a "
            f"`## {version}` section, commit, then publish."
        )
    notes = release_notes(path.read_text(encoding="utf-8"), version)
    if notes is None:
        sections = " or ".join(f"`## {name}`" for name in _section_names(version))
        raise PublishError(
            f"{path} has no {sections} section, or it is empty.\n"
            "  → Write what changed in this version in that section, commit, then publish."
        )
    return notes


def release_notes(changelog: str, version: str) -> str | None:
    """`CHANGELOG.md` 의 본문에서 이 버전의 절을 꺼냅니다. 절이 없거나 비었으면 None 입니다.

    절은 `## <버전>` 줄에서 시작합니다. 버전은 `## [1.2.0]` 처럼 대괄호로 감싸도 되고 뒤에 설명을 적어도 됩니다.
    """
    lines = changelog.splitlines()
    for name in _section_names(version):
        start = next((index for index, line in enumerate(lines) if _heading_version(line) == name), None)
        if start is None:
            continue
        following = range(start + 1, len(lines))
        end = next((index for index in following if lines[index].startswith(("# ", "## "))), len(lines))
        if any(line.strip() for line in lines[start + 1 : end]):
            return "\n".join(lines[start:end]).rstrip() + "\n"
    return None


def _section_names(version: str) -> list[str]:
    """릴리스 노트를 찾을 절의 이름입니다. 개발 버전은 제 절이 없으면 정식 버전의 절을 씁니다."""
    return list(dict.fromkeys([version, _DEV_SUFFIX.sub("", version)]))


def _heading_version(line: str) -> str | None:
    if not line.startswith("## "):
        return None
    words = line[3:].split()
    return words[0].strip("[]") if words else None


# =============================================================================
# 버전 폴더에 쓰기
# =============================================================================
def target_dir(out_root: Path, version: str) -> Path:
    return Path(out_root) / version


def staging_dir(out_root: Path, version: str) -> Path:
    """이 프로세스가 패키지를 복사하는 임시 폴더입니다. 버전 폴더와 같은 볼륨이라 `os.replace` 로 옮길 수 있습니다."""
    return Path(out_root) / f"{version}.tmp-{os.getpid()}"


def owned_names(package: str) -> tuple[str, str, str]:
    """발행이 버전 폴더에 만드는 이름입니다. 패키지, 릴리스 노트, 명세의 순서입니다."""
    return (package, RELEASE_NOTES_FILENAME, MANIFEST_FILENAME)


def check_target(version_dir: Path, package: str) -> None:
    """버전 폴더에 이 패키지를 발행할 수 있는지 확인합니다.

    버전 폴더가 이미 있어도 되고, 표 같은 다른 파일은 그대로 둡니다. 발행이 만들 이름이나 다른 모델 패키지가 있으면
    중단합니다. 버전 폴더 하나에는 모델이 하나만 있어야 합니다.
    """
    if not version_dir.exists():
        return
    if not version_dir.is_dir():
        raise PublishError(
            f"There is a file where the version folder should be: {version_dir}\n  → Remove that file and "
            f"publish again."
        )
    blocking = [name for name in owned_names(package) if (version_dir / name).exists()]
    blocking += [name for name in modelpackage.detect_model_packages(version_dir) if name != package]
    if blocking:
        raise PublishError(
            f"The version folder has entries that block publishing: {version_dir}\n"
            f"  {', '.join(blocking)}\n"
            f"  → To publish the same version again, delete {', '.join(owned_names(package))} and publish. Other files "
            f"are left as they are. If the content changed, raising {VERSION_ATTRIBUTE} is the right move. "
            "Another model package means the rule of one model per version folder is broken."
        )


def place(package_dir: Path, out_root: Path, publication: Publication, notes: str) -> Path:
    """패키지, 릴리스 노트, 명세를 버전 폴더에 쓰고 그 폴더를 반환합니다.

    중간에 실패하면 이번 발행이 만든 것만 지웁니다. 지우지 못한 것은 오류 메시지에 적습니다.
    """
    if not notes.strip():
        raise PublishError(
            f"The release notes are empty: {publication.version}\n  → Fill in the section of that version in "
            f"{CHANGELOG_FILENAME}."
        )
    final = target_dir(out_root, publication.version)
    check_target(final, publication.package)
    made_folder = not final.exists()
    final.mkdir(parents=True, exist_ok=True)
    staging = staging_dir(out_root, publication.version)
    shutil.rmtree(staging, ignore_errors=True)
    created: list[Path] = []
    try:
        _write_release(package_dir, staging, final, publication, notes, created)
    except BaseException as error:
        left = _remove([staging, *reversed(created)])
        if made_folder:
            with contextlib.suppress(OSError):
                final.rmdir()
        if left and isinstance(error, Exception):
            raise PublishError(
                f"{error}\n"
                f"Could not delete the entries this publish created:\n{_indented([str(path) for path in left])}\n"
                "  → Delete them by hand."
            ) from error
        raise
    shutil.rmtree(staging, ignore_errors=True)
    return final


def _write_release(
    package_dir: Path, staging: Path, final: Path, publication: Publication, notes: str, created: list[Path]
) -> None:
    """릴리스 노트, 명세, 패키지의 순서로 씁니다. 버전 폴더에 만든 파일은 `created` 에 더합니다.

    패키지가 마지막이므로, 다른 프로세스가 패키지를 읽을 수 있을 때는 비교할 명세가 이미 있습니다. 명세와 패키지는
    임시 폴더에 다 쓴 뒤 `os.replace` 로 옮기므로 덜 쓴 파일이 보이지 않습니다.
    """
    package_path, notes_path, manifest_path = (final / name for name in owned_names(publication.package))
    copied = staging / publication.package
    shutil.copytree(package_dir, copied, ignore=modelpackage.model_copy_ignore)
    if changed := modelpackage.diff_sources(publication.sources, modelpackage.hash_sources(copied)):
        raise PublishError(
            f"The source changed during the copy: {package_dir}\n{_indented(changed)}\n  → Publish again."
        )
    try:
        # 두 프로세스가 같은 버전을 동시에 발행하면 하나만 이 파일을 만듭니다.
        with open(notes_path, "x", encoding="utf-8", newline="\n") as file:
            created.append(notes_path)
            file.write(notes)
    except FileExistsError:
        raise PublishError(
            f"A file appeared in the meantime: {notes_path}\n  → Check whether two publishes ran into the same "
            f"version folder."
        ) from None
    staged_manifest = staging / MANIFEST_FILENAME
    staged_manifest.write_text(publication.render(), encoding="utf-8", newline="\n")
    os.replace(staged_manifest, manifest_path)
    created.append(manifest_path)
    try:
        os.replace(copied, package_path)
    except OSError as error:
        raise PublishError(
            f"Could not place the package folder: {package_path}\n"
            f"  {error}\n"
            "  → A folder of the same name appeared in the meantime. Check what is there."
        ) from None


def _remove(paths: list[Path]) -> list[Path]:
    """파일과 폴더를 지우고, 지우지 못한 경로를 반환합니다."""
    for path in paths:
        with contextlib.suppress(OSError):
            if path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink(missing_ok=True)
    return [path for path in paths if path.exists()]
