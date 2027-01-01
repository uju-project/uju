"""모델 인스턴스의 정의를 빌드 없이 계산합니다. `Uju.compute` 가 씁니다.

해석기(`uju.ir.interpret.Evaluator`)로 계산해 결과 레코드(0차원 `np.recarray`) 하나로 반환합니다. 프로퍼티를 의존하는
순서대로 먼저 계산하고, 시간 메서드는 앞 시점을 읽는 것과 뒤 시점을 읽는 것을 나눠 시점 순서대로 계산합니다. 시간 축의
길이와 루프의 끝은 C 엔진과 같은 식입니다(`uju.timeaxis`).

이 모듈은 분석기와 IR 을 import 하므로, `uju.core` 는 계산할 때 이 모듈을 import 합니다.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import numpy as np

from . import timeaxis
from .analysis.info import AttributeInfo
from .computeprofile import ComputeProfile, NoProfile
from .definitions import DefinitionKind, parse_return_type
from .ir.graph import closure, model_dependencies
from .ir.interpret import Evaluator, Schedule
from .ir.model import ModelIR, build_model_ir
from .ir.pyfunction import body_function
from .plural import counted
from .schema import Record

#: 모델 클래스의 IR 을 저장하는 클래스 속성입니다. ujuboard 는 모델 파일이 바뀔 때마다 클래스를 새로 만들고, 앞의
#: 클래스는 IR 과 함께 메모리에서 없어집니다. `WeakKeyDictionary` 에 저장하면 IR 이 클래스를 참조하므로 둘 다 남습니다.
_IR_ATTRIBUTE = "_uju_model_ir"

#: IR 을 만드는 동안 잡는 잠금입니다. ujuboard 의 다른 스레드가 IR 을 만들고 있으면 계산은 그것을 기다렸다가 씁니다.
_MODEL_IR_LOCK = threading.Lock()


def model_ir(model_cls: type) -> ModelIR:
    """모델 클래스의 IR 입니다. 클래스마다 한 번 만듭니다."""
    # `getattr` 로 읽으면 부모 클래스의 IR 이 나옵니다.
    found = model_cls.__dict__.get(_IR_ATTRIBUTE)
    if found is not None:
        return found
    with _MODEL_IR_LOCK:
        found = model_cls.__dict__.get(_IR_ATTRIBUTE)
        if found is None:
            found = build_model_ir(model_cls)
            setattr(model_cls, _IR_ATTRIBUTE, found)
    return found


def prepare_bodies(model_cls: type, product: Any = None, variables: str | list[str] | None = None) -> int:
    """첫 계산이 빨라지도록 IR 과 정의의 본문을 미리 컴파일하고, 컴파일한 정의의 수를 반환합니다.

    `variables` 와 그것이 의존하는 정의가 대상입니다. `None` 이면 상품 `product` 의 모든 정의입니다. 모델 문법에 없는
    코드가 있는 정의는 건너뜁니다. 그런 정의는 계산할 때 오류가 납니다.

    모델 인스턴스를 쓰지 않습니다. 그래서 ujuboard 가 다른 스레드에서 부르는 동안에도 인스턴스로 계산할 수 있습니다.
    """
    model = model_ir(model_cls)
    view = model.view(product if model.has_cases else None)
    requested = _variable_names(variables)
    names = list(view.definitions) if requested is None else closure(model_dependencies(view), requested)
    ready = [view.definitions[name] for name in names if name in view.definitions]
    ready = [definition for definition in ready if not definition.rejections]
    for definition in ready:
        body_function(definition, model.returns)
    return len(ready)


class ComputeSession:
    """모델 인스턴스 하나에서 여러 번 계산할 때, 앞서 계산한 정의의 값을 다시 씁니다.

    인스턴스의 실행 입력(계약, 시나리오, 상품, run_id, 표 폴더 등)이 바뀌면 처음부터 다시 계산합니다.
    """

    def __init__(self, model) -> None:
        self.model = model
        self._reset()

    def _reset(self) -> None:
        self.evaluator = Evaluator(model_ir(type(self.model)), self.model)
        #: 마지막 결과 레코드입니다. 처음에는 필드가 없습니다.
        self.data = np.zeros((), dtype=[])
        #: 해석기를 만들 때까지 실행 입력이 바뀐 횟수입니다. 달라졌으면 처음부터 다시 계산합니다.
        self.generation = self.model._input_generation

    @property
    def done(self) -> frozenset[str]:
        """이미 계산한 정의의 이름입니다."""
        return frozenset(self.data.dtype.names)

    def compute(
        self,
        variables: str | list[str] | None = None,
        *,
        profile: bool = False,
        profile_path: str | Path | None = None,
    ) -> np.recarray:
        """`variables` 와 그것이 의존하는 정의를 계산합니다. 결과 레코드에는 앞서 계산한 정의도 있습니다.

        모두 앞서 계산한 이름이면 마지막 결과 레코드를 그대로 반환합니다.
        예외가 나면 이번에 계산한 값은 버립니다.
        """
        if self.model._input_generation != self.generation:
            self._reset()
        names = _variable_names(variables)
        if names is not None and self.done.issuperset(names):
            return self.data.view(np.recarray)
        recorder = ComputeProfile(profile_path) if profile or profile_path is not None else NoProfile()
        with recorder.stage("compute", "compute_total", kind="TOTAL"):
            with recorder.stage("preprocess", "preprocess_total", kind="TOTAL"):
                with recorder.stage("preprocess", "dependency_order"):
                    plan = self.evaluator.schedule(self.evaluator.view.definitions if names is None else names)
                with recorder.stage("preprocess", "dtype_data"):
                    data = self._next_record(plan)
            self._fill(data, plan, recorder)
        recorder.save()
        self.data = data
        return data.view(np.recarray)

    def _next_record(self, plan: Schedule) -> np.ndarray:
        """앞서 계산한 값과, `plan` 의 정의를 쓸 빈 필드가 있는 결과 레코드입니다.

        큰 모델은 모든 정의의 필드를 만들면 몇 GB 이므로 계산하는 정의의 필드만 만듭니다.
        """
        names = {*plan.properties, *plan.forward, *plan.backward, *self.done}
        attributes = self.model._get_static_analyzer().attributes
        definitions = {name: info for name, info in attributes.items() if name in names}
        length = 1
        if any(info.kind is DefinitionKind.TIME_METHOD for info in definitions.values()):
            length = int(timeaxis.axis_length(self.model.uju_spec.calc_end_max, int(self.model.projection_months)))
        data = np.zeros((), dtype=record_dtype(definitions, length))
        _clear_text(data)
        for name in self.done:
            data[name] = self.data[name]
        return data

    def _fill(self, data: np.ndarray, plan: Schedule, recorder: ComputeProfile | NoProfile) -> None:
        """아직 계산하지 않은 정의를 `plan` 의 순서로 계산해 `data` 에 씁니다."""
        done = self.done
        properties = [name for name in plan.properties if name not in done]
        read = recorder.timed(self.evaluator.read)
        with recorder.stage("compute", "properties_total", kind="TOTAL", calls=len(properties)):
            for name in properties:
                _compute_into(data, name, name, read, name)
        recorder.add_definitions("PROPERTY", properties)

        read_at = recorder.timed(self.evaluator.read_at)
        for direction, steps, names in (
            ("forward", range(plan.stop), plan.forward),
            ("backward", range(plan.stop - 1, -1, -1), plan.backward),
        ):
            methods = [(name, data[name]) for name in names if name not in done]
            with recorder.stage("compute", f"{direction}_loop_total", kind="TOTAL"):
                for t in steps:
                    for name, column in methods:
                        _compute_into(column, t, f"{name}(t={t})", read_at, name, t)
            recorder.add_definitions("TIME_METHOD", [name for name, _ in methods], direction.upper())


def _compute_into(target: np.ndarray, key: str | int, where: str, read: Callable, *args: Any) -> None:
    """정의 하나를 `read(*args)` 로 계산해 `target[key]` 에 씁니다. `where` 는 오류에 적을 이름(`X`, `X(t=3)`)입니다."""
    try:
        value = read(*args)
    except Exception as error:
        # 어느 정의에서 멈췄는지 예외에 덧붙입니다. ujuboard 의 「문제」 탭이 보여 줍니다.
        error.add_note(f"While computing: {where}")
        raise
    _store(target, key, value, where)


def _store(target: np.ndarray, key: str | int, value: Any, where: str) -> None:
    """계산한 값을 결과 레코드에 씁니다. `None` 은 0 이므로 쓰지 않습니다.

    값과 필드가 맞지 않으면 `ValueError` 입니다. numpy 는 문자열 `"12"` 를 수 필드에 12 로 바꿔 쓰고, 수를 문자열 필드에
    그대로 쓰므로 문자인지는 먼저 확인합니다.
    """
    if value is None:
        return
    if isinstance(value, Record):
        value = value.to_numpy()
    field = target.dtype.fields[key][0] if isinstance(key, str) else target.dtype
    text_field = field.base.kind == "O"
    if text_field != _is_text(value):
        kind = "a string field" if text_field else "a non-string field"
        raise ValueError(
            f"The value of definition {where} cannot be stored in the field of the result record. "
            f"The field is {kind} and the value is {type(value).__name__} {value!r:.80}. "
            "Make the dtype of the return annotation and the value the definition returns agree."
        )
    if text_field:
        # numpy 문자열(`np.str_`)은 `repr` 이 달라 파이썬 `str` 로 바꿉니다.
        value = str(value) if isinstance(value, str) else np.asarray(value, dtype=str).astype(object)
    try:
        target[key] = value
    except (ValueError, TypeError) as error:
        found, given = np.asarray(target[key]), np.asarray(value)
        raise ValueError(
            f"The value of definition {where} cannot be stored in the field of the result record. The field has shape "
            f"{found.shape} and dtype {found.dtype}; the value has shape {given.shape} and dtype {given.dtype}. "
            "Make the Shape and dtype of the return annotation and the value the definition returns agree."
        ) from error


def _is_text(value: Any) -> bool:
    """문자열이거나 원소가 모두 문자열인 배열인지입니다."""
    if not isinstance(value, np.ndarray):
        return isinstance(value, str)
    return value.dtype.kind == "U" or (value.dtype.kind == "O" and all(isinstance(item, str) for item in value.flat))


def _clear_text(data: np.ndarray) -> None:
    """문자열 필드를 빈 문자열로 채웁니다. `np.zeros` 는 object 필드를 정수 0 으로 채웁니다."""
    for name, (field, *_offset) in data.dtype.fields.items():
        if field.base.kind == "O":
            data[name] = ""


def _variable_names(variables: str | list[str] | None) -> list[str] | None:
    """`variables` 인자를 이름의 목록으로 바꿉니다. `None` 은 모든 정의입니다."""
    if variables is None:
        return None
    if isinstance(variables, str):
        return [variables]
    if not isinstance(variables, list) or any(not isinstance(name, str) for name in variables):
        raise TypeError("variables must be str, list[str] or None.")
    return variables


def record_dtype(definitions: Mapping[str, AttributeInfo], length: int) -> np.dtype:
    """`definitions` 의 값을 쓰는 결과 레코드의 dtype 입니다. 시간 메서드의 필드는 첫 축이 길이 `length` 인 시간
    축입니다.

    numpy 구조화 dtype 의 크기는 C int(약 2.1 GB)를 넘을 수 없습니다. 넘으면 `ValueError` 입니다.
    """
    if length < 1:
        raise ValueError(f"The time axis length must be 1 or more: {length}")
    fields: list[np.dtype] = []
    for info in definitions.values():
        base, shape = _field_type(info.return_type)
        fields.append(np.dtype((base, (length, *shape) if info.kind is DefinitionKind.TIME_METHOD else shape)))
    # numpy 는 합계가 C int 를 넘는 dtype 을 예외 없이 음수 크기로 만듭니다.
    if (total := sum(field.itemsize for field in fields)) > np.iinfo(np.intc).max:
        raise ValueError(
            f"The record dtype exceeds the numpy limit (about 2.147 GB): {counted(len(fields), 'field')}, "
            f"about {total / 1e9:.2f} GB in total. Reduce the widths or the variables to compute."
        )
    return np.dtype(list(zip(definitions, fields, strict=True)))


def _field_type(return_type: Any) -> tuple[Any, tuple[int, ...]]:
    """반환 타입의 값을 쓰는 필드의 자료형과 모양입니다. 타입을 알 수 없으면 float64 스칼라입니다.

    문자열은 object 필드에 그대로 씁니다. 길이가 정해진 문자열 필드(`U`)는 긴 문자열을 잘라 쓰기 때문입니다. bool 은
    int8 의 0 과 1 입니다. Record 는 그 클래스의 dtype 이고, 문자열 필드의 길이는 Record 가 검사합니다.
    """
    parsed = parse_return_type(return_type)
    if parsed is None:
        return np.float64, ()
    if parsed.is_record:
        return parsed.record_cls._dtype, ()
    return {"U": object, "b": np.int8}.get(parsed.dtype.kind, parsed.dtype), tuple(map(int, parsed.shape))
