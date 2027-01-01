"""`uju cache` 입니다. 빌드 캐시, 표 풀, 엔진 아티팩트를 보여 주고 지웁니다."""

from __future__ import annotations

import argparse
import contextlib
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

from uju import cacheroot, machine
from uju.build import cache as buildcache
from uju.plural import counted

from . import args as cli_args
from . import output as cli_output

#: `prune` 이 항목을 남기는 기간의 기본값입니다(일).
DEFAULT_MAX_AGE_DAYS = 30


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "cache",
        help="Show and clean the cache (build entries and table pools)",
        description=(
            "Entries are managed by fingerprint so that a build with the same conditions is not built again. Table "
            "pools live in pools/ under the same root. The root is chosen as --cache-dir > UJU_CACHE_DIR > user "
            "cache, and `show` also tells which one was chosen."
        ),
    )
    # 하위 명령을 생략하면 `show` 입니다.
    parser.set_defaults(action="show", cache_dir=None)
    actions = parser.add_subparsers(dest="action", metavar="ACTION")

    show = actions.add_parser("show", help="Show the cache root, its source and the entries (always exits 0)")
    show.add_argument(
        "--json",
        action="store_true",
        help="Print JSON instead of a human-readable table (for scripts).",
    )

    prune = actions.add_parser("prune", help="Delete old entries")
    prune.add_argument(
        "--days",
        type=int,
        default=DEFAULT_MAX_AGE_DAYS,
        metavar="N",
        help=f"Delete entries not used for more than this many days. Default: {DEFAULT_MAX_AGE_DAYS}.",
    )
    prune.add_argument(
        "--check",
        action="store_true",
        help="Show what would be deleted without deleting. Default: delete.",
    )

    clean = actions.add_parser("clean", help="Delete the whole cache")
    clean.add_argument(
        "--force",
        action="store_true",
        help="Delete. Default: show what would be deleted and stop.",
    )

    where = actions.add_parser(
        "dir", help="Print only the path of the chosen cache root to stdout (for scripts, always exits 0)"
    )

    for action in (show, prune, clean, where):
        cli_args.add_cache_dir_argument(action)


def run(args: argparse.Namespace) -> int:
    root = cacheroot.cache_root(args.cache_dir)
    match args.action:
        case "prune":
            return prune(root, args.days, check=args.check)
        case "clean":
            return clean(root, force=args.force)
        case "dir":
            return print_dir(root)
        case _:
            return show(root, as_json=getattr(args, "json", False))


# =============================================================================
# 캐시의 내용
# =============================================================================
@dataclass(frozen=True)
class Entry:
    """지우는 단위 하나입니다. 빌드 항목과 표 풀은 폴더이고, 엔진 아티팩트는 파일입니다."""

    path: Path
    size: int
    used_at: float
    #: 종류마다 다른 값입니다. `--json` 에 그대로 넣습니다.
    details: dict[str, object] = field(default_factory=dict)

    def as_dict(self) -> dict[str, object]:
        return {
            "fingerprint": self.path.name,
            "path": str(self.path),
            **self.details,
            "bytes": self.size,
            "used_at": self.used_at,
        }

    @property
    def incomplete_mark(self) -> str:
        return "" if self.details["complete"] else "  [incomplete]"


class Contents(NamedTuple):
    """캐시 폴더에 있는 항목입니다."""

    builds: list[Entry]
    pools: list[Entry]
    engine: list[Entry]

    def everything(self) -> list[Entry]:
        return [*self.builds, *self.pools, *self.engine]

    def unused_since(self, moment: float) -> Contents:
        """`moment` 뒤로 쓰지 않은 항목만 남깁니다."""
        return Contents(*([entry for entry in entries if entry.used_at < moment] for entries in self))


def scan(root: cacheroot.CacheRoot) -> Contents:
    """캐시 폴더의 항목을 모읍니다. 만들다 중단한 것도 포함합니다."""
    return Contents(
        builds=[_build_entry(folder) for folder in buildcache.entries(root.path)],
        pools=[_pool_entry(folder) for folder in _children(root.pools) if folder.is_dir()],
        engine=[_engine_entry(file) for file in _children(root.engine) if file.is_file()],
    )


def _children(folder: Path) -> list[Path]:
    return sorted(folder.iterdir()) if folder.is_dir() else []


def _build_entry(folder: Path) -> Entry:
    marker = buildcache.read_marker(folder)
    details = {
        "complete": buildcache.is_complete(folder),
        "package": marker.get("package", ""),
        "products": marker.get("products", []),
        "outputs": marker.get("outputs", []),
    }
    return Entry(folder, _bytes(folder), buildcache.used_at(folder), details)


def _pool_entry(folder: Path) -> Entry:
    # 표 풀 모듈은 pandas 를 임포트하므로 `--help` 가 느려지지 않게 여기서 임포트합니다.
    from uju.tables.poolcache import POOL_MANIFEST

    return Entry(folder, _bytes(folder), _modified_at(folder), {"complete": (folder / POOL_MANIFEST).is_file()})


def _engine_entry(file: Path) -> Entry:
    return Entry(file, _bytes(file), _modified_at(file))


def _bytes(path: Path) -> int:
    """파일 또는 폴더의 크기입니다. 그사이 다른 프로세스가 지운 파일은 세지 않습니다."""
    total = 0
    for file in [path] if path.is_file() else path.rglob("*"):
        with contextlib.suppress(OSError):
            total += file.stat().st_size if file.is_file() else 0
    return total


def _modified_at(path: Path) -> float:
    """수정 시각입니다. 표 풀과 엔진 아티팩트는 쓸 때마다 이 시각을 바꿉니다."""
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _size(entries: list[Entry]) -> str:
    return machine.human_bytes(sum(entry.size for entry in entries))


def _last_used(entry: Entry) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(entry.used_at)) if entry.used_at else "-"


# =============================================================================
# 하위 명령
# =============================================================================
def show(root: cacheroot.CacheRoot, as_json: bool = False) -> int:
    """캐시 폴더와 항목을 보여 줍니다. 점검하는 명령이 아니므로 언제나 0 을 반환합니다."""
    contents = scan(root)
    if as_json:
        location = {"source": root.source, "writable": root.writable, "fallback_reason": root.fallback_reason}
        cli_output.emit_json(
            {
                "root": str(root.path),
                **location,
                "entries": [entry.as_dict() for entry in contents.builds],
                "table_pool": {
                    "root": str(root.pools),
                    **location,
                    "entries": [entry.as_dict() for entry in contents.pools],
                },
                "engine_artifacts": {
                    "root": str(root.engine),
                    "entries": [entry.as_dict() for entry in contents.engine],
                },
            }
        )
        return 0

    print(f"Cache root: {root.path}   ({root.source})")
    _warn_about_root(root)
    if long := cacheroot.long_path_warning(root.path):
        cli_output.warn(long)
    _print_builds(contents.builds)
    print()
    print(f"Engine artifact cache: {root.engine}   ({len(contents.engine)} artifacts, {_size(contents.engine)})")
    print()
    print(f"Table pool cache: {root.pools}")
    _print_pools(contents.pools)
    return 0


def _warn_about_root(root: cacheroot.CacheRoot) -> None:
    if not root.writable:
        cli_output.warn(f"Not writable; the cache cannot be used: {root.fallback_reason}")
    elif root.fallback_reason:
        cli_output.warn(f"Fell back to the next entry in the precedence: {root.fallback_reason}")


def _print_builds(builds: list[Entry]) -> None:
    if not builds:
        cli_output.info("No entries; no combination has been built yet.")
        return
    print(f"{counted(len(builds), 'entry')}, {_size(builds)}")
    print()
    print(f"  {'fingerprint':<18}{'size':>10}  {'last used':<18}what")
    for entry in builds:
        print(
            f"  {entry.path.name:<18}{_size([entry]):>10}  {_last_used(entry):<18}"
            f"{_describe_build(entry.details)}{entry.incomplete_mark}"
        )


def _describe_build(details: dict[str, object]) -> str:
    """빌드한 패키지, 상품, 출력입니다. 출력이 많으면 앞의 셋만 적습니다."""
    products = ",".join(details["products"]) or "-"
    names = [str(name) for name in details["outputs"]]
    if not names:
        return f"{details['package']}/{products} "
    shown = ", ".join(names) if len(names) <= 4 else f"{', '.join(names[:3])}, …"
    return f"{details['package']}/{products} {len(names)} outputs: {shown}"


def _print_pools(pools: list[Entry]) -> None:
    from uju.tables import poolcache

    if not pools:
        cli_output.info("No entries; no table pool has been built yet.")
        return
    print(
        f"{counted(len(pools), 'entry')}, {_size(pools)}"
        f" (kept automatically: the newest {poolcache.CACHE_KEEP} + those used within 24 hours,"
        f" up to {poolcache.CACHE_KEEP_MAX}, within {machine.human_bytes(poolcache.CACHE_BYTES_MAX)} in total)"
    )
    for entry in pools:
        print(f"  {entry.path.name:<34}{_size([entry]):>10}  {_last_used(entry)}{entry.incomplete_mark}")


def print_dir(root: cacheroot.CacheRoot) -> int:
    """캐시 폴더의 경로만 stdout 에 출력합니다.

    스크립트가 `$(uju cache dir)` 로 받으므로 경고는 stderr 에 출력합니다.
    """
    _warn_about_root(root)
    print(root.path)
    return 0


def prune(root: cacheroot.CacheRoot, days: int, check: bool = False) -> int:
    """`days` 일 넘게 쓰지 않은 항목을 지웁니다. `check` 이면 지울 항목만 보여 줍니다.

    실행 중인 프로세스가 쓰는 항목과 지금 만들고 있는 폴더는 방금 쓴 것이므로 지우지 않습니다.
    """
    if days < 0:
        raise ValueError("--days must be 0 or more.")
    stale = scan(root).unused_since(time.time() - days * 86400)
    entries = stale.everything()
    if not entries:
        cli_output.skip(f"No entries unused for more than {days} days: {root.path}")
        return 0
    for kind, group in (("", stale.builds), ("[table pool] ", stale.pools), ("[engine] ", stale.engine)):
        for entry in group:
            print(f"  {kind}{entry.path.name}  {_size([entry])}  last used {_last_used(entry)}")
    if check:
        cli_output.info(
            f"{counted(len(entries), 'entry')}, {_size(entries)} would be deleted (--check, so nothing is deleted)"
        )
        return 0
    _delete(entries)
    return 0


def clean(root: cacheroot.CacheRoot, force: bool = False) -> int:
    """캐시 폴더의 항목을 모두 지웁니다. `force` 가 아니면 지울 항목만 보여 줍니다."""
    contents = scan(root)
    entries = contents.everything()
    if not entries:
        cli_output.skip(f"Nothing to delete: {root.path}")
        return 0
    if force:
        _delete(entries)
        return 0
    for kind, group, folder in (
        ("build entries", contents.builds, root.path),
        ("table pools", contents.pools, root.pools),
        ("engine artifacts", contents.engine, root.engine),
    ):
        if group:
            cli_output.info(f"Deleting {len(group)} {kind} ({_size(group)}) in {folder}.")
    print("  → Add --force to really delete.")
    return 0


def _delete(entries: list[Entry]) -> None:
    """항목을 지우고 결과를 출력합니다. 지우지 못한 항목은 오류로 알리고 나머지를 계속 지웁니다."""
    deleted = []
    for entry in entries:
        try:
            shutil.rmtree(entry.path) if entry.path.is_dir() else entry.path.unlink()
            deleted.append(entry)
        except OSError as error:
            cli_output.error(f"Could not delete: {entry.path} ({error})")
    cli_output.done(f"Deleted {counted(len(deleted), 'entry')}, freed {_size(deleted)}")
