"""`config` 명령입니다. 설정 파일을 만들고, 출력하고, 검사합니다."""

from __future__ import annotations

import argparse
import dataclasses
from pathlib import Path

from uju.cli import output
from uju.cli.args import add_json_argument

from .. import settings
from ..settings import CONFIG_NAME, FORMAT_VERSION


def register(sub: argparse._SubParsersAction) -> None:
    """`config` 와 하위 동작의 서브파서를 만듭니다."""
    config = sub.add_parser("config", help=f"Work with {CONFIG_NAME}")
    actions = config.add_subparsers(dest="action", required=True, metavar="ACTION")
    init = actions.add_parser(
        "init",
        help=(
            "Write a sample config. Location: the -C folder; default: the user config folder (%%APPDATA%%\\ujucluster)"
        ),
    )
    init.add_argument("--force", action="store_true", help="Overwrite it if it exists.")
    actions.add_parser("migrate", help="Convert a config of an old layout to the current layout")
    show = actions.add_parser("show", help="Print the resolved settings")
    show.add_argument("--raw", action="store_true", help="Print the raw file text without resolving it.")
    add_json_argument(show, "the resolved settings")
    actions.add_parser("check", help="Check that the config file reads and its values are valid")


def run(args: argparse.Namespace) -> int:
    """`config` 의 하위 동작을 실행합니다."""
    actions = {"init": _init, "migrate": _migrate, "show": _show, "check": _check}
    actions[args.action](args)
    return 0


def _init(args: argparse.Namespace) -> None:
    """설정 견본을 씁니다.

    `-C` 가 없으면 현재 폴더가 아니라 사용자 설정 폴더에 씁니다. 그 폴더의 파일은 어느 폴더에서 명령을 실행해도
    찾습니다.
    """
    path = settings.write_template(args.app_dir or settings.user_config_dir(), force=args.force)
    if args.app_dir is None:
        found = settings.find_config()
        if found is not None and found.resolve() != path.resolve():
            output.warn(f"In this folder {found} is read first.\n  → To write a new sample, delete or move that file.")
    output.done(f"Wrote the sample config: {path}")


def _migrate(args: argparse.Namespace) -> None:
    path = settings.load(args.app_dir).path
    output.skip(f"Nothing to migrate. {path} is already format {FORMAT_VERSION}.")


def _show(args: argparse.Namespace) -> None:
    loaded = settings.load(args.app_dir)
    if args.raw:
        text = loaded.path.read_text(encoding="utf-8")
        if args.json:
            output.emit_json({"path": loaded.path, "text": text})
        else:
            print(text, end="")
        return
    document = dataclasses.asdict(loaded)
    if args.json:
        output.emit_json(document)
        return
    print(f"# {loaded.path}")
    for section in settings.SECTIONS:
        print(f"[{section}]")
        for name, value in document[section].items():
            print(f"{name} = {value!r}")


# =============================================================================
# config check
# =============================================================================


def _check(args: argparse.Namespace) -> None:
    """설정을 읽고, 틀리지는 않았지만 운영에서 문제가 될 값을 알립니다."""
    loaded = settings.load(args.app_dir)
    output.ok(f"Read {loaded.path} (format {FORMAT_VERSION}).")
    _check_agent(loaded.agent)
    _check_coordinator(loaded.coordinator)
    for section in ("client", "agent"):
        if getattr(loaded, section).auth == "header":
            output.warn(
                f'[{section}] auth = "header" is for development, connecting directly to the coordinator without nginx.'
            )
    if loaded.hpcpack.enabled:
        _check_hpcpack(loaded.hpcpack)
    output.done("The config has no problems.")


def _check_agent(agent: settings.AgentSettings) -> None:
    if agent.key_provider == "file":
        output.warn('[agent] key_provider = "file" is for development. Production nodes use tpm or cng.')
    if agent.logon_type == "none":
        output.warn('[agent] logon_type = "none" runs without switching users. Do not use it on production nodes.')


def _check_coordinator(coordinator: settings.CoordinatorSettings) -> None:
    """nginx 와 나누는 비밀값을 확인합니다. `serve` 가 거절할 값을 서비스를 시작하기 전에 알 수 있습니다.

    `proxy_key_file` 이 비어 있으면 조정자가 아닌 컴퓨터의 설정이므로 확인하지 않습니다.
    """
    if coordinator.dev:
        output.warn(
            "[coordinator] dev = true is for development, connecting directly without nginx. It trusts the account "
            "header as is."
        )
        return
    path = coordinator.proxy_key_file
    if not path:
        return
    if not Path(path).is_file():
        # 비밀값을 만들기 전에 검사했을 수 있으므로 실패로 끝내지 않습니다.
        output.warn(
            f"[coordinator] proxy_key_file does not exist: {path}. serve does not start without it.\n"
            "  → Create the file with a secret of 16 or more characters and make nginx send the same value in the "
            f"{coordinator.proxy_key_header} header."
        )
        return
    from ..server.auth import read_proxy_key

    read_proxy_key(path)
    output.ok(f"Read the secret shared with nginx: {path}")


def _check_hpcpack(hpcpack: settings.HpcPackSettings) -> None:
    """HPC Pack 에서 노드의 상태를 한 번 조회합니다. 실패해도 설정의 오류는 아니므로 알리기만 합니다.

    조회는 이 명령을 실행한 계정으로 합니다. 조정자는 다른 계정으로 실행하므로, 여기서 성공해도 조정자의 로그를 확인해야
    합니다.
    """
    from ..coordinator.hpcpack import HpcPackError, PowerShellHpcPack

    nodes = [name.upper() for name in hpcpack.nodes]
    try:
        snapshot = PowerShellHpcPack(hpcpack.scheduler).snapshot(nodes)
    except HpcPackError as error:
        output.warn(f"[hpcpack] {error}")
        return
    states = ", ".join(f"{name} {snapshot.states.get(name, 'missing')}" for name in nodes)
    output.ok(f"Read node states from HPC Pack ({hpcpack.scheduler}): {states}; {snapshot.queued} queued jobs")
    if missing := [name for name in nodes if name not in snapshot.states]:
        output.warn(f"These [hpcpack] nodes are not in HPC Pack. Nothing is assigned to them: {', '.join(missing)}")
