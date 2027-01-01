"""`uju config` 입니다. 설정 파일을 만들고, 새 구조로 고치고, 보여 주고, 확인합니다.

모델은 읽지 않습니다. 설정과 모델을 함께 확인하는 명령은 `uju check` 이고, 그 명령도 :func:`check` 를 먼저 부릅니다.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from uju import config, configfile
from uju.config import CONFIG_FILENAME, OPTIONS
from uju.configcheck import check_config_drift, escaped_path_problem
from uju.configmigrate import Migration, plan_migration
from uju.console import display_width

from . import args as cli_args
from . import output as cli_output

#: `uju init` 이 채우는 값입니다. 경로는 `\\` 를 그대로 적을 수 있게 작은따옴표로 씁니다.
DEFAULT_CONFIG_VALUES = {
    ("build", "dir"): "'build/default'",
    ("run", "table_dirs"): "[\n    'data/tables',\n    'data/scenarios',\n]",
    ("run", "policy_dir"): "'data/policies'",
    ("run", "out_dir"): "'out'",
}


def render_config() -> str:
    """`uju init` 이 만드는 설정 파일의 내용입니다."""
    return configfile.render(DEFAULT_CONFIG_VALUES, config.option_keys())


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "config",
        help=f"Create, migrate, show and check the config file ({CONFIG_FILENAME})",
        description=(
            f"Works with {CONFIG_FILENAME} in the work folder. With the default of the build and index positional "
            "argument (BUILD_DIR) set here ([build] dir), it can be omitted on the command line. "
            "Config precedence is CLI arguments > config file > code defaults."
        ),
    )
    actions = parser.add_subparsers(dest="action", required=True, metavar="ACTION")
    init = actions.add_parser(
        "init",
        help="Create a config file from the template (model code and folders are not touched)",
    )
    init.add_argument(
        "--force",
        action="store_true",
        help="Overwrite an existing file (the original is backed up). To keep the values, use `uju config migrate`",
    )
    backup_name = f"{Path(CONFIG_FILENAME).stem}-<time>{Path(CONFIG_FILENAME).suffix}"
    actions.add_parser(
        "migrate",
        help="Update an old config file to the current structure and keep its values",
        description=(
            f"Rewrites {CONFIG_FILENAME} in the work folder in the current structure and keeps its values. The "
            f"original file is moved to {backup_name} in the same folder as a backup. Entries that are not defined are "
            "not carried over and are reported as [warning]; those entries and comments outside the template stay only "
            "in the backup. Nothing is written if the file already has the current structure. If a defined value would "
            "be lost or changed in the rewritten text, nothing is written and the exit code is 1. If there is no "
            "config file, none is created and the exit code is 1 (create one with uju config init)."
        ),
    )
    show = actions.add_parser("show", help="Print the resolved effective config (with sources)")
    show.add_argument("--raw", action="store_true", help="Print the raw file text without resolving")
    cli_args.add_json_argument(
        show,
        "the value and source (file or default) of each config entry, or with --raw the raw file text under text,",
    )
    actions.add_parser(
        "check",
        help="Check that the config file matches the current definition (the model is not read)",
    )


def run(args: argparse.Namespace) -> int:
    match args.action:
        case "init":
            return create(force=args.force)
        case "migrate":
            return migrate()
        case "check":
            return check()
        case _:
            return show(raw=args.raw, as_json=args.json)


# =============================================================================
# init
# =============================================================================
def create(*, force: bool = False) -> int:
    """설정 파일을 템플릿으로 만듭니다. 이미 있으면 `--force` 일 때만 백업하고 새로 만듭니다."""
    path = config.config_path()
    backup: Path | None = None
    if path.is_file():
        if not force:
            cli_output.error(f"The config file already exists: {path}")
            print("  - Update to the current structure and keep the values: uv run uju config migrate", file=sys.stderr)
            print("  - Back up and create a new one from the template: uv run uju config init --force", file=sys.stderr)
            return 1
        backup = _back_up(path)
    configfile.write_atomic(path, render_config())
    config.reload()
    cli_output.done(f"Created the config file: {path}")
    print("  Only entries with a value are active lines; the rest are commented-out defaults.")
    if backup is not None:
        print(f"  The old values are only in the backup {backup.name}.")
        print(f"  To carry them over, restore {backup.name} as {CONFIG_FILENAME} and run `uju config migrate`.")
    return 0


def _back_up(path: Path) -> Path:
    backup = configfile.backup(path)
    print(f"  Backup: {path.name} -> {backup.name}")
    return backup


# =============================================================================
# check
# =============================================================================
def check() -> int:
    """설정 파일을 확인합니다. 정의에 없는 항목이나 틀린 값이 있으면 종료 코드가 1 입니다.

    주석이나 순서가 템플릿과 다른 것은 오류가 아닙니다. 필요한 항목만 적은 설정 파일도 맞는 설정입니다.
    """
    drift = check_config_drift()
    path = str(drift.path)
    if drift.missing:
        cli_output.error(f"Config file not found: {path}", path=path, kind="missing")
        print("  → uv run uju init", file=sys.stderr)
        return 1
    if drift.has_unknown:
        cli_output.error(
            f"The config file has entries that are not defined: {path}",
            path=path,
            kind="unknown",
            unknown=[f"{section}.{key}" for section, key in drift.unknown],
            unknown_blocks=list(drift.unknown_blocks),
            unknown_vars=list(drift.unknown_vars),
        )
        lines = drift.unknown_lines()
        if drift.dropped_by_migrate:
            lines.append(
                "  - Update to the current structure and keep the values (undefined entries stay only in the backup): "
                "uv run uju config migrate"
            )
            lines.append("  - Back up and create a new one from the template: uv run uju config init --force")
        if drift.renamed_blocks:
            lines.append(
                "  - Rewrite renamed blocks under their new names (entry contents unchanged): uv run uju config migrate"
            )
        print("\n".join(lines), file=sys.stderr)
        return 1
    if problem := config.settings_problem():
        cli_output.error(problem, path=path, kind="invalid_value")
        return 1
    if problem := escaped_path_problem():
        cli_output.error(problem, path=path, kind="escaped_path")
        return 1
    if drift.structure_changed:
        cli_output.info(
            f"The config file is formatted differently from the current template: {path}. `uju config migrate` "
            "rewrites it in the current structure with comments filled in (values are kept; comments outside the "
            "template stay only in the backup)",
            path=path,
            kind="structure_changed",
        )
        return 0
    cli_output.ok(f"The config file is up to date: {path}", path=path)
    return 0


# =============================================================================
# migrate
# =============================================================================
def migrate() -> int:
    """설정 파일을 지금의 구조로 다시 씁니다. 값이 없어지거나 달라지면 파일을 고치지 않고 종료 코드가 1 입니다."""
    path = config.config_path()
    if not path.is_file():
        cli_output.error(f"There is no config file, so there is nothing to migrate: {path}")
        print("  → uv run uju config init", file=sys.stderr)
        return 1
    plan = plan_migration(path)
    if not plan.needed:
        cli_output.skip(f"{path.name} matches the current structure; nothing to migrate")
        return 0
    if plan.changed:
        cli_output.error(
            f"Migrating would lose or change some values, so {path.name} was not changed: {path}",
            path=str(path),
            kind="would_change",
            changed=list(plan.changed),
        )
        for entry in plan.changed:
            print(f"  - {entry}", file=sys.stderr)
        print(
            "  → The file can be used as it is. To migrate, rewrite those entries in the template's form "
            "(`key = value` under `[run]`, `key = value` under a `[run.axes]` or `[[run.vars]]` header) and run again.",
            file=sys.stderr,
        )
        return 1
    backup = _back_up(path)
    configfile.write_atomic(path, plan.after)
    config.reload()
    _report_migration(plan, backup)
    cli_output.done(f"Updated and kept {plan.value_count} config values: {path}")
    return 0


def _report_migration(plan: Migration, backup: Path) -> None:
    """옮기지 않은 항목과 이름을 바꾼 블록, 백업에만 남은 주석을 알립니다."""
    dropped = [f"[{section}] {key}" for section, key in plan.dropped]
    dropped += [f"[[{section}]]" for section in plan.dropped_blocks]
    for name in dropped:
        cli_output.warn(f"{name} is not defined and was not carried over (it remains in the backup {backup.name})")
    for section in plan.renamed_blocks:
        cli_output.info(
            f"Rewrote [[{section}]] as [[{configfile.RENAMED_SECTIONS[section]}]] (entry contents unchanged)"
        )
    if lost := plan.lost_comments:
        cli_output.info(f"{lost} comment lines outside the template stay only in the backup: {backup.name}")


# =============================================================================
# show
# =============================================================================
def show(*, raw: bool = False, as_json: bool = False) -> int:
    """설정 값과 그 출처를 출력합니다. ``raw`` 면 파일의 원문을 출력합니다."""
    path = config.config_path()
    if as_json:
        document: dict[str, object] = {"path": str(path), "exists": path.is_file()}
        if raw:
            document["text"] = config.read_config_text(path) if path.is_file() else None
        else:
            document["settings"] = _settings_document()
        cli_output.emit_json(document)
    elif raw:
        _print_raw(path)
    else:
        _print_settings(path)
    return 0


def _settings_document() -> dict[str, dict[str, object]]:
    settings = config.get_settings()
    document = {}
    for name, option in OPTIONS.items():
        value = getattr(settings, option.attr)
        document[name] = {
            "value": list(value) if isinstance(value, tuple) else None if value == "" else value,
            "source": "file" if config.is_set_in_file(name) else "default",
        }
    return document


def _print_raw(path: Path) -> None:
    if not path.is_file():
        print(f"Config file not found: {path}")
        print("  Code defaults are used. Create one with `uv run uju init`.")
        return
    text = config.read_config_text(path)
    print(f"# {path}")
    print(text, end="" if text.endswith("\n") else "\n")


def _print_settings(path: Path) -> None:
    settings = config.get_settings()
    print(f"Config file: {path}{'' if path.is_file() else '  (none; all code defaults)'}")
    printed_section = ""
    for name, option in OPTIONS.items():
        section, key = config.split_key(name)
        if section != printed_section:
            printed_section = section
            print(f"\n[{section}]")
        value = getattr(settings, option.attr)
        if value is None or value in ("", ()):
            shown = option.unset
        else:
            shown = ", ".join(map(str, value)) if isinstance(value, tuple) else str(value)
        source = CONFIG_FILENAME if config.is_set_in_file(name) else "default"
        print(f"  {_padded(key, 18)}{_padded(shown, 30)}{source}")


def _padded(text: str, width: int) -> str:
    """화면의 폭으로 오른쪽을 채웁니다. 한글은 두 글자 폭입니다. 폭을 넘어도 공백 하나는 둡니다."""
    return text + " " * max(1, width - display_width(text))
