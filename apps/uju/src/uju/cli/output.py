"""명령의 출력입니다. 출력 수준, 메시지 태그, 오류를 종료 코드로 바꾸는 일, `--json` 문서를 정의합니다.

`uju`, `ujuboard`, `ujucluster` 가 함께 씁니다. 인자를 읽는 일은 :mod:`uju.cli.args` 가 합니다.
"""

from __future__ import annotations

import contextlib
import json
import os
import select
import signal
import sys
import traceback
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import TextIO

from ..spec import ModelContractError
from ..tables.files import SameTableNameError

# =============================================================================
# 출력 수준
# =============================================================================
#: `-q` 의 수준입니다. 진행 상황과 `[ok]`, `[info]`, `[skip]` 줄을 출력하지 않습니다.
QUIET = -1
NORMAL = 0
#: `-v` 의 수준입니다. 평소에 출력하지 않는 줄도 출력합니다.
VERBOSE = 1

_verbosity = NORMAL


def verbosity() -> int:
    return _verbosity


def set_verbosity(level: int) -> None:
    global _verbosity
    _verbosity = int(level)


def is_quiet() -> bool:
    return _verbosity <= QUIET


def is_verbose() -> bool:
    return _verbosity >= VERBOSE


def narrate(message: str, **kwargs: object) -> None:
    """진행 상황을 한 줄 출력합니다. `-q` 면 출력하지 않습니다.

    명령의 답은 `print` 로 출력합니다. `uju cache dir` 의 경로나 `uju config show` 의 표는 `-q` 로도 나와야 합니다.
    """
    if not is_quiet():
        print(message, **kwargs)


def detail(message: str, **kwargs: object) -> None:
    """`-v` 일 때만 한 줄을 출력합니다."""
    if is_verbose():
        print(message, **kwargs)


# =============================================================================
# 메시지 태그
# =============================================================================
OK = "[ok]"
DONE = "[done]"
WARN = "[warning]"
INFO = "[info]"
SKIP = "[skip]"
#: 점검 항목 하나가 실패했습니다.
ERROR = "[error]"
#: 명령이 실패로 끝났습니다.
FAIL = "[failed]"

#: 항목의 상태와 그 태그입니다. 상태의 이름은 `--json` 문서의 ``status`` 와 같습니다.
TAGS: dict[str, str] = {"ok": OK, "info": INFO, "warning": WARN, "error": ERROR}

#: stderr 로 출력하는 상태입니다. `-q` 로도 출력합니다.
TO_STDERR: tuple[str, ...] = ("warning", "error")


def emit(
    status: str,
    message: str,
    *,
    prefix: str = "",
    tag: str | None = None,
    stderr: bool | None = None,
    **fields: object,
) -> None:
    """태그를 붙인 한 줄을 출력하고 항목으로 기록합니다(:func:`record`).

    태그와 스트림은 :data:`TAGS` 와 :data:`TO_STDERR` 가 정하고, `tag` 와 `stderr` 로 바꿀 수 있습니다. `-q` 는 stdout
    으로 가는 줄만 없애고 기록은 그대로 하므로 `--json` 문서와 종료 코드가 출력 수준에 따라 달라지지 않습니다.
    """
    to_stderr = status in TO_STDERR if stderr is None else stderr
    if to_stderr or not is_quiet():
        print(f"{prefix}{tag or TAGS[status]} {message}", file=sys.stderr if to_stderr else None)
    record(status, message, **fields)


def ok(message: str, **fields: object) -> None:
    emit("ok", message, **fields)


def info(message: str, **fields: object) -> None:
    emit("info", message, **fields)


def skip(message: str, **fields: object) -> None:
    emit("info", message, tag=SKIP, **fields)


def warn(message: str, **fields: object) -> None:
    emit("warning", message, **fields)


def error(message: str, **fields: object) -> None:
    emit("error", message, **fields)


def done(message: str, **fields: object) -> None:
    """명령이 끝났음을 한 줄로 알립니다. `-q` 로도 출력합니다."""
    print(f"{DONE} {message}")
    record("ok", message, **fields)


def fail(message: str, **fields: object) -> None:
    """명령이 실패했음을 한 줄로 알립니다.

    stdout 을 먼저 비웁니다. 출력이 파일이나 파이프로 가면 두 스트림의 버퍼가 따로 비워져 이 줄이 앞선 줄보다 먼저
    나옵니다.
    """
    sys.stdout.flush()
    emit("error", message, tag=FAIL, **fields)


# =============================================================================
# 오류와 종료 코드
# =============================================================================
#: 운영체제가 준 경로를 거절한 오류입니다. 없는 경로, 폴더 자리의 파일, 파일 자리의 폴더, 권한이 없는 경로입니다.
PATH_REFUSALS: tuple[type[OSError], ...] = (
    FileNotFoundError,
    FileExistsError,
    NotADirectoryError,
    IsADirectoryError,
    PermissionError,
)

#: 사용자에게 보일 문구를 담아 발생시키는 예외와 :data:`PATH_REFUSALS` 입니다. `[failed]` 한 줄과 종료 코드 1 로
#: 바꿉니다. 다른 예외는 프로그램의 오류이므로 traceback 을 그대로 출력합니다. 그 밖의 `OSError` 도 그렇습니다.
#: `uju` 가 넘기는 기본값입니다. `ujuboard` 는 `BoardError` 를 더하고, `ujucluster` 는 `ClusterError` 만 넘깁니다.
EXPECTED_ERRORS: tuple[type[BaseException], ...] = (
    ValueError,
    *PATH_REFUSALS,
    KeyError,
    ModelContractError,
    SameTableNameError,
)

#: Ctrl-C 로 중단한 명령의 종료 코드입니다. 셸이 SIGINT 로 끝난 프로세스에 쓰는 값과 같습니다.
EXIT_INTERRUPTED = 128 + signal.SIGINT


def exit_code(run: Callable[[], int], errors: tuple[type[BaseException], ...] = EXPECTED_ERRORS) -> int:
    """명령을 실행하고 종료 코드를 반환합니다. 예상된 오류와 Ctrl-C 는 `[failed]` 한 줄로 바꿉니다.

    문구를 담은 `SystemExit` 도 예상된 오류입니다. 정수를 담은 `SystemExit` 은 그대로 통과시킵니다. `-v` 면 traceback 도
    출력합니다. `--json` 이면 문서를 쓰기 전에 중단한 것이므로 stdout 은 비어 있습니다.

    stdout 을 읽던 쪽이 먼저 닫은 파이프(`uju ... | head`)는 오류가 아닙니다. 아무것도 더 쓰지 않고 끝냅니다.
    """
    try:
        return run()
    except (*errors, BrokenPipeError, KeyboardInterrupt, SystemExit) as failure:
        if isinstance(failure, SystemExit) and not isinstance(failure.code, str):
            raise
        if isinstance(failure, BrokenPipeError):
            if _stdout_reader_left():
                return 1
            if not isinstance(failure, errors):
                raise
        if is_verbose():
            traceback.print_exc()
        fail(_failure_message(failure))
        return EXIT_INTERRUPTED if isinstance(failure, KeyboardInterrupt) else 1


def _stdout_reader_left() -> bool:
    """stdout 을 읽던 쪽이 닫았는지입니다. 닫힌 파이프는 다른 스트림이나 소켓의 것일 수도 있습니다.

    닫았으면 남은 출력을 버립니다. 그러지 않으면 인터프리터가 끝나며 stdout 을 비우다 같은 오류를 또 냅니다.
    """
    make_poll = getattr(select, "poll", None)
    if make_poll is None:
        # Windows 에는 `poll` 이 없고, 닫힌 파이프도 `BrokenPipeError` 로 알리지 않습니다.
        return False
    try:
        fd = sys.stdout.fileno()
        poll = make_poll()
        # macOS 는 기다릴 일을 정하지 않으면 닫힌 파이프도 알리지 않습니다.
        poll.register(fd, select.POLLOUT)
        left = any(event & (select.POLLERR | select.POLLHUP) for _fd, event in poll.poll(0))
    except (OSError, ValueError):
        return False
    if left:
        with contextlib.suppress(OSError):
            os.dup2(os.open(os.devnull, os.O_WRONLY), fd)
    return left


def _failure_message(failure: BaseException) -> str:
    if isinstance(failure, KeyboardInterrupt):
        return "Interrupted by Ctrl-C. Outputs being written are incomplete."
    # 운영체제가 낸 오류의 `str()` 은 `[Errno 17] File exists: 'out'` 꼴입니다. 까닭과 경로만 남깁니다.
    if isinstance(failure, PATH_REFUSALS) and failure.strerror and failure.filename is not None:
        return f"{failure.strerror}: {failure.filename}"
    # `KeyError` 의 `str()` 은 문구를 따옴표로 감쌉니다.
    if isinstance(failure, KeyError) and len(failure.args) == 1:
        return str(failure.args[0])
    return str(failure)


# =============================================================================
# 항목의 기록과 `--json` 문서
# =============================================================================
#: `--json` 문서의 ``format_version`` 입니다. 키를 없애거나 뜻을 바꾸면 올립니다. 키를 추가할 때는 올리지 않습니다.
JSON_FORMAT_VERSION = 1


@dataclass
class Findings:
    """`--json` 으로 실행한 명령이 모은 항목과 사실입니다. 태그를 붙여 출력한 줄이 모두 항목으로 들어옵니다."""

    #: 문서를 쓸 곳입니다. `--json` 을 켜기 전의 stdout 입니다.
    stdout: TextIO
    items: list[dict[str, object]] = field(default_factory=list)
    #: 항목이 아닌 값입니다. 명령이 문서의 필드로 옮깁니다.
    facts: dict[str, object] = field(default_factory=dict)
    #: 지금 진행하는 점검의 이름입니다(:func:`check_section`).
    name: str = ""

    @contextlib.contextmanager
    def check(self, name: str) -> Iterator[None]:
        previous, self.name = self.name, name
        try:
            yield
        finally:
            self.name = previous

    def add(self, status: str, message: str, **fields: object) -> None:
        """항목 하나를 추가합니다. 값이 ``None`` 인 필드는 넣지 않습니다."""
        given = {key: value for key, value in fields.items() if value is not None}
        self.items.append({"name": self.name, "status": status, "message": message, **given})


_findings: Findings | None = None

#: 지금 열린 :func:`tally` 의 집계들입니다. 항목 하나가 모든 집계에 더해집니다.
_tallies: list[Counter[str]] = []


@contextlib.contextmanager
def json_output(enabled: bool) -> Iterator[Findings | None]:
    """`--json` 이면 이 블록에서 사람이 읽는 줄을 stderr 로 출력하고, stdout 에는 :func:`emit_json` 의 문서만 씁니다."""
    global _findings
    if not enabled:
        yield None
        return
    _findings = Findings(stdout=sys.stdout)
    try:
        with contextlib.redirect_stdout(sys.stderr):
            yield _findings
    finally:
        _findings = None


@contextlib.contextmanager
def tally() -> Iterator[Counter[str]]:
    """이 블록에서 기록한 항목의 수를 상태마다 셉니다. `--json` 이 아니어도 셉니다."""
    counts: Counter[str] = Counter()
    _tallies.append(counts)
    try:
        yield counts
    finally:
        _tallies.remove(counts)


def check_section(name: str) -> contextlib.AbstractContextManager[None]:
    """이 블록에서 기록한 항목의 ``name`` 을 정합니다. 스크립트는 문구 대신 이 이름으로 항목을 찾습니다."""
    return _findings.check(name) if _findings is not None else contextlib.nullcontext()


def record(status: str, message: str, **fields: object) -> None:
    """항목 하나를 출력하지 않고 기록만 합니다."""
    for counts in _tallies:
        counts[status] += 1
    if _findings is not None:
        _findings.add(status, message, **fields)


def record_fact(key: str, value: object) -> None:
    """항목이 아닌 값을 `--json` 문서에 쓰도록 기록합니다."""
    if _findings is not None:
        _findings.facts[key] = value


def findings() -> Findings | None:
    """`--json` 으로 실행 중이면 지금까지 모은 것을, 아니면 ``None`` 을 반환합니다."""
    return _findings


def emit_json(document: Mapping[str, object]) -> None:
    """JSON 문서 하나를 stdout 에 씁니다. 맨 앞에 ``format_version`` 을 넣습니다."""
    body = {"format_version": JSON_FORMAT_VERSION, **document}
    text = json.dumps(body, ensure_ascii=False, indent=2, default=_json_default)
    print(text, file=_findings.stdout if _findings is not None else sys.stdout)


def _json_default(value: object) -> object:
    return sorted(value, key=str) if isinstance(value, (set, frozenset)) else str(value)
