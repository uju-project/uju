"""해석기(`uju.ir.interpret.Evaluator`)의 값이 모델을 파이썬으로 실행한 값과 바이트까지 같은지 확인합니다.

정의마다, 시점마다 비교합니다. 두 쪽이 같은 종류의 예외를 내면 같은 것으로 봅니다. 모델 문법에 없는 코드라 해석기가
계산하지 않는 정의와, 그것을 읽는 정의는 비교하지 않습니다. 비교하는 모델은 네 가지입니다.

- 문법의 모든 코드를 쓰는 :class:`EveryForm`
- 이 폴더의 테스트에 있는 모델
- 정기보험 모델과, 그 모델에 정의를 더한 모델(`termmodel.py`)
- 정기보험 모델에 정의를 무작위로 더한 모델.
"""

from __future__ import annotations

import inspect
import traceback
from collections.abc import Callable
from pathlib import Path
from typing import Any

import irmodels
import numpy as np
import pytest
import termmodel
from irmodels import EveryForm, RandomModel, model_files, models_in, source_kept, term_contracts

from uju import Uju, text_array
from uju.ir.interpret import Evaluator, identical
from uju.ir.model import ModelIR, build_model_ir
from uju.spec import model_spec

#: 모델 문법에 없는 코드라 해석기가 계산하지 않을 때 메시지의 첫 부분입니다(`uju.ir.pyfunction.body_function`).
_REFUSED = "Cannot interpret because of a form outside the spec"


def _take(thunk: Callable[[], Any]) -> tuple[str, Any]:
    try:
        return "value", thunk()
    except Exception as error:  # 예외도 비교합니다.
        return type(error).__name__, str(error)


def every_time(make: Callable[[], Uju]) -> range:
    """비교할 시점입니다. 배열의 끝을 지난 시점 하나를 함께 봅니다."""
    return range(make().projection_months + 2)


def value_differences(model_ir: ModelIR, make: Callable[[], Any], times: range) -> tuple[list[str], int]:
    """정의마다, 시점마다 해석기의 값을 파이썬의 값과 비교해, 다른 값의 설명과 비교한 값의 수를 반환합니다.

    해석기는 계산한 값을 따로 저장하므로 두 쪽이 한 인스턴스를 써도 서로의 값에 영향을 주지 않습니다.
    """
    python = make()
    evaluator = Evaluator(model_ir, python)
    lines: list[str] = []
    compared = 0
    for name, definition in evaluator.view.definitions.items():
        for t in times if definition.is_time_method else (None,):
            interpreted = _take(
                lambda name=name, t=t: evaluator.read(name) if t is None else evaluator.read_at(name, t)
            )
            if interpreted[0] == "ValueError" and interpreted[1].startswith(_REFUSED):
                break
            expected = _take(lambda name=name, t=t: getattr(python, name) if t is None else getattr(python, name)(t))
            compared += 1
            if interpreted[0] != expected[0]:
                lines.append(f"{name}({t}): 해석기 {interpreted[0]} ≠ 파이썬 {expected[0]} {expected[1]!r:.80}")
            elif interpreted[0] == "value" and not identical(interpreted[1], expected[1]):
                lines.append(f"{name}({t}): 해석기 {interpreted[1]!r:.60} ≠ 파이썬 {expected[1]!r:.60}")
    return lines, compared


# =============================================================================
# identical
# =============================================================================
@pytest.mark.parametrize(
    ("left", "right", "same"),
    [
        (0.0, -0.0, False),
        (float("nan"), float("nan"), True),
        (1, 1.0, False),
        (True, 1, False),
        (np.zeros(2), np.zeros(2, dtype=np.float32), False),
        (np.zeros(2), np.zeros((1, 2)), False),
        (np.array([1.0, 2.0]), np.array([1.0, 2.0]), True),
        (np.float64(1.5), 1.5, False),
        (text_array(2), text_array(2), True),
    ],
)
def test_identical_compares_type_dtype_shape_and_bits(left: Any, right: Any, same: bool) -> None:
    assert identical(left, right) is same


# =============================================================================
# 문법의 모든 코드를 쓰는 모델
# =============================================================================
def test_every_form_is_accepted_and_typed() -> None:
    from uju.ir.infer import model_types

    model_ir = build_model_ir(EveryForm)
    assert not model_ir.rejections(), [rejection.describe() for rejection in model_ir.rejections()]
    types = model_types(model_ir.view())
    assert all(found.returns.kind != "unknown" for found in types.values())
    assert types["count"].locals["total"].kind == "int"
    assert types["fallback"].locals["value"].kind == "float"


def test_every_form_matches_the_python_path() -> None:
    differences, compared = value_differences(
        build_model_ir(EveryForm), lambda: EveryForm(projection_months=24), range(-1, 26)
    )
    assert compared > 200
    assert not differences, "\n".join(differences[:20])


def test_a_failure_points_at_the_line_of_the_model_source() -> None:
    """ujuboard 는 예외의 트레이스백에서 모델 파일과 줄을 찾습니다."""
    evaluator = Evaluator(build_model_ir(EveryForm), EveryForm(projection_months=24))
    with pytest.raises(RuntimeError, match="t= 21") as caught:
        evaluator.read_at("check", 21)
    frame = traceback.extract_tb(caught.value.__traceback__)[-1]
    lines, first = inspect.getsourcelines(EveryForm.check.func)
    assert (Path(frame.filename), frame.name) == (Path(irmodels.__file__), "check")
    assert frame.lineno == first + next(i for i, line in enumerate(lines) if "raise" in line)


# =============================================================================
# 이 폴더의 테스트에 있는 모델
# =============================================================================
@pytest.mark.parametrize("path", model_files(), ids=lambda path: path.stem)
def test_test_models_match_the_python_path(path: Path) -> None:
    """입력 없이 만든 인스턴스로 비교합니다. 입력이 없으면 두 쪽이 같은 예외를 내야 합니다."""
    for model_cls in models_in(path):
        model_ir = build_model_ir(model_cls)
        for product in model_spec(model_cls).products or (None,):

            def make(model_cls=model_cls, product=product) -> Any:
                instance = model_cls(projection_months=24)
                if product is not None:
                    instance.product = product
                return instance

            try:
                make()
            except Exception:  # 인자 없이는 만들 수 없는 모델입니다.
                continue
            differences, _compared = value_differences(model_ir, make, range(-1, 27))
            assert not differences, f"{model_cls.__name__} 상품 {product}:\n" + "\n".join(differences[:20])


# =============================================================================
# 정기보험 모델
# =============================================================================
@pytest.mark.parametrize("source", termmodel.VARIANTS.values(), ids=termmodel.VARIANTS)
def test_the_term_model_matches_the_python_path(source: str, tmp_path: Path) -> None:
    model_cls, contracts = term_contracts(tmp_path / "term", source)
    model_ir = build_model_ir(model_cls)
    for make in (make for contract in contracts for make in contract.values()):
        differences, _compared = value_differences(model_ir, make, every_time(make))
        assert not differences, "\n".join(differences[:20])


# =============================================================================
# 무작위 모델
# =============================================================================
#: 난수의 시드입니다. 시드가 같으면 모델도 같습니다.
RANDOM_SEEDS = range(24)


@pytest.mark.parametrize("seed", RANDOM_SEEDS)
def test_random_models_match_the_python_path(seed: int, tmp_path: Path, request) -> None:
    source = RandomModel(seed).source()
    model_cls, contracts = term_contracts(tmp_path / "random_term", source)
    model_ir = build_model_ir(model_cls)
    assert not model_ir.rejections(), [rejection.describe() for rejection in model_ir.rejections()]
    for make in (make for contract in contracts for make in contract.values()):
        differences, _compared = value_differences(model_ir, make, every_time(make))
        with source_kept(request, source):
            assert not differences, "\n".join(differences[:20])
