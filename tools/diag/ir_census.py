"""모델이 쓰는 문법을 셉니다.

모델 패키지를 import 하고 정의의 소스를 IR 로 바꿉니다(`uju.ir`). 정의를 계산하지는 않습니다. 네 가지를 출력합니다.

1. **파싱**: 정의 수, 이름 수, 걸린 시간
2. **거절**: 모델 문법에 없는 코드의 종류마다의 수. `--list` 를 주면 위치와 바르게 쓰는 법을 한 줄씩 적습니다.
3. **문법**: IR 노드의 종류, 모델 읽기의 시점 꼴, 부른 함수, 입력 메서드마다의 수. 한 번도 쓰지 않은 것은 문법에서 뺄
   후보입니다.
4. **타입**: 상품마다 타입을 정하지 못한 식과 지역 이름의 수. `--list` 를 주면 이름을 적습니다.

    uv run python tools/diag/ir_census.py -C <작업 폴더>
    uv run python tools/diag/ir_census.py --model <모델 폴더> --list

거절이 있으면 종료 코드는 1 입니다.
"""

from __future__ import annotations

import argparse
import collections
import time

from workfolder import add_model_arguments, open_model

from uju.console import configure_console
from uju.ir import nodes as ir
from uju.ir.infer import model_types
from uju.ir.model import ProductView, build_model_ir
from uju.ir.valuetypes import UNKNOWN
from uju.spec import model_spec

#: 타입이 없는 IR 노드입니다.
UNTYPED = (
    ir.Assign,
    ir.AugAssign,
    ir.If,
    ir.ForRange,
    ir.While,
    ir.Break,
    ir.Return,
    ir.Effect,
    ir.Try,
    ir.Fail,
    ir.Guarded,
    ir.Slice,
    ir.Whole,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="모델이 쓰는 문법과 거절한 코드, 타입을 정하지 못한 식을 셉니다.")
    add_model_arguments(parser)
    parser.add_argument("--list", action="store_true", help="거절과 타입 모름을 한 줄씩 적습니다.")
    parser.add_argument("--top", type=int, default=20, metavar="N", help="목록마다 적을 줄 수. 생략하면 20.")
    return parser.parse_args(argv)


def _show(title: str, counts: collections.Counter, top: int) -> None:
    print(f"{title} ({sum(counts.values())}개, {len(counts)}종)")
    for key, count in counts.most_common(top):
        print(f"  {count:8d}  {key}")


def _show_types(view: ProductView, listed: bool) -> None:
    """상품 하나에서 타입을 정하지 못한 식과 이름을 적습니다."""
    types = model_types(view)
    expressions = [
        found.type_of(node)
        for name, found in types.items()
        for node in ir.walk(view.definitions[name].body)
        if not isinstance(node, UNTYPED)
    ]
    local_count = sum(len(found.locals) for found in types.values())
    unknown_locals = [
        f"{name}.{local}" for name, found in types.items() for local, kind in found.locals.items() if kind == UNKNOWN
    ]
    unknown_returns = sorted(name for name, found in types.items() if found.returns == UNKNOWN)
    print(
        f"  상품 {view.product}: 정의 {len(types)}개, 식 {len(expressions)}개 중 모름 {expressions.count(UNKNOWN)}개, "
        f"지역 이름 {local_count}개 중 모름 {len(unknown_locals)}개, 반환 타입 모름 {len(unknown_returns)}개"
    )
    if listed:
        for name in unknown_locals:
            print(f"    지역 {name}")
        for name in unknown_returns:
            print(f"    반환 {name}")


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    configure_console()
    model_cls = open_model(args)

    started = time.perf_counter()
    model_ir = build_model_ir(model_cls)
    seconds = time.perf_counter() - started
    definitions = model_ir.definitions()
    print(f"파싱: 정의 {len(definitions)}개, 이름 {len(model_ir.groups)}개, {seconds:.1f}초")

    rejections = model_ir.rejections()
    _show("거절", collections.Counter(rejection.form for rejection in rejections), args.top)
    if args.list:
        for rejection in rejections:
            print(f"  {rejection.describe()}")

    kinds: collections.Counter = collections.Counter()
    calls: collections.Counter = collections.Counter()
    inputs: collections.Counter = collections.Counter()
    reads: collections.Counter = collections.Counter()
    for definition in definitions:
        for node in ir.walk(definition.body):
            kinds[type(node).__name__] += 1
            if isinstance(node, ir.Call):
                calls[node.function] += 1
            elif isinstance(node, ir.InputRead):
                inputs[node.method] += 1
            elif isinstance(node, ir.ModelRead):
                reads[node.form.value] += 1
    _show("IR 노드", kinds, args.top)
    _show("모델 읽기의 시점 꼴", reads, args.top)
    _show("함수 호출", calls, args.top)
    _show("입력 읽기", inputs, args.top)

    print("타입")
    for product in model_spec(model_cls).products or (None,):
        _show_types(model_ir.view(product), args.list)
    return 1 if rejections else 0


if __name__ == "__main__":
    raise SystemExit(main())
