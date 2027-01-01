"""해석기의 값이 모델을 파이썬으로 실행한 값과 바이트까지 같은지 실제 계약에서 확인합니다.

계약과 시나리오를 골라, `--target` 정의가 의존하는 모든 정의를 해석기(`uju.ir.interpret.Evaluator`)와 파이썬으로 한 번씩
계산합니다. 타입, 자료형, 모양, 바이트가 모두 같아야 같은 값입니다. 두 쪽이 같은 종류의 예외를 내도 같은 것으로 봅니다.
다른 정의는 처음 달라진 시점의 순서로 적습니다. 다른 정의가 있으면 종료 코드는 1 입니다.

`--prepared` 를 주면 해석기가 준비 프로그램(`uju.compiler.prep`)의 값을 읽습니다. 준비 프로그램은 시나리오와 무관한
정의를 C 로 계산합니다.

    uv run python tools/diag/ir_values.py -C <작업 폴더> --target <이름>
    uv run python tools/diag/ir_values.py -C <작업 폴더> --target <이름> --policies 0,5310 --scenarios 0 --prepared
"""

from __future__ import annotations

import argparse
import contextlib
import sys
import threading
import time
from collections.abc import Callable
from typing import Any, NamedTuple

from workfolder import RunInputs, add_run_arguments, numbers, open_model

from uju.cacheroot import cache_root
from uju.compiler.plan import build_plan
from uju.compiler.prep.program import PrepProgram, prep_closure
from uju.compiler.prep.runner import PrepRunner
from uju.compiler.toolchain import build_library
from uju.console import configure_console
from uju.ir.graph import closure
from uju.ir.interpret import Evaluator, Schedule, identical
from uju.ir.model import ModelIR, build_model_ir
from uju.spec import model_spec


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="해석기의 값이 파이썬으로 실행한 값과 바이트까지 같은지 확인합니다.")
    add_run_arguments(parser)
    parser.add_argument("--target", required=True, metavar="NAME", help="이 정의가 의존하는 모든 정의를 비교합니다.")
    parser.add_argument(
        "--policies", type=numbers, metavar="N[,M]", help="계약의 전역 번호. 생략하면 상품마다 --per-product 건."
    )
    parser.add_argument("--per-product", type=int, default=2, metavar="N", help="상품마다 고를 계약 수. 생략하면 2.")
    parser.add_argument("--scenarios", type=numbers, default="0,1", metavar="A[,B]", help="시나리오. 생략하면 0,1.")
    parser.add_argument("--top", type=int, default=15, metavar="N", help="적을 다른 정의의 수. 생략하면 15.")
    parser.add_argument("--prepared", action="store_true", help="해석기가 준비 프로그램의 값을 읽습니다.")
    return parser.parse_args(argv)


#: 정의의 이름과 시점입니다. 프로퍼티의 시점은 `None` 입니다.
Key = tuple[str, int | None]


def evaluate(
    schedule: Schedule, read: Callable[[str], Any], read_at: Callable[[str, int], Any]
) -> tuple[dict[Key, Any], float]:
    """`schedule` 의 값을 순서대로 읽습니다. 예외가 난 값은 예외입니다. 걸린 시간을 함께 돌려줍니다."""
    found: dict[Key, Any] = {}
    started = time.perf_counter()
    for name in schedule.properties:
        try:
            found[name, None] = read(name)
        except Exception as error:
            found[name, None] = error
    for name, t in schedule.steps():
        try:
            found[name, t] = read_at(name, t)
        except Exception as error:
            found[name, t] = error
    return found, time.perf_counter() - started


def same(a: Any, b: Any) -> bool:
    if isinstance(a, Exception) or isinstance(b, Exception):
        return type(a) is type(b)
    return identical(a, b)


class Comparison(NamedTuple):
    """계약 하나, 시나리오 하나를 비교한 결과입니다."""

    count: int
    #: 값이 다른 정의마다, 처음 달라진 시점과 해석기의 값, 파이썬의 값입니다.
    different: dict[str, tuple[int | None, Any, Any]]
    interpreted_seconds: float
    python_seconds: float


def compare(model_ir: ModelIR, model: Any, target: str, prep: PrepRunner | None) -> Comparison:
    """해석기와 파이썬이 한 인스턴스를 함께 씁니다.

    해석기는 인스턴스에서 입력만 읽고 정의의 값은 따로 저장하므로 서로 영향을 주지 않습니다. 격자 참조(`grid_ref`)는
    인스턴스의 표 배치를 가리키는 값이라 인스턴스가 다르면 값도 다릅니다. 표를 처음 읽는 시간은 먼저 계산하는 해석기에
    들어갑니다.
    """
    evaluator = Evaluator(model_ir, model)
    with contextlib.nullcontext() if prep is None else prep.policy(evaluator):
        if prep is not None:
            prep.set_end(evaluator.loop_stop())
        schedule = evaluator.schedule([target])
        interpreted, interpreted_seconds = evaluate(schedule, evaluator.read, evaluator.read_at)
    python, python_seconds = evaluate(
        schedule, lambda name: getattr(model, name), lambda name, t: getattr(model, name)(t)
    )
    different: dict[str, tuple[int | None, Any, Any]] = {}
    for name, t in sorted(interpreted, key=lambda key: (-1 if key[1] is None else key[1], key[0])):
        a, b = interpreted[name, t], python[name, t]
        if name not in different and not same(a, b):
            different[name] = (t, a, b)
    return Comparison(len(interpreted), different, interpreted_seconds, python_seconds)


def build_prep(model_cls: type, model_ir: ModelIR, product: Any, target: str) -> PrepRunner:
    """`target` 이 의존하는 정의 가운데 시나리오와 무관한 것을 모두 담은 준비 프로그램입니다."""
    started = time.perf_counter()
    plan = build_plan(model_ir.view(product), model_spec(model_cls), [], full_arrays=True)
    program = PrepProgram(plan, prep_closure(plan, closure(plan.graph, [target])), {"": 0})
    library = build_library(program.source(), cache_root().engine, name="prep")
    layout = program.layout
    print(
        f"  준비 프로그램(상품 {product}): C 로 계산하는 정의 {len(layout.entries)}개, "
        f"해석기가 계산하는 정의 {len(layout.interpreted)}개, {time.perf_counter() - started:.1f}초"
    )
    return PrepRunner(library, layout, plan.view)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    configure_console()
    model_cls = open_model(args)
    inputs = RunInputs(args, model_cls)
    started = time.perf_counter()
    model_ir = build_model_ir(model_cls)
    print(
        f"  정의 {len(model_ir.definitions())}개, 문법에 없는 코드 {len(model_ir.rejections())}개, "
        f"{time.perf_counter() - started:.1f}초"
    )
    if args.target not in model_ir.groups:
        raise SystemExit(f"모델에 {args.target} 정의가 없습니다.")

    policies = [inputs.policy(number) for number in args.policies] if args.policies else inputs.sample(args.per_product)
    runners: dict[Any, PrepRunner] = {}
    failed = 0
    for policy in policies:
        if args.prepared and policy.product not in runners:
            runners[policy.product] = build_prep(model_cls, model_ir, policy.product, args.target)
        for scenario in args.scenarios:
            found = compare(model_ir, inputs.instance(policy, scenario), args.target, runners.get(policy.product))
            result = f"다른 정의 {len(found.different)}개" if found.different else "모두 같음"
            print(
                f"{policy}, 시나리오 {scenario}: 값 {found.count}개, {result} "
                f"(해석기 {found.interpreted_seconds:.1f}초, 파이썬 {found.python_seconds:.1f}초)"
            )
            for name, (t, interpreted, python) in list(found.different.items())[: args.top]:
                where = name if t is None else f"{name}({t})"
                print(f"    {where:40} 해석기 {interpreted!r:.60}  파이썬 {python!r:.60}")
            failed += bool(found.different)
    if failed:
        print(
            f"[실패] 값이 다른 계약과 시나리오가 {failed}개입니다. 가장 이른 시점의 정의부터 보세요.", file=sys.stderr
        )
        return 1
    print(f"[완료] {args.target} 이 의존하는 모든 정의의 값이 바이트까지 같습니다.")
    return 0


def _run_with_deep_stack() -> int:
    """`main` 을 스택이 큰 스레드에서 실행합니다. 파이썬으로 실행하면 시점을 거슬러 읽는 재귀가 기본 스택을 넘습니다."""
    sys.setrecursionlimit(100_000)
    threading.stack_size(1 << 26)
    outcome: list[int | BaseException] = []

    def run() -> None:
        try:
            outcome.append(main())
        except BaseException as error:  # 스레드 안의 SystemExit 는 밖으로 나오지 않습니다.
            outcome.append(error)

    thread = threading.Thread(target=run)
    thread.start()
    thread.join()
    if isinstance(outcome[0], BaseException):
        raise outcome[0]
    return outcome[0]


if __name__ == "__main__":
    raise SystemExit(_run_with_deep_stack())
