"""계약 하나를 커널로 계산하는 시간을 정의마다 잽니다.

커널을 레인 폭마다 두 벌 빌드합니다. 하나는 `uju run` 이 쓰는 커널이고, 다른 하나는 정의를 부를 때마다 CPU 의 주기를
세는 커널입니다(`uju.compiler.kernel.program.Program(profile=True)`). 정의마다의 시간은 둘째 커널로 잽니다. 주기를 세는
시간이 더해지므로, 아주 작은 정의는 실제보다 오래 걸린 것으로 나옵니다. 시간은 모두 시나리오 하나를 계산하는 데 걸린
밀리초이고, 첫 계산은 버리고 나머지의 중앙값을 씁니다.

    uv run python tools/diag/compiler_profile.py -C <작업 폴더> --product <상품> --scenarios 100 --lanes 1,4,8
    uv run python tools/diag/compiler_profile.py -C <작업 폴더> --lines <정의>,<정의>
    uv run python tools/diag/compiler_profile.py -C <작업 폴더> --host

`--lines` 는 고른 정의의 맨 바깥 문장과 루프마다의 시간도 적습니다. `--host` 는 커널 대신, 커널이 읽을 값을 호스트가
계산하는 시간을 잽니다. `uju run` 처럼 준비 프로그램을 쓰고, 해석기만으로 계산한 시간과 값마다의 시간, 파이썬 함수마다의
시간을 함께 적습니다.

다른 프로세스가 CPU 를 쓰면 시간이 흔들립니다. 코어 하나에 고정하면 덜 흔들립니다(Linux `taskset -c 0`, Windows
`start /affinity 1`). 빌드한 커널은 캐시 폴더에 두며 `uju cache clean` 이 지웁니다.
"""

from __future__ import annotations

import argparse
import collections
import cProfile
import pstats
import statistics
import sys
import time
from collections.abc import Callable, Sequence
from typing import Any, NamedTuple

from workfolder import RunInputs, add_run_arguments, names, numbers, open_model

from uju import config
from uju.build.engine import prep_program
from uju.cacheroot import cache_root
from uju.compiler.kernel.artifact import Artifact
from uju.compiler.kernel.host import Frame, Host
from uju.compiler.kernel.program import Program
from uju.compiler.plan import Plan, build_plan
from uju.compiler.prep.runner import PrepRunner
from uju.compiler.toolchain import build_library
from uju.console import configure_console
from uju.ir.interpret import Evaluator
from uju.ir.model import ModelIR, build_model_ir
from uju.lanes import set_lane_axis
from uju.spec import model_spec


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="계약 하나를 커널로 계산하는 시간을 정의마다 잽니다.")
    add_run_arguments(parser)
    parser.add_argument("--policy", type=int, default=0, metavar="N", help="계약의 전역 번호. 생략하면 0.")
    parser.add_argument("--vars", type=names, metavar="A[,B]", help="출력. 생략하면 [[run.vars]] 의 이름들.")
    parser.add_argument("--scenarios", type=int, default=100, metavar="N", help="시나리오 수. 생략하면 100.")
    parser.add_argument("--lanes", type=numbers, default="1,8", metavar="A[,B]", help="레인 폭. 생략하면 1,8.")
    parser.add_argument("--repeat", type=int, default=3, metavar="N", help="잴 횟수. 생략하면 3.")
    parser.add_argument("--defs", type=names, metavar="A[,B]", help="시간을 적을 정의. 생략하면 오래 걸린 것부터.")
    parser.add_argument("--lines", type=names, default=[], metavar="A[,B]", help="문장마다 잴 정의.")
    parser.add_argument("--top", type=int, default=15, metavar="N", help="적을 정의의 수. 생략하면 15.")
    parser.add_argument("--host", action="store_true", help="커널 대신 호스트가 값을 계산하는 시간을 잽니다.")
    return parser.parse_args(argv)


def elapsed(run: Callable[[], object]) -> float:
    started = time.perf_counter()
    run()
    return time.perf_counter() - started


# =============================================================================
# 커널
# =============================================================================


class Measured(NamedTuple):
    """레인 폭 하나로 잰 시간입니다."""

    #: `uju run` 이 쓰는 커널의 시간과, 주기를 세는 커널의 시간입니다.
    kernel: float
    profiled: float
    #: 정의마다의 시간입니다. 이름이 `정의:줄 문장` 이면 문장의 시간입니다.
    parts: dict[str, float]


def seconds_per_cycle(artifact: Artifact) -> float:
    """주기 하나가 몇 초인지 0.25초 동안 잽니다."""
    cycles, started = artifact.cycles(), time.perf_counter()
    while (seconds := time.perf_counter() - started) < 0.25:
        pass
    return seconds / (artifact.cycles() - cycles)


def compute(artifact: Artifact, frame: Frame, scenarios: Sequence[int]) -> None:
    """모든 시나리오를 계산하고 값은 버립니다."""
    for _batch in artifact.run(frame, scenarios):
        pass


def measure(model_ir: ModelIR, plan: Plan, instance: Any, width: int, args: argparse.Namespace) -> Measured:
    scenarios = range(args.scenarios)

    def build(kind: str, program: Program) -> tuple[Artifact, Frame]:
        library = build_library(program.source(), cache_root().engine, name=f"{kind}-w{width}")
        artifact, frame = Artifact(library, program.layout), Host(model_ir, program.layout).frame(instance)
        compute(artifact, frame, scenarios)
        return artifact, frame

    plain, frame = build("plain", Program(plan, lanes=width))
    kernel = statistics.median(elapsed(lambda: compute(plain, frame, scenarios)) for _ in range(args.repeat))

    counting, counted_frame = build("profile", Program(plan, lanes=width, profile=True, profile_lines=args.lines))
    scale = seconds_per_cycle(counting)
    seconds: list[float] = []
    cycles: collections.defaultdict[str, list[int]] = collections.defaultdict(list)
    counting.profile()
    for _ in range(args.repeat):
        seconds.append(elapsed(lambda: compute(counting, counted_frame, scenarios)))
        for name, (spent, _calls) in counting.profile().items():
            cycles[name].append(spent)
    per_scenario = 1e3 / args.scenarios
    return Measured(
        kernel * per_scenario,
        statistics.median(seconds) * per_scenario,
        {name: statistics.median(found) * scale * per_scenario for name, found in cycles.items()},
    )


def report_kernel(measured: dict[int, Measured], args: argparse.Namespace) -> None:
    """레인 폭마다의 시간과, 첫 폭에 대한 마지막 폭의 비입니다."""
    first, last = next(iter(measured.values())), list(measured.values())[-1]

    def row(label: str, read: Callable[[Measured], float]) -> None:
        times = "".join(f"{read(one):11.4f}" for one in measured.values())
        ratio = f"{read(last) / read(first):8.2f}" if read(first) else f"{'-':>8}"
        print(f"  {label:42}{times}{ratio}")

    def parts(labels: Sequence[str]) -> None:
        for label in labels:
            row(label, lambda one, label=label: one.parts[label])

    print("시간 (ms/시나리오)")
    print(f"  {'':42}{''.join(f'{f"W={width}":>11}' for width in measured)}{'비':>7}")
    row("kernel", lambda one: one.kernel)
    row("kernel (counting cycles)", lambda one: one.profiled)
    definitions = [name for name in last.parts if ":" not in name]
    print("정의마다")
    parts(args.defs or sorted(definitions, key=last.parts.__getitem__, reverse=True)[: args.top])
    if args.lines:
        print("문장마다. 바깥 문장의 시간에는 안쪽 루프의 시간이 들어 있습니다.")
        parts([name for name in last.parts if ":" in name])


# =============================================================================
# 호스트
# =============================================================================


def report_host(host: Host, prep: PrepRunner, instance: Any, args: argparse.Namespace) -> None:
    interpreted = elapsed(lambda: host.frame(instance))
    first = elapsed(lambda: host.frame(instance, prep))
    again = statistics.median(elapsed(lambda: host.frame(instance, prep)) for _ in range(args.repeat))
    print(f"호스트의 시간: 첫 계산 {first:.3f}초, 그 뒤 {again:.3f}초, 해석기만으로 {interpreted:.3f}초")
    layout = prep.layout
    print(f"준비 프로그램이 계산하는 정의 {len(layout.entries)}개, 해석기가 계산하는 정의 {len(layout.interpreted)}개")
    for name, reason in list(layout.interpreted.items())[: args.top]:
        print(f"  {name:42}  {reason:.76}")
    if fallbacks := collections.Counter(prep.fallbacks()).most_common(args.top):
        print("준비 프로그램이 해석기에 넘긴 횟수")
        for name, count in fallbacks:
            print(f"  {name:42}{count:11}")

    print("값마다 (초). 먼저 계산한 값이 읽는 정의의 시간은 그 값에 들어갑니다.")
    spent = host_value_times(host, prep, instance)
    for name, seconds in spent.most_common(args.top):
        print(f"  {name:42}{seconds:11.4f}")

    print("파이썬 함수마다")
    with cProfile.Profile() as profiler:
        host.frame(instance, prep)
    pstats.Stats(profiler, stream=sys.stdout).sort_stats("tottime").print_stats(args.top)


def host_value_times(host: Host, prep: PrepRunner, instance: Any) -> collections.Counter[str]:
    """`Host.frame` 과 같은 순서로 값을 하나씩 계산하며 잽니다. 실패한 값은 실패할 때까지의 시간입니다."""
    full_end = host.frame(instance, prep).span.full_end
    evaluator = Evaluator(host.model_ir, instance)
    spent: collections.Counter[str] = collections.Counter()

    def take(name: str, read: Callable[[], object]) -> None:
        started = time.perf_counter()
        try:
            read()
        except Exception:
            pass
        spent[name] += time.perf_counter() - started

    with prep.policy(evaluator):
        prep.set_end(full_end)
        for value in host.layout.host:
            label = value.name if value.read is None else f"{value.name} (input {value.read})"
            take(label, lambda value=value: host.read(value, evaluator))
        for series in host.layout.series:
            for t in range(full_end):
                take(series.name, lambda name=series.name, t=t: evaluator.read_at(name, t))
    return spent


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    configure_console()
    # 레인의 수는 모델을 불러오기 전에 정해야 합니다.
    set_lane_axis(args.scenarios)
    model_cls = open_model(args)
    inputs = RunInputs(args, model_cls)
    outputs = args.vars or [str(entry["name"]) for entry in config.run_vars()]
    if not outputs:
        raise SystemExit("출력이 없습니다. uju.toml 의 [[run.vars]] 에 적거나 --vars 로 주세요.")
    policy, spec = inputs.policy(args.policy), model_spec(model_cls)
    instance = inputs.instance(policy)

    model_ir = build_model_ir(model_cls)
    plan = build_plan(model_ir.view(policy.product), spec, outputs)
    print(f"{policy}, 시나리오 {args.scenarios}개")
    print(f"커널 정의 {len(plan.kernel)}개, 그 가운데 시나리오마다 계산하는 정의 {len(plan.lane)}개")
    if unknown := sorted({*(args.defs or ()), *args.lines} - set(plan.kernel)):
        raise SystemExit(f"커널이 계산하는 정의가 아닙니다: {', '.join(unknown)}")
    if args.host:
        layout = Program(plan, lanes=args.lanes[-1]).layout
        program = prep_program(plan, layout, spec)
        library = build_library(program.source(), cache_root().engine, name="prep")
        report_host(Host(model_ir, layout), PrepRunner(library, program.layout, plan.view), instance, args)
    else:
        report_kernel({width: measure(model_ir, plan, instance, width, args) for width in args.lanes}, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
