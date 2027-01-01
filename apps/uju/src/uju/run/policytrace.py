"""계약을 파이썬으로 계산하며 엔진이 멈춘 원인을 찾습니다. `uju inspect policy` 가 씁니다.

`uju run` 과 같은 실행 입력으로 모델 인스턴스를 만들고 기록 변수를 계산하면서 셋을 모읍니다.

- 계약이 읽은 표의 이름. 없는 표와 읽은 방법을 함께 적습니다.
- 변수마다 처음 난 예외와, 예외가 난 모델 코드의 위치.
- 엔진만 계산하는 프로퍼티의 예외. 엔진은 기록 변수가 참조할 수 있는 프로퍼티를 계약마다 모두 계산하지만, 파이썬은
  실제로 읽은 것만 계산합니다. 그 계약이 쓰지 않는 프로퍼티에서 예외가 나면 엔진만 중단합니다.

결과는 :class:`PolicyTrace` 로 반환하고, 출력은 :mod:`uju.cli.inspectpolicy` 가 합니다. 계약마다 모델 인스턴스를 새로
만듭니다. 앞 계약의 조회가 캐시되어 있으면 다음 계약이 읽은 표를 알 수 없습니다.
"""

from __future__ import annotations

import re
import time
import traceback
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

import numpy as np

from uju import config
from uju.definitions import DefinitionKind
from uju.spec import model_spec, resolve_product
from uju.tables.messages import describe_error

from . import job as runjob

if TYPE_CHECKING:
    from uju.ir.interpret import Evaluator

#: 없으면 계약을 계산할 수 없는 실행 입력입니다.
REQUIRED_JOB_KEYS: tuple[str, ...] = ("policy_dir", "table_dirs")

#: 표를 읽은 방법입니다. 표 메서드, 격자 참조를 만드는 `grid_ref`, 그 참조로 읽는 `grid_cell` 입니다.
ROUTE_LOOKUP = "lookup"
ROUTE_GRID_REF = "grid_ref"
ROUTE_GRID_CELL = "grid_cell"


# =============================================================================
# 결과
# =============================================================================
@dataclass(frozen=True)
class VariableValue:
    """기록 변수 하나의 값입니다. 시간 메서드는 계산 구간의 시작 시점의 값입니다.

    ``seconds`` 는 앞 변수의 값을 얻은 뒤 이 값을 얻기까지 걸린 시간입니다. 시간 메서드는 함께 계산하므로 그 시간은 첫
    변수에 들어갑니다.
    """

    name: str
    value: Any
    seconds: float


@dataclass(frozen=True)
class EvaluationFailure:
    """정의 하나를 계산하다 난 예외입니다."""

    attribute: str
    type: str
    message: str
    #: 예외가 난 모델 코드의 `파일:줄 함수`. 모델 패키지 밖에서만 난 예외면 비어 있습니다.
    frame: str

    @classmethod
    def of(cls, attribute: str, error: BaseException, model: Any, package_dir: Path) -> EvaluationFailure:
        """`model` 이 `attribute` 를 계산하다 난 예외입니다. 격자 참조의 예외는 표 이름과 달로 풀어 적습니다."""
        described = describe_error(error, model._get_table_pool().strings)
        message = " ".join((described or str(error)).split())
        return cls(attribute, type(error).__name__, message, model_frame(error, package_dir))


@dataclass
class TableUse:
    """계약이 읽은 표 하나입니다. ``routes`` 는 읽은 방법(`ROUTE_*`)을 처음 쓴 순서로 담습니다."""

    name: str
    found: bool
    routes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Lookup:
    """표 메서드의 조회 하나입니다. 찾지 못했으면 행과 컬럼이 `None` 입니다."""

    table: str
    keys: tuple[Any, ...]
    row: int | None = None
    column: int | None = None

    @property
    def found(self) -> bool:
        return self.row is not None


class EngineCheck(NamedTuple):
    """엔진이 계약마다 계산하는 프로퍼티를 파이썬으로 모두 계산한 결과입니다."""

    #: 엔진이 계산하는 프로퍼티의 수와, 그중 기록 변수를 계산할 때 파이썬이 이미 계산한 수입니다.
    properties: int = 0
    python_used: int = 0
    #: 엔진만 계산하는 프로퍼티의 예외입니다. 기록 변수를 계산할 때 난 것과 같은 예외는 넣지 않습니다.
    errors: tuple[EvaluationFailure, ...] = ()
    #: 예외가 난 프로퍼티의 수입니다. ``errors`` 에 넣지 않은 것도 셉니다. 0 이 아니면 그 계약은 엔진에서도 중단합니다.
    failed: int = 0


@dataclass
class PolicyTrace:
    """계약 하나를 추적한 결과입니다."""

    policy_id: int
    path: Path
    row: int
    scenario: int
    #: `--times` 로 고른 시점들입니다. 평가 시점(`time = 0`)부터 센 개월입니다.
    times: tuple[int, ...] = ()
    values: list[VariableValue] = field(default_factory=list)
    errors: list[EvaluationFailure] = field(default_factory=list)
    #: 변수마다 ``times`` 시점들의 값입니다. 계산하지 못한 변수는 없습니다.
    series: dict[str, list[Any]] = field(default_factory=dict)
    engine: EngineCheck = field(default_factory=EngineCheck)
    search_dirs: list[str] = field(default_factory=list)
    tables: list[TableUse] = field(default_factory=list)
    lookups: list[Lookup] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return bool(self.errors or self.engine.errors)


# =============================================================================
# 실행 입력과 모델
# =============================================================================
def run_job() -> dict[str, Any]:
    """작업 폴더의 `[run]` 에 적힌 실행 입력입니다. 계약 폴더나 표 폴더가 없으면 `ValueError` 입니다."""
    job = runjob.root_job()
    if missing := [key for key in REQUIRED_JOB_KEYS if key not in job]:
        raise ValueError(
            f"Run inputs are missing: {', '.join(f'[run] {key}' for key in missing)}; config: {config.config_path()}\n"
            "  → The config decides the policy files and table folders to trace with. To trace with other "
            "tables or policies, point to a work folder with that config using -C."
        )
    return job


def resolve_run_id(job: dict[str, Any], requested: int | None) -> int:
    """추적할 run_id 입니다. 생략하면 `[run] run_ids` 의 첫 값이고, `run_ids` 가 없으면 `uju run` 처럼 1 입니다."""
    run_ids = job.get("run_ids", [1])
    if requested is None:
        return run_ids[0]
    if requested not in run_ids:
        raise ValueError(
            f"run_id not in [run] run_ids: {requested}; possible values: {', '.join(map(str, run_ids))} "
            f"(config: {config.config_path()})\n"
            "  → Choose a value from the list, or add that run_id to [run] run_ids."
        )
    return requested


def model_kwargs(job: dict[str, Any], run_id: int | None = None) -> dict[str, Any]:
    """실행 입력을 모델 생성자의 인자로 바꿉니다. 생성 `main.py` 가 넘기는 값과 같습니다."""
    kwargs = {key: job[key] for key in runjob.CTOR_KEYS if key in job}
    kwargs["run_id"] = resolve_run_id(job, run_id)
    if "params" in job:
        kwargs["run_params"] = dict(job["params"])
    return kwargs


def bind_product(model_cls: type, name: str | None) -> str | None:
    """계산할 상품을 모델 클래스에 지정하고 그 이름을 반환합니다. `name` 을 생략하면 `[build] products` 의 첫
    상품입니다.

    모델이 상품을 선언하지 않았거나 계약 파일이 상품을 정하면(`uju_spec.product_files`) 지정하지 않고 ``None`` 을
    반환합니다.
    """
    spec = model_spec(model_cls)
    if not spec.products:
        return None
    if spec.product_files:
        if name:
            raise ValueError(
                f"In this model the policy file decides the product (uju_spec.product_files); drop --product {name}."
            )
        return None
    chosen = name or next(iter(config.get_settings().build_products), None)
    if not chosen:
        raise ValueError("Choose a product: --product, or [build] products in uju.toml.")
    model_cls._uju_build_product = resolve_product(model_cls, chosen)
    return str(model_cls._uju_build_product)


def unknown_variables(model_cls: type, ctor: dict[str, Any], names: Sequence[str]) -> list[str]:
    """모델에 없는 변수 이름들입니다."""
    attributes = model_cls(**ctor)._get_static_analyzer().attributes
    return [name for name in names if name not in attributes]


def property_evaluator(model: Any) -> Evaluator:
    """모델 인스턴스의 프로퍼티를 계산하는 해석기입니다. 읽은 프로퍼티와 그것이 읽는 프로퍼티만 계산합니다.

    모델 객체의 프로퍼티는 읽지 않습니다. 본문을 파이썬 그대로 실행해서, 엔진과 `model.compute` 가 정수로 세는 bool 의
    계산이 numpy 의 규칙을 따릅니다. 계약 칸을 비교한 값 둘을 더하면 1 이고 빼면 `TypeError` 입니다.
    """
    # 분석기를 들이는 모듈이라 호출할 때 import 합니다.
    from uju.compute import model_ir
    from uju.ir.interpret import Evaluator

    return Evaluator(model_ir(type(model)), model)


def origin_time(properties: Evaluator, model_cls: type) -> int:
    """계산 구간의 시작인 `uju_spec.calc_origin` 의 인덱스입니다. 실행처럼 음수는 0 이고, 선언이 없어도 0 입니다."""
    point = model_spec(model_cls).origin_point
    if point is None:
        return 0
    return point.index(properties.read)


# =============================================================================
# 기록 변수의 계산
# =============================================================================
#: `Uju.compute` 가 예외에 붙이는 노트에서 예외가 난 정의의 이름을 찾습니다. 노트의 이름은 `X` 또는 `X(t=3)` 입니다.
_FAILING_DEFINITION = re.compile(r"While computing: (\w+)")


def time_series(model: Any, names: Sequence[str]) -> dict[str, Any]:
    """기록 변수 가운데 시간 메서드를 함께 계산해 시간 축의 배열로 반환합니다.

    따로 계산하면 겹치는 의존을 변수마다 다시 계산하므로 큰 모델에서는 계약 하나에 몇 분이 걸립니다. 예외가 나면 예외가
    난 정의에 의존하는 변수를 빼고 나머지를 다시 계산합니다. 뺀 변수는 결과에 없고, :func:`evaluate_times` 가 따로
    계산하며 그 변수의 예외를 냅니다.
    """
    analyzer = model._get_static_analyzer()
    remaining = [name for name in names if _is_time_method(analyzer, name)]
    while remaining:
        try:
            result = model.compute(remaining)
        except Exception as error:
            failing = _FAILING_DEFINITION.findall("\n".join(getattr(error, "__notes__", ())))
            if not failing:
                return {}
            independent = [name for name in remaining if failing[-1] not in analyzer.upstream(name, include_weak=True)]
            if len(independent) == len(remaining):
                return {}
            remaining = independent
        else:
            return {name: result[name] for name in remaining}
    return {}


def evaluate_times(
    model: Any, name: str, indexes: Sequence[int], series: Any = None, properties: Evaluator | None = None
) -> list[Any]:
    """변수 하나를 시간 축의 `indexes` 에서 계산합니다. 프로퍼티는 모든 시점에서 값이 같습니다.

    `series` 는 :func:`time_series` 가 미리 계산한 배열입니다. 없으면 `model.compute` 로 계산합니다. 시간 메서드를 직접
    부르면 역방향 정의가 만기까지 재귀해 `RecursionError` 가 납니다. 시점이 시간 축을 벗어나면 `IndexError` 입니다.
    다만 계약이 시간 축 안에서 끝나면(`calc_end`) 축 밖의 시점은 실행처럼 0 입니다.
    프로퍼티는 `properties` 로 계산합니다(:func:`property_evaluator`). 없으면 새로 만듭니다.

    배열과 Record 는 복사해서 반환합니다. `series` 는 `compute` 가 계산한 결과 전체를 가리키는 뷰라서, 값이 뷰로 남으면
    변수마다 수백 MB 가 메모리에 남습니다.
    """
    if not _is_time_method(model._get_static_analyzer(), name):
        return [_own((properties or property_evaluator(model)).read(name))] * len(indexes)
    if series is None:
        series = model.compute([name])[name]
    length = len(series)
    ended = any(index >= length for index in indexes) and _ends_on_the_axis(model, length, properties)
    if outside := [index for index in indexes if index < 0 or (index >= length and not ended)]:
        raise IndexError(
            f"Time axis index {outside} is outside the time axis of the Python path (length {length} = "
            f"uju_spec.calc_end_max, or [run] projection_months without it)"
        )
    return [_own(series[index]) if index < length else _own(np.zeros_like(series[:1])[0]) for index in indexes]


def _ends_on_the_axis(model: Any, length: int, properties: Evaluator | None) -> bool:
    """계약의 `calc_end` 가 길이 `length` 인 시간 축 안인지입니다. 그러면 축 밖의 시점도 계산의 끝 뒤라서 값이 0 입니다.

    실행이 그 시점을 0 으로 읽습니다. 평가 시점이 `calc_end_max` 를 넘도록 오래된, 만기가 지난 계약이 그렇습니다.
    """
    end = model_spec(type(model)).end_point
    return end is not None and end.index((properties or property_evaluator(model)).read) <= length


def _own(value: Any) -> Any:
    return value.copy() if isinstance(value, (np.ndarray, np.void)) else value


def _is_time_method(analyzer: Any, name: str) -> bool:
    info = analyzer.attributes.get(name)
    return info is not None and info.kind is DefinitionKind.TIME_METHOD


def model_frame(error: BaseException, package_dir: Path) -> str:
    """예외가 난 모델 코드의 `파일:줄 함수` 입니다.

    호출 스택에서 모델 패키지 안의 가장 안쪽이고, 없으면 빈 문자열입니다.
    """
    root = package_dir.resolve()
    for frame in reversed(traceback.extract_tb(error.__traceback__)):
        path = Path(frame.filename).resolve()
        if path.is_relative_to(root):
            return f"{path.name}:{frame.lineno} {frame.name}"
    return ""


# =============================================================================
# 엔진만 계산하는 프로퍼티
# =============================================================================
def engine_properties(model: Any, names: Sequence[str]) -> list[str]:
    """엔진이 계약마다 계산하는 프로퍼티를 계산 순서로 반환합니다."""
    analyzer = model._get_static_analyzer()
    return [
        name
        for name in analyzer.computation_order(names)
        if analyzer.attributes[name].kind is not DefinitionKind.TIME_METHOD
    ]


def engine_only_errors(
    model: Any,
    properties: Evaluator,
    names: Sequence[str],
    package_dir: Path,
    known: Collection[EvaluationFailure] = (),
) -> EngineCheck:
    """엔진이 계산하는 프로퍼티 가운데 파이썬이 아직 계산하지 않은 것을 모두 계산합니다.

    `properties` 는 기록 변수의 프로퍼티를 계산한 해석기이고 `known` 은 그때 난 예외입니다. 예외가 난 프로퍼티는 값이
    남지 않아 여기서 다시 계산하므로, 종류와 메시지가 같은 예외는 ``errors`` 에 넣지 않고 ``failed`` 에만 셉니다.
    """
    computed_by_engine = engine_properties(model, names)
    unused = [name for name in computed_by_engine if not properties.holds(name)]
    seen = {(item.type, item.message) for item in known}
    errors: list[EvaluationFailure] = []
    failed = 0
    for name in unused:
        try:
            properties.read(name)
        except Exception as error:
            failed += 1
            item = EvaluationFailure.of(name, error, model, package_dir)
            if (item.type, item.message) not in seen:
                errors.append(item)
    used = len(computed_by_engine) - len(unused)
    return EngineCheck(len(computed_by_engine), used, tuple(errors), failed)


# =============================================================================
# 추적
# =============================================================================
class _TableLog:
    """모델 인스턴스 하나가 읽은 표를 읽은 순서로 기록합니다.

    인스턴스의 표 풀과 조회 메서드를 기록하는 함수로 바꿉니다. 격자 참조는 표 풀을 거치지 않고 읽으므로 따로 기록합니다.
    표 풀 전체를 배열로 만드는 동안 읽는 표는 계약이 읽은 것이 아니므로 기록하지 않습니다.
    """

    def __init__(self, model: Any) -> None:
        self.tables: dict[str, TableUse] = {}
        self.lookups: list[Lookup] = []
        self._loading = 0
        #: 격자 참조의 값과 그 참조가 가리키는 표의 이름입니다.
        self._refs: dict[tuple[int, ...], str] = {}

        pool = model._get_table_pool()
        self.search_dirs = [str(directory) for directory in pool.dirs]
        pool.get = self._logged_get(pool.get)
        model._get_flat_tables = self._unlogged(model._get_flat_tables)
        model._get_grid_tables = self._unlogged(model._get_grid_tables)
        model.grid_ref = self._logged_grid_ref(model.grid_ref)
        model.grid_cell = self._logged_grid_cell(model.grid_cell)
        model._find_cell = self._logged_find(model._find_cell)

    def _note(self, name: str, found: bool, route: str) -> None:
        use = self.tables.setdefault(name, TableUse(name, found))
        if route not in use.routes:
            use.routes.append(route)

    def _logged_get(self, original: Callable[..., Any]) -> Callable[..., Any]:
        def get(name):
            table = original(name)
            if not self._loading:
                self._note(str(name), table is not None, ROUTE_LOOKUP)
            return table

        return get

    def _logged_grid_ref(self, original: Callable[..., Any]) -> Callable[..., Any]:
        from uju.tables.codes import REF_BASE, REF_TABLE_ABSENT

        def grid_ref(out, table_name, *keys):
            ref = original(out, table_name, *keys)
            self._note(str(table_name), int(ref[REF_BASE]) != REF_TABLE_ABSENT, ROUTE_GRID_REF)
            self._refs[tuple(map(int, ref))] = str(table_name)
            return ref

        return grid_ref

    def _logged_grid_cell(self, original: Callable[..., Any]) -> Callable[..., Any]:
        def grid_cell(ref, scenario_id, month, **kwargs):
            if name := self._refs.get(tuple(map(int, ref))):
                self._note(name, self.tables[name].found, ROUTE_GRID_CELL)
            return original(ref, scenario_id, month, **kwargs)

        return grid_cell

    def _logged_find(self, original: Callable[..., Any]) -> Callable[..., Any]:
        def find_cell(table_name, keys):
            cell = original(table_name, keys)
            place = () if cell is None else (cell.row, cell.column)
            self.lookups.append(Lookup(str(table_name), tuple(keys), *place))
            return cell

        return find_cell

    def _unlogged(self, original: Callable[..., Any]) -> Callable[..., Any]:
        def call(*args, **kwargs):
            self._loading += 1
            try:
                return original(*args, **kwargs)
            finally:
                self._loading -= 1

        return call


@dataclass(frozen=True)
class Tracer:
    """같은 모델과 실행 입력으로 계약 여럿을 추적합니다."""

    model_cls: type
    #: 모델 생성자의 인자입니다(:func:`model_kwargs`).
    ctor: dict[str, Any]
    package_dir: Path
    #: 계산할 기록 변수의 이름입니다.
    names: list[str]
    scenario: int
    #: 저장 시점과 함께 볼 시점들입니다. 평가 시점부터 센 개월입니다.
    times: tuple[int, ...] = ()

    def trace(self, policy_id: int, path: Path, row: int) -> PolicyTrace:
        """`path` 의 `row` 번째 계약을 추적합니다."""
        model = self.model_cls(**self.ctor)
        log = _TableLog(model)
        model._set_policy_filepath(path)
        model.policy_id = row
        model.scenario_id = self.scenario

        result = PolicyTrace(policy_id, path, row, self.scenario, self.times, search_dirs=log.search_dirs)
        properties = property_evaluator(model)
        self._compute(model, properties, result)
        result.engine = engine_only_errors(model, properties, self.names, self.package_dir, result.errors)
        result.tables = list(log.tables.values())
        result.lookups = log.lookups
        return result

    def _compute(self, model: Any, properties: Evaluator, result: PolicyTrace) -> None:
        """기록 변수의 값과 예외를 `result` 에 채웁니다. 계산 구간의 시작을 계산하지 못하면 그 예외만 적습니다."""
        try:
            origin = origin_time(properties, self.model_cls)
        except Exception as error:
            point = model_spec(self.model_cls).origin_point
            result.errors.append(EvaluationFailure.of(point.name, error, model, self.package_dir))
            return
        indexes = [origin, *(origin + offset for offset in self.times)]
        started = time.perf_counter()
        computed = time_series(model, self.names)
        for name in self.names:
            try:
                saved, *monthly = evaluate_times(model, name, indexes, computed.get(name), properties)
            except Exception as error:
                result.errors.append(EvaluationFailure.of(name, error, model, self.package_dir))
                continue
            finished = time.perf_counter()
            result.values.append(VariableValue(name, saved, finished - started))
            started = finished
            if self.times:
                result.series[name] = monthly
