"""`uju inspect` 입니다. 빌드하지 않고 모델을 조회합니다.

대상 `var` 는 변수 하나의 정의와 의존을 보여 주고(:mod:`uju.cli.inspectvar`), `policy` 는 계약을 파이썬으로 계산해
엔진이 멈춘 원인을 보여 줍니다(:mod:`uju.cli.inspectpolicy`).
"""

from __future__ import annotations

import argparse

from . import args as cli_args

TARGETS = ("var", "policy")


def register(commands: argparse._SubParsersAction) -> None:
    parser = commands.add_parser(
        "inspect",
        help="Query the model: one variable (var) and tracing policies (policy)",
        description=(
            "var answers the definition, dependencies, dependents and compute status of one variable (nothing is run, "
            "exit code 0). policy computes policies on the Python path and traces the tables asked for, "
            "exceptions, and exceptions of properties only the engine computes (exit code 1 on a divergence). "
            "Both work without a build."
        ),
    )
    parser.add_argument(
        "target",
        choices=TARGETS,
        metavar="TARGET",
        help=(
            "What to inspect. var = the definition, dependencies, dependents and compute status of one variable (needs "
            "NAME); policy = trace policies on the Python path (needs POLICY)"
        ),
    )
    parser.add_argument(
        "subject",
        nargs="?",
        default=None,
        metavar="NAME|POLICY[,POLICY]",
        help=(
            "What the target looks at. For var, one variable name (NAME). For policy, the policies to trace: a "
            "comma-separated list of global policy numbers (POLICY[,POLICY], for example 12,345), the same "
            "numbers as uju run --policies (0-based over the parquet files of policy_dir joined in file name "
            "order); ranges are not accepted."
        ),
    )
    parser.add_argument(
        "--product",
        default=None,
        metavar="NAME",
        help=(
            "For a model whose definitions differ per product, which product to inspect. Default: the first entry of "
            "[build] products in uju.toml"
        ),
    )
    parser.add_argument(
        "--vars",
        default=None,
        metavar="NAME[,NAME]",
        help=(
            "Output variables to trace back from (NAME or NAME(N), comma-separated). "
            "Default: [[run.vars]] in uju.toml. policy uses only the names, not the times: it computes once at "
            "the save time (time = 0, the valuation date), and --times shows monthly values"
        ),
    )
    parser.add_argument(
        "--scenario",
        type=int,
        default=None,
        metavar="N",
        help="Scenario number (0-based) the policy target computes. Default: 0. Not accepted by other targets",
    )
    parser.add_argument(
        "--run-id",
        type=int,
        default=None,
        metavar="N",
        help=(
            "run_id the policy target traces, one of [run] run_ids. Default: the first value of [run] run_ids, "
            "or 1 when there are no run_ids. Not accepted by other targets"
        ),
    )
    parser.add_argument(
        "--times",
        default=None,
        metavar="START:STOP[:STEP]",
        help=(
            "Time range the policy target shows as a table: 0-based and half-open (the syntax of --policies), where "
            "time = 0 is the valuation date (for example 0:12, :12, 0:120:12). A table with times as rows and "
            "variables as columns is printed next to the values at the save time (rows in --json). An empty "
            "side is an open end, and the end is cut at [run] projection_months. Default: only the values at the "
            "save time. Not accepted by other targets"
        ),
    )
    cli_args.add_json_argument(parser, "a result keyed by the values the human-readable output of each target holds,")
    parser.set_defaults(usage_error=parser.error)


def run(args: argparse.Namespace) -> int:
    if problem := _usage_problem(args):
        args.usage_error(problem)
    if args.target == "var":
        from .inspectvar import inspect_var

        return inspect_var(args)
    from .inspectpolicy import inspect_policies

    return inspect_policies(args)


def _usage_problem(args: argparse.Namespace) -> str | None:
    """대상과 인자가 맞지 않으면 그 문구를 반환합니다.

    두 대상이 파서 하나를 함께 씁니다. 대상마다 서브커맨드로 나누면 `uju inspect --help` 한 번으로 모든 옵션을 볼 수
    없습니다.
    """
    if args.target == "policy":
        return None if args.subject else "the policy target needs the policy numbers to trace (POLICY[,POLICY])"
    policy_options = {"--scenario": args.scenario, "--run-id": args.run_id, "--times": args.times}
    if given := [option for option, value in policy_options.items() if value is not None]:
        return f"{', '.join(given)} is accepted only by the policy target (current target: var)"
    if not args.subject:
        return "the var target needs the variable name to inspect (NAME)"
    if "," in args.subject:
        return "the var target takes one variable name; comma-separated lists belong to the policy target"
    return None
