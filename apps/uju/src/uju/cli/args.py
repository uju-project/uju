"""명령의 인자입니다. 쉼표로 나눈 목록, 프로세스 수, 모든 명령이 받는 전역 옵션을 정의합니다.

`uju`, `ujuboard`, `ujucluster` 가 함께 씁니다. 출력은 :mod:`uju.cli.output` 이 합니다.

이름을 여러 개 받는 인자는 모두 쉼표로 나눕니다. ``nargs="+"`` 는 뒤에 오는 위치 인자까지 목록에 넣으므로 쓰지
않습니다. ``--vars A B build/dir`` 이면 ``build/dir`` 도 변수 이름이 됩니다.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

from uju.plural import counted

from .. import machine
from ..cacheroot import CACHE_DIR_ENV
from . import output


# =============================================================================
# 여러 명령이 함께 쓰는 인자
# =============================================================================
def split_names(value: str | None) -> list[str]:
    """쉼표로 나눈 이름의 목록입니다. 빈 이름은 버립니다. ``"A, B ,"`` 는 ``["A", "B"]`` 입니다."""
    names = (name.strip() for name in (value or "").split(","))
    return [name for name in names if name]


def refuse_overwrite(paths: Iterable[Path], *, force: bool) -> None:
    """이미 있는 파일이 있으면 중단합니다. `--force` 를 받은 명령은 ``force`` 로 그냥 덮어씁니다."""
    existing = [str(path) for path in paths if path.exists()]
    if existing and not force:
        problem = counted(len(existing), "file already exists", "files already exist")
        raise ValueError(f"{problem}; use --force to overwrite: {', '.join(existing)}")


def add_vars_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--vars",
        metavar="NAME[,NAME]",
        help=(
            "Variables and times to record. The syntax is NAME | NAME(time) | NAME(start:end:step), and a range "
            "includes both ends (same meaning as range in uju.toml). Each combination is a separate build. Default: "
            "[[run.vars]] in uju.toml."
        ),
    )


def add_json_argument(parser: argparse.ArgumentParser, subject: str) -> None:
    """``--json`` 을 추가합니다. ``subject`` 는 출력하는 내용입니다(``"the check results"``)."""
    parser.add_argument(
        "--json",
        action="store_true",
        help=(
            f"Write {subject} to stdout as one JSON document. Scripts should rely on the keys of this document and "
            "the exit code, not on message wording (the exit code is the same with or without it). "
            "Default: human-readable output."
        ),
    )


def add_cache_dir_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--cache-dir",
        metavar="CACHE_DIR",
        default=None,
        help=(
            "Cache root (the build cache, and the table pools in pools/ under it). Precedence: --cache-dir > "
            f"{CACHE_DIR_ENV} > user cache. Default: the later entries (`uju cache show` tells which one applies)."
        ),
    )


def add_no_build_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--no-build",
        action="store_true",
        help=(
            "If the cache does not have the build, stop with a non-zero code instead of building (for CI and batch). "
            "Default: build when missing."
        ),
    )


def add_version_argument(parser: argparse.ArgumentParser, version: str) -> None:
    parser.add_argument("--version", action="version", version=f"%(prog)s {version}")


# =============================================================================
# 프로세스 수
# =============================================================================
def add_jobs_argument(parser: argparse.ArgumentParser, help_text: str) -> None:
    """``-j/--jobs [N]`` 를 추가합니다. ``N`` 을 생략하면 0 이고, :func:`resolve_jobs` 가 프로세스 수를 정합니다."""
    parser.add_argument("-j", "--jobs", nargs="?", const=0, type=int, default=None, metavar="N", help=help_text)


def resolve_jobs(jobs: int, data_bytes: int | None = None) -> int:
    """``-j`` 의 값으로 워커 수를 정하고, 왜 그 수인지 출력합니다.

    0 이면 가용 메모리로 정합니다(:func:`uju.machine.default_jobs`). 사용자가 적은 수가 가용 메모리에 비해 많으면
    경고만 하고 그대로 씁니다.
    """
    if jobs <= 0:
        workers, why = machine.default_jobs(data_bytes)
        output.narrate(f"{counted(workers, 'worker')} (auto): {why}. Use -j N to change it.")
        return workers
    budget = machine.memory_budget_jobs(data_bytes)
    if budget is None:
        return jobs
    per_job = machine.describe_per_job(data_bytes)
    if jobs > budget:
        gib = (machine.available_memory_bytes() or 0) / 1024**3
        output.warn(
            f"{counted(jobs, 'worker')} is more than the {gib:.1f} GiB of available memory can carry "
            f"({per_job} -> {budget}). Continuing anyway; lower -j if it runs out of memory."
        )
    else:
        output.detail(f"{counted(jobs, 'worker')} (given); the current budget is {budget} ({per_job}).")
    return jobs


# =============================================================================
# 전역 옵션
# =============================================================================
# 전역 옵션은 서브커맨드의 앞과 뒤 어디에 적어도 됩니다. argparse 는 서브커맨드 이름 뒤의 토큰을 모두 그 서브파서에
# 넘기므로 옵션을 파서마다 추가합니다. 서브파서의 값이 앞에서 받은 값을 덮어쓰지 않도록 파서의 깊이마다 다른
# 이름(`app_dir`, `app_dir@1`, …)에 저장하고, 인자를 모두 읽은 뒤 `_collect` 가 하나로 모읍니다.

DIRECTORY_FLAGS = ("-C", "--directory")
MODEL_FLAGS = ("--model",)
QUIET_FLAGS = ("-q", "--quiet")
VERBOSE_FLAGS = ("-v", "--verbose")

#: 전역 옵션의 값이 이름공간에 저장되는 이름입니다.
DIRECTORY_DEST = "app_dir"
MODEL_DEST = "model_dir"
QUIET_DEST = "quiet"
VERBOSE_DEST = "verbose"

MODEL_HELP = (
    "Model folder: the folder that directly contains the model package (a model project or a published "
    "<version> folder). It is set independently of uju.toml (the one -C points to) and works the same before or "
    "after the subcommand. Default: [model] path in uju.toml, or else the model package directly under the "
    "work folder."
)
QUIET_HELP = (
    "Quiet: hide progress lines and per-item [ok], [info] and [skip] lines. The closing [done] line and "
    "[warning], [error] and [failed] lines stay, and the command's answer (paths, tables, the --json document) "
    "and exit code do not change. Cannot be combined with -v. Default: normal output."
)
VERBOSE_HELP = (
    "Verbose: also print lines that are normally computed and dropped (such as the chosen precedence entry "
    "or the computed budget). Can be repeated (-vv); commands with nothing more to print are unchanged. "
    "Cannot be combined with -q. Default: normal output."
)


def _parser_tree(parser: argparse.ArgumentParser, depth: int = 0) -> Iterator[tuple[argparse.ArgumentParser, int]]:
    """파서와 그 아래의 모든 서브파서를 깊이와 함께 반환합니다."""
    yield parser, depth
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for child in action.choices.values():
                yield from _parser_tree(child, depth + 1)


def _add_global_option(
    parser: argparse.ArgumentParser, flags: tuple[str, ...], dest: str, *, default: object = None, **options: object
) -> None:
    """파서 트리의 모든 파서에 옵션을 추가합니다. 서브파서를 모두 만든 뒤에 불러야 합니다."""
    for target, depth in _parser_tree(parser):
        if depth == 0:
            target.add_argument(*flags, dest=dest, default=default, **options)
        else:
            target.add_argument(*flags, dest=f"{dest}@{depth}", default=argparse.SUPPRESS, **options)


def _collect(namespace: argparse.Namespace, dest: str) -> list:
    """깊이마다 저장한 값을 모으고 `이름@깊이` 항목을 지웁니다. 옵션을 받지 않은 깊이는 빠집니다."""
    values = [getattr(namespace, dest)]
    for key in [key for key in vars(namespace) if key.startswith(f"{dest}@")]:
        values.append(getattr(namespace, key))
        delattr(namespace, key)
    return [value for value in values if value]


def add_directory_argument(parser: argparse.ArgumentParser, help_text: str, *, metavar: str = "WORK_DIR") -> None:
    """``-C/--directory`` 를 추가합니다. ``metavar`` 는 `uju.toml` 작업 폴더가 아니면 바꿉니다."""
    _add_global_option(parser, DIRECTORY_FLAGS, DIRECTORY_DEST, action="append", metavar=metavar, help=help_text)


def add_model_argument(parser: argparse.ArgumentParser, help_text: str = MODEL_HELP) -> None:
    _add_global_option(parser, MODEL_FLAGS, MODEL_DEST, action="append", metavar="MODEL_DIR", help=help_text)


def add_verbosity_argument(parser: argparse.ArgumentParser, verbose_help: str = VERBOSE_HELP) -> None:
    """``-q`` 와 ``-v`` 를 추가합니다. ``-v`` 로 더 출력하는 줄은 실행 파일마다 달라 도움말을 바꿀 수 있습니다."""
    _add_global_option(parser, QUIET_FLAGS, QUIET_DEST, default=False, action="store_true", help=QUIET_HELP)
    _add_global_option(parser, VERBOSE_FLAGS, VERBOSE_DEST, default=0, action="count", help=verbose_help)


def resolve_directory(parser: argparse.ArgumentParser, namespace: argparse.Namespace) -> None:
    """서브커맨드의 앞뒤에서 받은 ``-C`` 를 하나로 모아 ``namespace.app_dir`` 에 저장합니다."""
    _resolve_folder(parser, namespace, DIRECTORY_DEST, "-C/--directory")


def resolve_model(parser: argparse.ArgumentParser, namespace: argparse.Namespace) -> None:
    """서브커맨드의 앞뒤에서 받은 ``--model`` 을 하나로 모아 ``namespace.model_dir`` 에 저장합니다."""
    _resolve_folder(parser, namespace, MODEL_DEST, "--model")


def _resolve_folder(parser: argparse.ArgumentParser, namespace: argparse.Namespace, dest: str, label: str) -> None:
    """같은 폴더를 여러 번 적은 것은 괜찮고, 서로 다른 폴더를 적었으면 사용법 오류로 중단합니다."""
    given = [folder for folders in _collect(namespace, dest) for folder in folders]
    if len({os.path.normcase(os.path.abspath(os.path.expanduser(folder))) for folder in given}) > 1:
        parser.error(
            f"{label} was given different folders: {', '.join(given)}. Give one folder, before or after the subcommand"
        )
    setattr(namespace, dest, given[0] if given else None)


def resolve_verbosity(parser: argparse.ArgumentParser, namespace: argparse.Namespace) -> None:
    """서브커맨드의 앞뒤에서 받은 ``-q`` 와 ``-v`` 로 출력 수준을 정합니다. 둘을 함께 적으면 사용법 오류로 중단합니다.

    ``-v`` 는 적은 횟수를 더합니다. 옵션이 없어도 보통 수준으로 되돌립니다. 한 프로세스가 `main()` 을 여러 번 부를 때
    앞 호출의 수준이 남지 않게 합니다.
    """
    namespace.quiet = bool(_collect(namespace, QUIET_DEST))
    namespace.verbose = sum(_collect(namespace, VERBOSE_DEST))
    if namespace.quiet and namespace.verbose:
        parser.error("-q/--quiet and -v/--verbose cannot be combined; choose one output level")
    output.set_verbosity(output.QUIET if namespace.quiet else namespace.verbose)


# =============================================================================
# 위치 인자를 읽기 전에 인자 목록을 고치기
# =============================================================================
def first_positional(parser: argparse.ArgumentParser, argv: list[str]) -> int | None:
    """``parser`` 가 위치 인자로 읽을 첫 토큰의 위치입니다. 없으면 None 입니다.

    옵션의 값은 건너뜁니다. ``-C build export`` 의 첫 위치 인자는 ``export`` 입니다.
    """
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--":
            return index + 1 if index + 1 < len(argv) else None
        if not token.startswith("-") or token == "-":
            return index
        index += 1 + _option_value_count(parser, argv, index)
    return None


def _option_value_count(parser: argparse.ArgumentParser, argv: list[str], index: int) -> int:
    """``argv[index]`` 의 옵션이 뒤에서 값으로 읽는 토큰의 수입니다. 모르는 옵션은 0 입니다."""
    action = parser._option_string_actions.get(argv[index])
    if action is None:
        return 0
    following = 0
    while index + 1 + following < len(argv) and not argv[index + 1 + following].startswith("-"):
        following += 1
    if action.nargs is None or action.nargs == argparse.OPTIONAL:
        return min(1, following)
    if isinstance(action.nargs, int):
        return min(action.nargs, following)
    return following


def _is_global_option(token: str) -> bool:
    """전역 옵션인지 확인합니다. 값을 붙여 쓴 `-CDIR`, `--model=DIR` 과 묶어 쓴 `-vv` 도 전역 옵션입니다."""
    if token in DIRECTORY_FLAGS + MODEL_FLAGS + QUIET_FLAGS + VERBOSE_FLAGS:
        return True
    if token.startswith(("--directory=", "--model=", "-C")):
        return True
    return len(token) > 2 and token[0] == "-" and set(token[1:]) <= {"q", "v"}


def hoist_global_options(argv: list[str]) -> list[str]:
    """첫 위치 인자 뒤에 있는 전역 옵션을 맨 끝으로 옮긴 인자 목록입니다. ``--`` 뒤의 토큰은 그대로 둡니다.

    argparse 는 이어져 있는 위치 인자를 한 번에 읽습니다. ``uju run DIR -C app POS`` 이면 ``DIR`` 만 보고 생략할 수
    있는 다음 위치 인자(``nargs="?"``)를 빈 값으로 정한 뒤, 뒤에 온 ``POS`` 를 남는 인자로 거절합니다.
    """
    kept: list[str] = []
    moved: list[str] = []
    seen_positional = False
    index = 0
    while index < len(argv):
        token = argv[index]
        if token == "--":
            return kept + moved + argv[index:]
        if seen_positional and _is_global_option(token):
            width = 2 if token in DIRECTORY_FLAGS + MODEL_FLAGS else 1
            moved += argv[index : index + width]
            index += width
            continue
        seen_positional = seen_positional or not token.startswith("-") or token == "-"
        kept.append(token)
        index += 1
    return kept + moved


# =============================================================================
# 파서
# =============================================================================
class CommandParser(argparse.ArgumentParser):
    """세 실행 파일의 파서입니다. 서브커맨드의 파서도 같은 클래스입니다.

    전역 옵션을 위치 인자 사이에 적어도 읽습니다. 옵션 이름을 줄여 쓰면 사용법 오류입니다. 줄인 이름을 받으면 같은
    글자로 시작하는 옵션을 추가할 때 그 이름을 쓰던 스크립트가 실패합니다.
    """

    def __init__(self, **options) -> None:
        super().__init__(allow_abbrev=False, **options)
        self.register("action", "parsers", _Subcommands)

    def parse_known_args(self, args=None, namespace=None):
        argv = sys.argv[1:] if args is None else list(args)
        return super().parse_known_args(hoist_global_options(argv), namespace)


class _Subcommands(argparse._SubParsersAction):
    """서브커맨드 목록입니다. 설명을 따로 적지 않은 명령은 목록의 한 줄 설명을 자신의 도움말에도 보입니다."""

    def add_parser(self, name: str, *, help: str, **options) -> argparse.ArgumentParser:
        # argparse 는 `help` 의 `%%` 만 `%` 로 바꾸고 `description` 은 그대로 출력합니다.
        return super().add_parser(name, help=help, **{"description": help.replace("%%", "%"), **options})
