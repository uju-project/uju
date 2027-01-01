r"""작업 폴더와 산출물 폴더의 경로를 다루는 함수입니다.

조정자는 Windows 서버에서 실행하지만 테스트는 Linux 에서도 실행합니다. 그래서 실행 중인 OS 가 아니라 문자열의 모양으로
경로를 읽습니다. `\\server\share` 나 `C:\` 로 시작하면 Windows 경로이고, 아니면 POSIX 경로입니다. 노드가 읽고 쓰는
위치는 모두 이 모듈이 정합니다.
"""

from __future__ import annotations

import ntpath
import posixpath
import re
from types import ModuleType

_WINDOWS = re.compile(r"\\\\|[A-Za-z]:[\\/]")


def _rules(path: str) -> ModuleType:
    """경로 모양에 맞는 규칙(`ntpath` 또는 `posixpath`)입니다."""
    return ntpath if _WINDOWS.match(path) else posixpath


def is_unc(path: str) -> bool:
    r"""`\\server\share\…` 꼴의 UNC 경로인지 확인합니다."""
    return path.startswith("\\\\") and "\\" in path.strip("\\")


def is_absolute(path: str) -> bool:
    """절대 경로인지 확인합니다."""
    return _rules(path) is ntpath or path.startswith("/")


def is_same_folder(left: str, right: str) -> bool:
    """두 경로가 같은 폴더를 가리키는지 확인합니다. Windows 경로는 대소문자와 구분자(`/`, `\\`)를 가리지 않습니다."""
    return _folder_key(left) == _folder_key(right)


def _folder_key(path: str) -> str:
    rules = _rules(path)
    return rules.normcase(rules.normpath(path))


def folder_name(path: str) -> str:
    """경로의 마지막 폴더 이름입니다."""
    return re.split(r"[\\/]", path.rstrip("\\/"))[-1]


def default_out_dir(work_dir: str) -> str:
    r"""산출물 폴더의 기본값 `<작업 폴더>\out` 입니다."""
    return _rules(work_dir).join(work_dir, "out")


def part_dir(out_dir: str, index: int) -> str:
    r"""구간 `index` 의 산출물 폴더 `<out>\parts\<index>` 입니다."""
    return _rules(out_dir).join(out_dir, "parts", str(index))


def task_log(out_dir: str, kind: str, index: int) -> str:
    """태스크의 출력을 남기는 파일입니다. 사용자 신원으로 실행하는 래퍼가 씁니다."""
    if kind == "run":
        return _rules(out_dir).join(part_dir(out_dir, index), "task.out.log")
    name = f"retry.{index}" if kind == "retry" else kind
    return _rules(out_dir).join(out_dir, f"{name}.out.log")
