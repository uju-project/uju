"""커널이 배열을 0 으로 채우는 곳을 셉니다.

`np.zeros(...)` 로 만든 지역 배열과 반환하는 배열, Record 는 0 에서 시작합니다. 컴파일러는 읽기 전에 덮어쓰는 부분을
채우지 않습니다(`uju.compiler.emit.fills`). 이 도구는 채움을 어떻게 처리했는지로 배열을 나눠 셉니다.

| 결과 | 뜻 |
| :--- | :--- |
| `proven` | 읽기 전에 모두 덮어쓰므로 채우지 않습니다 |
| `first` | 읽는 원소를 모두 먼저 쓰므로 채우지 않습니다 |
| `unread` | 읽는 곳이 없어 채우지 않습니다 |
| `partial` | 일부만 채우거나 일부 갈래에서만 채웁니다 |
| `filled` | 전체를 채웁니다 |

이어서 정의를 부를 때마다 채우는 워드 수가 많은 시간 메서드를 적습니다. 갈래 안의 채움은 세지 않습니다.

    uv run python tools/diag/compiler_fills.py -C <작업 폴더> --target <이름> --product <상품> [--list]
"""

from __future__ import annotations

import argparse
import collections

from workfolder import add_model_arguments, open_model

from uju.compiler.kernel.program import Program
from uju.compiler.plan import build_plan
from uju.console import configure_console
from uju.ir.model import build_model_ir
from uju.spec import model_spec, resolve_product


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="커널이 배열을 0 으로 채우는 곳을 셉니다.")
    add_model_arguments(parser)
    parser.add_argument("--product", metavar="NAME", help="상품. 생략하면 모델의 첫 상품.")
    parser.add_argument("--target", required=True, metavar="NAME", help="출력으로 삼을 정의의 이름.")
    parser.add_argument("--lanes", type=int, default=8, metavar="W", help="레인 폭. 생략하면 8.")
    parser.add_argument("--list", action="store_true", help="채우는 배열을 한 줄씩 적습니다.")
    parser.add_argument("--top", type=int, default=20, metavar="N", help="적을 시간 메서드의 수. 생략하면 20.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    configure_console()
    model_cls = open_model(args)
    spec = model_spec(model_cls)
    product = resolve_product(model_cls, args.product) if args.product else next(iter(spec.products or ()), None)
    view = build_model_ir(model_cls).view(product)
    plan = build_plan(view, spec, [args.target])
    fills = Program(plan, lanes=args.lanes).fills

    counts: collections.Counter[str] = collections.Counter()
    words: collections.Counter[str] = collections.Counter()
    always: collections.Counter[str] = collections.Counter()
    for name, records in fills.items():
        for record in records:
            counts[record.verdict] += 1
            words[record.verdict] += record.words
            if view.definitions[name].is_time_method:
                always[name] += record.always
    print(f"상품 {product}, 출력 {args.target}, 레인 폭 {args.lanes}, 커널 정의 {len(plan.kernel)}개")
    print("결과          배열       워드")
    for verdict in ("proven", "first", "unread", "partial", "filled"):
        print(f"  {verdict:8s} {counts[verdict]:7d} {words[verdict]:10d}")
    print(f"시간 메서드가 부를 때마다 채우는 워드: {sum(always.values())}")
    for name, count in always.most_common(args.top):
        if count:
            print(f"  {count:8d}  {name}")
    if args.list:
        print("채우는 배열 (정의, 배열, 워드, 채우는 워드, 결과)")
        for name, records in fills.items():
            for record in records:
                if record.filled:
                    print(f"  {name}  {record.label}  {record.words}  {record.filled}  {record.verdict}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
