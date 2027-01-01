"""`creds` 명령입니다. 노드에서 작업을 실행할 때 쓰는 자격 증명을 등록하고 지웁니다(HPC Pack 의 hpccred).

비밀번호는 명령행 인자로 받지 않습니다. 명령행은 프로세스 목록과 셸의 기록에 남습니다.
"""

from __future__ import annotations

import argparse
import getpass
import sys

from uju.cli import output
from uju.cli.args import add_json_argument
from uju.plural import counted

from ..client import Client
from ..errors import ClusterError
from .common import client_from, when

#: `creds show` 가 출력하는 복호화 기록의 수입니다.
SHOWN_DECRYPTS = 20


def register(sub: argparse._SubParsersAction) -> None:
    """`creds` 와 하위 동작의 서브파서를 만듭니다."""
    creds = sub.add_parser("creds", help="Register, delete and check credentials (hpccred in HPC Pack)")
    actions = creds.add_subparsers(dest="action", required=True, metavar="ACTION")
    set_parser = actions.add_parser(
        "set",
        help=(
            "Register the password of your domain account (nodes use it to log on when they run jobs as your account)."
            " It is stored encrypted per node with that node's key; the plain text is never stored"
        ),
    )
    set_parser.add_argument(
        "--password-stdin",
        action="store_true",
        help="Read the password from the first line of stdin. For scripts. Default: prompt on the terminal.",
    )
    delete = actions.add_parser("delete", help="Delete the stored credential")
    delete.add_argument("--owner", metavar="NAME", default="", help="Delete someone else's (admin). Default: your own.")
    show = actions.add_parser("show", help="Show the credential status and the decryption records")
    add_json_argument(show, "the credential status")


def run(args: argparse.Namespace) -> int:
    """`creds` 의 하위 동작을 실행합니다."""
    actions = {"set": _set, "delete": _delete, "show": _show}
    actions[args.action](args)
    return 0


def _set(args: argparse.Namespace) -> None:
    client = client_from(args)
    password = sys.stdin.readline().rstrip("\r\n") if args.password_stdin else _prompt_password(client)
    info = client.put("/api/credentials", {"password": password})
    output.done(f"Registered the credential of {info['owner']} on {counted(len(info['nodes']), 'node')}.")


def _prompt_password(client: Client) -> str:
    """터미널에서 비밀번호를 두 번 입력받습니다."""
    if not sys.stdin.isatty():
        # 터미널이 아니면 getpass 는 경고를 출력하고 EOFError 로 끝납니다.
        raise ClusterError(
            "stdin is not a terminal, so the password cannot be prompted for.\n"
            "  → In scripts, read it from the first line of stdin with `ujucluster creds set --password-stdin`."
        )
    # 새 비밀번호를 만드는 것으로 오해하지 않도록 누구의 어떤 비밀번호인지 먼저 알립니다.
    account = client.get("/api/me")["account"]
    output.narrate(
        f"Enter the Windows domain password of {account}. Nodes use it to log on when they run jobs as this account"
        " (it is not a new password)."
    )
    try:
        password = getpass.getpass(f"Domain password of {account}: ")
        again = getpass.getpass("Enter it again: ")
    except EOFError:
        raise ClusterError("Input closed before the password was fully entered.") from None
    if again != password:
        raise ClusterError("The two passwords differ.")
    return password


def _delete(args: argparse.Namespace) -> None:
    result = client_from(args).delete("/api/credentials", owner=args.owner)
    output.done(f"Deleted the credential of {result['deleted']}.")


def _show(args: argparse.Namespace) -> None:
    info = client_from(args).get("/api/credentials")
    if args.json:
        output.emit_json({"credential": info})
        return
    if not info["registered"]:
        output.skip(f"{info['owner']} has no credential. Register one with `ujucluster creds set`.")
        return
    print(f"{info['owner']}: {'valid' if info['valid'] else 'invalid: ' + info['reason']}")
    print(f"  registered {when(info['registered_at'])}, last used {when(info['last_used'])}")
    print(f"  nodes {', '.join(info['nodes']) or '-'}")
    if info["decrypts"]:
        print("  recent decryptions:")
    for event in info["decrypts"][:SHOWN_DECRYPTS]:
        mark = " (alert)" if event["alert"] else ""
        print(f"    {when(event['ts'])} {event['node']} job {event['job_id'] or '-'} {event['event']}{mark}")
