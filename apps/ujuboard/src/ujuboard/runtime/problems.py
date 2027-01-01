"""모델 코드를 읽거나 계산하다 실패한 예외를 실행 탭의 「문제」로 바꿉니다.

보드는 캐시의 모델 사본을 import 하므로(`runtime/snapshot.py`) 예외와 트레이스백에는 사본의 경로가 있습니다. 사용자가
고칠 파일은 모델 폴더에 있으므로 모두 모델 폴더의 경로로 바꿉니다.

위치에는 모델 패키지의 줄만 넣습니다. uju 와 표준 라이브러리의 줄은 전체 트레이스백에만 있습니다. 이름 오타처럼 uju 의
해석기가 찾은 오류는 트레이스백에 모델 패키지의 줄이 없고 메시지에 `<경로>:<줄> <정의>` 를 적으므로, 메시지에 적힌
위치도 넣습니다.
"""

from __future__ import annotations

import linecache
import re
import traceback
from collections.abc import Container, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, NamedTuple

#: 실패한 단계입니다. 한국어 화면의 이름은 프런트엔드의 `lib/messages.ts` 에 있습니다.
type Stage = Literal["Read code", "Compute"]
READ_CODE: Stage = "Read code"
COMPUTE: Stage = "Compute"


@dataclass(frozen=True)
class Location:
    """문제가 난 모델 코드의 줄 하나입니다."""

    #: 모델 폴더 기준의 파일 경로(`mymodel/core.py`)입니다.
    file: str
    #: 모델 폴더에 있는 파일의 절대 경로입니다. 화면이 VS Code 로 엽니다.
    path: str
    line: int
    #: 그 줄이 있는 함수의 이름입니다.
    function: str
    #: 함수가 그래프의 변수이면 그 이름입니다. 화면이 그 변수를 고릅니다.
    variable: str | None
    #: 그 줄의 소스입니다. 읽지 못하면 빈 문자열입니다.
    code: str


@dataclass(frozen=True)
class Problem:
    """화면에 보일 문제입니다."""

    stage: Stage
    #: 예외의 종류(`ZeroDivisionError`)입니다.
    kind: str
    #: 예외 메시지와 덧붙인 설명(`While computing: x(t=3)`)입니다.
    message: str
    #: 바깥 호출부터 실패한 줄까지의 순서입니다.
    locations: list[Location]
    #: 전체 트레이스백입니다.
    traceback: str


@dataclass(frozen=True)
class ModelFiles:
    """모델 사본의 파일을 모델 폴더의 파일로 바꿉니다."""

    package: str
    model_dir: Path
    #: 사본들이 있는 캐시 폴더입니다. 만들고 있는 사본의 임시 폴더도 이 아래에 있습니다.
    copies: Path

    def original(self, filename: str) -> Path | None:
        """모델 패키지의 파일이면 모델 폴더 기준의 상대 경로입니다. 아니면 `None` 입니다."""
        path = Path(filename)
        if self.package not in path.parts or not any(map(path.is_relative_to, (self.copies, self.model_dir))):
            return None
        start = len(path.parts) - 1 - path.parts[::-1].index(self.package)
        return Path(*path.parts[start:])


class _Line(NamedTuple):
    """예외에 적힌 소스의 줄입니다. 파일은 예외에 적힌 경로 그대로입니다."""

    filename: str
    number: int
    function: str
    code: str


def from_exception(error: BaseException, *, stage: Stage, files: ModelFiles, variables: Container[str] = ()) -> Problem:
    """예외를 「문제」로 바꿉니다. `variables` 는 그래프의 변수 이름입니다."""
    message = _message(error)
    text = "".join(traceback.format_exception(error))
    locations: list[Location] = []
    renamed: dict[str, str] = {}
    for line in [*_traceback_lines(error), *_message_lines(message, files)]:
        original = files.original(line.filename)
        if original is None:
            continue
        renamed[line.filename] = path = str(files.model_dir / original)
        locations.append(
            Location(
                file=original.as_posix(),
                path=path,
                line=line.number,
                function=line.function,
                variable=line.function if line.function in variables else None,
                code=line.code.strip(),
            )
        )
    # 한 경로가 다른 경로의 앞부분일 수 있으므로 긴 경로부터 바꿉니다.
    for filename in sorted(renamed, key=len, reverse=True):
        message = message.replace(filename, renamed[filename])
        text = text.replace(filename, renamed[filename])
    return Problem(stage, type(error).__name__, message, _without_repeats(locations), text)


def _message(error: BaseException) -> str:
    message = error.msg if isinstance(error, SyntaxError) else str(error)
    return "\n".join(filter(None, [message, *getattr(error, "__notes__", ())]))


def _traceback_lines(error: BaseException) -> Iterator[_Line]:
    for frame in traceback.extract_tb(error.__traceback__):
        yield _Line(frame.filename, frame.lineno or 0, frame.name, frame.line or "")
    # 문법 오류의 트레이스백은 import 하는 코드에서 끝납니다. 틀린 줄은 예외에 있습니다.
    if isinstance(error, SyntaxError) and error.filename:
        yield _Line(error.filename, error.lineno or 0, "", error.text or "")


def _message_lines(message: str, files: ModelFiles) -> Iterator[_Line]:
    """메시지에 `<경로>:<줄> <정의>` 로 적힌 줄입니다.

    경로에 빈칸이 있을 수 있어 폴더의 경로로 시작하는 곳을 찾습니다.
    """
    folders = "|".join(re.escape(str(folder)) for folder in (files.copies, files.model_dir))
    pattern = rf"(?P<path>(?:{folders})[^\n]*?\.py):(?P<line>\d+)(?: (?P<name>\w+))?"
    for match in re.finditer(pattern, message):
        number = int(match["line"])
        yield _Line(match["path"], number, match["name"] or "", linecache.getline(match["path"], number))


def _without_repeats(locations: list[Location]) -> list[Location]:
    """같은 줄이 여러 번 있으면 마지막 것만 남깁니다. 재귀 호출에서도 마지막 위치가 실패한 줄입니다."""
    found: dict[tuple[str, int], Location] = {}
    for location in locations:
        key = (location.path, location.line)
        found.pop(key, None)
        found[key] = location
    return list(found.values())
