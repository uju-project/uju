import dataclasses
import logging
import sys
from collections.abc import Callable, Mapping
from collections.abc import Set as AbstractSet
from pathlib import Path
from typing import Any, Self

import numpy as np
from numpy.typing import NDArray

from . import params as _params
from .carry import PolicyCarry
from .frameworknames import ReservedModelNames, is_framework_class, reserved_names
from .markers import RAISE
from .meta import UjuMeta
from .params import ParamValue
from .policyfields import policy_value, read_policy_table
from .spec import ModelSpec, file_product_key, model_spec, product_of_file, resolve_product
from .tablemethods import _TableReader
from .tables.flat import FlatTables, GridTables
from .tables.pool import TablePool
from .tables.poolcache import open_flat_tables
from .tables.strings import StringPool
from .valueforms import table_name

logger = logging.getLogger(__name__)

#: 파이썬 경로의 재귀 한계. 시간 메서드는 `(self, t)` 별로 캐시되고 `self.X(t - 1)` 로 앞 시점을 호출하므로 `m.X(1499)`
#: 는 1,500 단을 재귀합니다. 한 시점이 쓰는 프레임 수는 모델의 의존 그래프가 정합니다(직접 재귀는 둘, 메서드 셋을 거치는
#: 순환은 여섯, 역방향 사슬 끝에서 순방향 사슬이 이어지면 그 합). 그래서 투영 길이로 어림하지 않고 넉넉한 값 하나를
#: 씁니다. 3.12 부터 파이썬 함수끼리의 호출 프레임은 힙에 쌓이므로 이 깊이가 C 스택을 넘치게 하지 않습니다(직접 재귀
#: 100,000 단을 주 스레드와 워커 스레드에서 확인).
PYTHON_PATH_RECURSION_LIMIT = 100_000


def _ensure_recursion_limit() -> None:
    """파이썬 경로의 재귀 한계를 `PYTHON_PATH_RECURSION_LIMIT` 이상으로 올립니다. 내리지는 않습니다.

    파이썬 기본 한계 1,000 이면 투영이 1,000 개월을 넘는 모델에서 첫 읽기가 `RecursionError` 입니다(모델 예시:
    `m.reserve(0)`, 역방향 1,212 개월. `compute()` 는 축을 루프로 돌아 재귀하지 않습니다). 빌트인에 넘긴
    제너레이터처럼 시점마다 C 를 거쳐 재진입하는 정의는 이 한계와 무관하게 CPython 의 C 재귀 한계(3.12 는 1,500)에서
    중단됩니다. 그 경우의 안내는 `uju.definitions.TimeMethodCache` 가 예외에 붙입니다.
    """
    if sys.getrecursionlimit() < PYTHON_PATH_RECURSION_LIMIT:
        sys.setrecursionlimit(PYTHON_PATH_RECURSION_LIMIT)


def _is_integer(value: object, low: int | None = None, high: int | None = None) -> bool:
    """`value` 가 `low` 이상 `high` 이하의 정수인지 반환합니다. `bool` 은 정수로 보지 않습니다."""
    if isinstance(value, bool) or not isinstance(value, int):
        return False
    return (low is None or value >= low) and (high is None or value <= high)


#: 실행기가 클래스에 둔 사실의 캐시 키입니다. 분석기에서 뽑은 사실의 키는 상품(`Uju.product`)이고 `None` 일 수 있습니다.
_STAMPED_FACTS = object()


@dataclasses.dataclass(frozen=True)
class _CacheFacts:
    """캐시를 지울 때 쓰는 정적 사실입니다. `uju.analysis.facts.runtime_facts` 의 사전을 조회용으로 바꾼 것입니다."""

    properties: frozenset[str]
    time_methods: frozenset[str]
    #: 바뀐 실행 입력(`Uju._clear_caches` 의 ``scope``) → 그 입력에 딸린 속성 이름.
    dependents: Mapping[str, frozenset[str]]
    #: 계약 간 나르기를 선언한 이름 → 키의 정적 부분(`uju.carry`).
    carry_columns: Mapping[str, tuple | None]

    @classmethod
    def of(cls, raw: Mapping[str, Any]) -> Self:
        properties = frozenset(raw["properties"])
        time_methods = frozenset(raw["time_methods"])
        return cls(
            properties=properties,
            time_methods=time_methods,
            dependents={
                "all": properties | time_methods,
                "policy": frozenset(raw["policy_dependent"]),
                "scenario_id": frozenset(raw["scenario_dependent"]),
                "table_lookup": frozenset(raw["table_lookup_dependent"]),
            },
            carry_columns=dict(raw["carry_columns"]),
        )


class Uju(_TableReader, metaclass=UjuMeta):
    """Base class of an actuarial model.

    A model is one declaration, `class Model(Uju)`. Values that do not depend on time are properties, and
    values that do are methods of `t`. The table readers (`table_lookup`, `table_cell`, `global_value`,
    `scenario_column`, `grid_ref`, `grid_cell` and the others) are inherited as well.
    """

    # 표 읽기 메서드의 정의는 내부 기반 `uju.tablemethods._TableReader` 에 있고 `Uju` 가 상속합니다.

    #: 상품 하나로 도는 실행기(엔진 실행기, 보드, `uju inspect policy`)가 클래스에 두는 상품입니다. 계약 파일이 상품을
    #: 정하지 않을 때 `product` 가 이 값을 씁니다. 상품을 쓰지 않는 모델에서는 `None` 입니다.
    _uju_build_product: Any = None

    #: 빌드가 분석해 둔 정적 사실(`uju.analysis.facts.runtime_facts`)입니다. 엔진 실행기가 클래스에 두고
    #: `_runtime_facts()` 가 읽습니다. 모델을 직접 import 한 경로에서는 `None` 입니다.
    _uju_runtime_facts: Mapping[str, Any] | None = None

    #: 모델 계약(`uju.spec.ModelSpec`)입니다. 프레임워크가 모델 클래스에서 값으로 읽는 것은 이것 하나이고, 모델이
    #: `uju_spec = ModelSpec(…)` 로 채웁니다. 적지 않으면 빈 계약입니다.
    uju_spec: ModelSpec = ModelSpec()

    #: 계약 간 나르기(`uju_spec.carry_across_policies`)를 끄는 스위치입니다. 나르기를 켠 값과 끈 값을 비교하는 도구가
    #: 인스턴스에서 바꿉니다.
    _carry_across_policies: bool = True

    #: 인스턴스에 넣는 상태 이름입니다. 클래스 `__dict__` 에 없으므로 이름 검사가 여기서 읽습니다
    #: (`uju.frameworknames._instance_state_attribute`). `self._x = …` 를 더하면 여기에도 적습니다. 테스트가 소스와
    #: 대조합니다.
    _UJU_INSTANCE_NAMES: frozenset[str] = frozenset(
        {
            "_flat_tables",
            "_global_table_name",
            "_grid_tables",
            "_input_generation",
            "_is_initializing",
            "_policies",
            "_policy_carry",
            "_policy_filepath",
            "_policy_id",
            "_policy_product",
            "_projection_months",
            "_run_id",
            "_run_params",
            "_scenario_id",
            "_string_pool",
            "_table_digest",
            "_table_dirs",
            "_table_pool",
            "_valuation_month",
            "_valuation_year",
        }
    )

    def __init__(
        self,
        valuation_year: int | None = None,
        valuation_month: int | None = None,
        projection_months: int | None = None,
        global_table_name: str | Path | None = None,
        run_id: int | None = None,
        policy_filepath: str | Path | None = None,
        table_dirs: str | Path | list[str | Path] | None = None,
        table_digest: str | None = None,
        run_params: Mapping[str, int | float | str] | None = None,
    ) -> None:
        """모델을 초기화합니다.

        ``table_digest`` 는 ``table_dirs`` 의 표 파일 다이제스트(`uju.tables.signatures.table_files_digest`)입니다.
        `uju run` 과 `uju retry` 가 한 번 계산해 넘기면, 워커마다 공유 폴더의 표 파일을 여닫지 않고 풀 캐시를 찾습니다.
        주지 않으면 풀을 처음 쓸 때 계산합니다.

        ``run_params`` 는 `[run.params]` 의 값입니다(:mod:`uju.params`). 모델이 `self.run_param("이름", 기본값)` 으로
        읽습니다.
        """
        _ensure_recursion_limit()

        #: 생성 중에는 지울 캐시가 없고 계약 파일도 읽지 않습니다(`_clear_caches`, `_set_policy_filepath`).
        self._is_initializing = True
        #: 실행 입력이 바뀐 횟수입니다. 인스턴스 밖에서 값을 들고 있는 쪽(`uju.compute.ComputeSession`)이 이
        #: 수로 입력이 바뀐 것을 압니다.
        self._input_generation = 0

        # 실행 값
        self._valuation_year: int | None = None
        self._valuation_month: int | None = None
        self._projection_months: int | None = None
        self._global_table_name: str | None = None
        self._run_id: int | None = None
        self._run_params: dict[str, ParamValue] = {}
        self._scenario_id = 0

        # 계약
        self._policy_filepath: Path | None = None
        #: 지금 계약 파일의 상품이거나 `product` 에 직접 대입한 상품입니다. 없으면 `None` 이고 `product` 가
        #: `_uju_build_product` 를 씁니다.
        self._policy_product: Any = None
        self._policies: NDArray[np.void] | None = None
        self._policy_id = 0
        self._policy_carry = PolicyCarry()

        # 표
        self._table_dirs: list[Path] = []
        #: `_table_dirs` 의 표 파일 다이제스트입니다. 폴더가 바뀌면 버립니다.
        self._table_digest: str | None = None
        #: 문자열 사전입니다. 이미 받은 코드가 다른 문자열을 가리키지 않도록 폴더가 바뀌어도 그대로 둡니다.
        self._string_pool = StringPool()
        #: `(폴더 목록, 표 풀)` 입니다. 폴더가 바뀌면 다시 만듭니다.
        self._table_pool: tuple[list[Path], TablePool] | None = None
        #: `(바탕이 된 표 풀, 표 전부를 이어 붙인 풀)` 입니다.
        self._flat_tables: tuple[TablePool, FlatTables] | None = None
        #: 격자 참조가 찾은 표만 담는 풀입니다. 표 전부의 풀을 열지 않았을 때 씁니다.
        self._grid_tables: GridTables | None = None

        # 공개 프로퍼티로 대입해 값을 검사합니다.
        self.valuation_year = valuation_year
        self.valuation_month = valuation_month
        self.projection_months = projection_months
        self.global_table_name = global_table_name
        self.run_id = run_id
        self.run_params = run_params
        self.table_dirs = table_dirs
        # `table_dirs` 가 다이제스트를 버리므로 그 뒤에 적습니다.
        self._table_digest = table_digest or None
        self._set_policy_filepath(policy_filepath)
        self._is_initializing = False

    # ---- 정적 사실과 캐시 ------------------------------------------------------------------------

    def _get_static_analyzer(self):
        """지금 상품의 정적 분석기를 반환합니다. 모델 클래스에 상품마다 하나씩 둡니다.

        상품이 있으면 그 상품의 뷰입니다. 상품을 합친 뷰에는 다른 상품에만 있는 변수가 들어 있어 `compute()` 가 그
        변수를 계산하려다 중단합니다. 상품을 정하지 않은 인스턴스는 `product` 가 `None` 이라 합친 뷰입니다.
        """
        model_cls = type(self)
        product = self.product
        cache = _static_analyzers(model_cls)
        analyzer = cache.get(product)
        if analyzer is not None:
            return analyzer

        build = model_cls.__dict__.get("_uju_static_analyzer_builder")
        if build is not None:
            analyzer = build(product)
        else:
            # core 와 analyzer 가 서로를 들이지 않도록 여기서 import 합니다.
            from .analysis.analyzer import ModelAnalyzer

            analyzer = ModelAnalyzer(model_cls, product=product) if product is not None else ModelAnalyzer(model_cls)
        cache[product] = analyzer
        return analyzer

    @classmethod
    def _set_runtime_facts(cls, facts: Mapping[str, Any]) -> None:
        """빌드가 분석해 둔 사실을 클래스에 둡니다. 엔진 실행기가 상품이 바뀔 때마다 부릅니다."""
        cls._uju_runtime_facts = facts
        cls._uju_runtime_facts_cache = {}

    def _runtime_facts(self) -> _CacheFacts:
        """캐시를 지울 이름과 나르기 키를 정하는 정적 사실을 반환합니다.

        엔진 실행기는 빌드가 분석해 둔 사실을 클래스의 `_uju_runtime_facts` 에 둡니다. 그러면 프로세스마다 정적 분석기를
        만들지 않습니다(큰 모델에서 십여 초). 그 사실이 없으면 분석기에서 같은
        함수(`uju.analysis.facts.runtime_facts`)로 뽑습니다.
        """
        model_cls = type(self)
        cache = model_cls.__dict__.get("_uju_runtime_facts_cache")
        if cache is None:
            cache = model_cls._uju_runtime_facts_cache = {}
        raw = model_cls._uju_runtime_facts
        key = _STAMPED_FACTS if raw is not None else self.product
        facts = cache.get(key)
        if facts is None:
            if raw is None:
                from .analysis.facts import runtime_facts

                raw = runtime_facts(self._get_static_analyzer())
            facts = cache[key] = _CacheFacts.of(raw)
        return facts

    def _clear_caches(self, scope: str) -> None:
        """바뀐 실행 입력에 딸린 사용자 정의 속성 캐시를 지웁니다.

        ``scope`` 는 바뀐 입력입니다.

        - ``"policy"``: 계약(`policy_id`, 계약 표, 계약 파일). 나르기를 선언한 이름은 키가 같으면 남깁니다(`uju.carry`).
        - ``"scenario_id"``: 시나리오 번호.
        - ``"table_lookup"``: 표 폴더(`table_dirs`). 표를 읽는 속성과 그것에 의존하는 속성입니다.
        - ``"all"``: 사용자 정의 속성 전부.

        지울 이름은 분석기가 의존을 따라 전파해 둔 표시(`is_policy_dependent` 등)에서 옵니다. 여기서 의존 그래프를 다시
        걸으면 약한 의존(`self.X(0)`)을 빠뜨려 앞 값이 남을 수 있습니다.
        """
        if self._is_initializing:
            return
        self._input_generation += 1
        names = self._runtime_facts().dependents[scope]
        if scope == "policy" and self._carry_across_policies:
            names = names - self._policy_carry.carried_names(self, names)
        self._clear_user_attribute_caches(names)

    def _clear_user_attribute_caches(self, names: AbstractSet[str]) -> None:
        """``names`` 의 속성 캐시를 지웁니다.

        프로퍼티는 인스턴스 `__dict__[name]` 을 지우고, 시간 메서드는 `_cache_{name}` 사전을 비웁니다. 새 사전으로
        바꾸면 안 됩니다. `TimeMethodCache` 가 `_bound_{name}` 에 저장한 메서드의 클로저가 옛 사전을 계속 읽어 앞 계약의
        값이 남습니다.
        """
        state = self.__dict__
        facts = self._runtime_facts()
        # 계약마다 부르므로 이름 집합과 인스턴스 `__dict__` 가운데 작은 쪽을 돕니다. 배치에서는 캐시가 거의 비어 있어
        # `__dict__` 가 훨씬 작습니다.
        if len(state) < len(names):
            names = {key.removeprefix("_cache_") for key in state} & names
        for name in names:
            if name in facts.properties:
                state.pop(name, None)
            elif name in facts.time_methods:
                state.get(f"_cache_{name}", {}).clear()

    def _set_run_value(self, name: str, value: Any) -> None:
        """실행 값 하나(인스턴스 상태 ``_<name>``)를 검사를 마친 값으로 바꿉니다. 같은 값이면 아무것도 하지 않습니다.

        값이 달라지면 사용자 속성 캐시를 전부 지우고 나르기 키도 버립니다. 그 값을 읽는 속성만 골라 지우지 않는 것은,
        프레임워크 메서드 안에서 읽는 값(`global_value` 의 `run_id`)까지 의존으로 세야 하기 때문입니다. 배치에서는
        run_id 마다 한 번 바뀌고 보드에서는 사용자가 바꿀 때뿐이라 전부 지워도 비용이 작습니다.
        """
        slot = f"_{name}"
        if getattr(self, slot) == value:
            return
        setattr(self, slot, value)
        self._policy_carry.forget_keys()
        self._clear_caches("all")

    def _carry_columns(self, name: str) -> tuple[str, ...]:
        """`name` 의 값을 다음 계약으로 나를 때 키가 되는 계약 표의 컬럼입니다. 나르지 않으면 비어 있습니다."""
        return self._policy_carry.columns(self, name)

    def compute(
        self,
        variables: str | list[str] | None = None,
        *,
        profile: bool = False,
        profile_path: str | Path | None = None,
    ) -> np.recarray:
        """Computes the definitions of the model and returns them as a recarray.

        - Properties are computed first, in dependency order.
        - A time method (`self, t`) gets a time axis of length `projection_months`.
          - Scalar result: `(projection_months,)`
          - Array result: `(projection_months, *value.shape)`
        - With `variables`, only those variables and what they depend on are computed.
        - A text definition (`-> str`) is stored as text (an object field), and a cell that was not computed is an
          empty string. A text field of a Record is a fixed-width field of that Record.

        Args:
            variables: Names of the variables to compute (a string or a list), like `--vars` of the CLI.
                `None` computes every definition.
            profile: If true, measures the time of the preparation and of each property and time method.
            profile_path: Path of the profiling CSV file. Giving it also turns `profile` on. `None` saves under
                a default file name that does not overwrite an earlier file.

        Returns:
            A 0-dimensional numpy recarray (one record). Read a field as `output.x`.
        """
        # 분석기를 들이는 모듈이라 호출할 때 import 합니다.
        from .compute import ComputeSession

        return ComputeSession(self).compute(variables, profile=profile, profile_path=profile_path)

    @property
    def product(self) -> Any:
        """The product of the current policy. `@case` selects definitions by this value.

        The policy file decides it: when the policy file changes, the file stem is looked up in
        `uju_spec.product_files`. If the model has no `product_files`, or there is no policy file, it is the
        product the runner built for. It is `None` for a model without products and for an instance whose
        product is not set.
        """
        # C 엔진도 이 값으로 상품의 프로그램을 고릅니다.
        if self._policy_product is not None:
            return self._policy_product
        return type(self)._uju_build_product

    @product.setter
    def product(self, value: Any) -> None:
        """상품을 직접 정합니다. 계약 파일 없이 한 상품으로 계산할 때(테스트, 진단) 씁니다.

        이름(`"ul"`)이나 선언한 상품 값을 받고(`uju.spec.resolve_product`), `None` 이면 직접 정한 상품을 지웁니다.
        다음에 계약 파일을 바꾸면 그 파일의 상품이 이 값을 대신합니다.
        """
        if value is not None and value not in model_spec(type(self)).products:
            value = resolve_product(type(self), str(value))
        self._set_run_value("policy_product", value)

    @property
    def global_table_name(self) -> str | None:
        """The name of the table `global_value` reads, or `None` when it is not set (it then reads `run_settings`)."""
        return self._global_table_name

    @global_table_name.setter
    def global_table_name(self, value: str | Path | None) -> None:
        if value is not None:
            value = table_name(value)
            if value is None:
                raise ValueError("global_table_name accepts only a table name, not a folder or an absolute path.")
        self._set_run_value("global_table_name", value)

    def _get_policies(self) -> NDArray[np.void] | None:
        """계약 표 전체를 반환합니다. 계약 파일이 있는데 아직 읽지 않았으면 여기서 읽습니다."""
        if self._policies is None and self._policy_filepath is not None:
            self._policies = read_policy_table(self._policy_filepath, self._table_dirs)
            self._keep_policy_id_in_range()
        return self._policies

    def _set_policies(self, value: NDArray[np.void] | None) -> None:
        """계약 표를 계약 파일 없이 직접 대입합니다. 테스트가 씁니다."""
        if value is self._policies:
            return
        self._policies = value
        self._keep_policy_id_in_range()
        self._clear_caches("policy")

    def _keep_policy_id_in_range(self) -> None:
        """`policy_id` 가 지금 계약 표를 벗어나면 0 으로 되돌립니다."""
        if self._policies is None or self._policy_id >= len(self._policies):
            self._policy_id = 0

    @property
    def policy(self) -> np.void:
        """The row of the current policy in the loaded policy file."""
        policies = self._get_policies()
        if policies is None:
            raise ValueError(
                "The policy table is not loaded. Pass a policy file with policy_filepath in the constructor."
            )
        return policies[self._policy_id]

    def policy_field(self, name: str, *, default: Any = RAISE) -> Any:
        """Returns one field of the current policy.

        If the policy file has no such field, returns `default`; without a default it stops with `KeyError`.

        Two reads have no default: a read without `default=`, and `default=float('nan')`. NaN marks "no
        default", so a policy that actually reads a missing field this way stops with a `KeyError` naming the
        field and is left as failed. A read inside a branch stops only the policies that take that branch.
        `default=None` is an ordinary default.

        Text values are returned folded to upper case, so that they compare equal to table keys. Field names
        are case-insensitive, and `NAME(i)` is an element of the array field `NAME` the loader grouped.

        Numeric fields (bool, integer, float) are returned as float64. A bool field is 0.0 or 1.0, and narrow
        integers such as int8 do not wrap. Read an integer through a property annotated `-> int`.

        An attribute that makes this call depends on the policy: its cached value is dropped when the policy
        changes. A field missing from the policy file is reported as a `[warning]` by the check before a run,
        and the run continues.
        """
        return policy_value(self.policy, name, default)

    def _get_policy_filepath(self) -> Path | None:
        """계약 파일 경로입니다. 없으면 `None` 입니다."""
        return self._policy_filepath

    def _set_policy_filepath(self, value: str | Path | None) -> None:
        """계약 파일을 바꿉니다. 같은 경로면 아무것도 하지 않습니다.

        실행기는 파일마다 이 메서드를 부르고 `policy_id` 를 0 부터 다시 돕니다. 앞 파일도 0 에서 끝났으면 `policy_id` 는
        값이 같아 캐시를 지우지 않으므로, 계약에 딸린 캐시는 여기서 지웁니다. 생성 중에는 파일을 읽지 않고 계약 표를
        처음 쓸 때 읽습니다.

        모델이 `uju_spec.product_files` 를 적었으면 파일의 상품도 정합니다(`product`). 사전에 없는 파일 이름은
        `ValueError` 입니다.
        """
        new_path = None if value is None else Path(value)
        if new_path == self._policy_filepath:
            return
        file_product = None if new_path is None else product_of_file(type(self), new_path)
        if file_product is not None:
            self._set_run_value("policy_product", file_product)
        self._policy_filepath = new_path
        self._policies = None
        # 키에는 계약 필드만 있어, 파일에 딸린 값(`policy_file_stem`)을 읽는 속성은 파일이 바뀌어도 키가 같을 수
        # 있습니다. 그래서 나르기는 파일 안에서만 합니다.
        self._policy_carry.forget_keys()
        if not self._is_initializing:
            self._get_policies()
            self._keep_policy_id_in_range()
        self._clear_caches("policy")

    @property
    def policy_file_stem(self) -> str:
        """The name of the current policy file: its stem without the extension, folded to upper case.

        It equals the key of `uju_spec.product_files`. A model reads it when several files are computed as the
        same product and each file needs its own value, for example as a table lookup key. An attribute that
        reads it depends on the policy, so it is computed again when the policy file changes. Without a policy
        file it stops with `ValueError`.
        """
        # C 엔진은 이 문자 값을 호스트에서 받습니다(`uju.compiler.hostforms`).
        if self._policy_filepath is None:
            raise ValueError(
                "There is no policy file, so policy_file_stem cannot be decided. Pass a policy file with "
                "policy_filepath in the constructor."
            )
        return file_product_key(self._policy_filepath)

    @property
    def policy_id(self) -> int:
        """The 0-based row number of the current policy in the policy file."""
        return self._policy_id

    @policy_id.setter
    def policy_id(self, value: int) -> None:
        if not _is_integer(value):
            raise ValueError("policy_id must be an integer.")
        if value == self._policy_id:
            return
        self._policy_id = value
        self._clear_caches("policy")

    @property
    def projection_months(self) -> int | None:
        """How many months to project from the valuation date, or `None` when it is not set."""
        return self._projection_months

    @projection_months.setter
    def projection_months(self, value: int | None) -> None:
        if value is not None and not _is_integer(value, low=1):
            raise ValueError("projection_months must be a positive integer.")
        self._set_run_value("projection_months", value)

    @property
    def run_id(self) -> int | None:
        """The number of the current run, or `None` when it is not set."""
        return self._run_id

    @run_id.setter
    def run_id(self, value: int | None) -> None:
        if value is not None and not _is_integer(value):
            raise ValueError("run_id must be an integer.")
        self._set_run_value("run_id", value)

    @property
    def run_params(self) -> dict[str, ParamValue]:
        """The parameters of this run: a copy of name to value from `[run.params]`."""
        return dict(self._run_params)

    @run_params.setter
    def run_params(self, values: Mapping[str, object] | None) -> None:
        # 이름과 자료형만 검사합니다. 모델이 읽는 매개변수인지는 `uju.params.resolve_params` 가 검사합니다.
        self._set_run_value("run_params", _params.validate_values(values))

    def run_param(self, name: str, default: ParamValue) -> ParamValue:
        """Returns one run parameter: the value in `[run.params]` if it is there, otherwise `default`.

        The call is also the declaration, so write the name and the default as literals. `uju check` and
        `uju run` compare the names in the settings with the declared ones. The type of the default is the type
        of the value: an integer declaration refuses a float, and a float declaration takes an integer as a
        float.

            @property
            def year_end_month(self) -> int:
                return self.run_param("year_end_month", 12)
        """
        # 분석기가 소스에서 선언을 모으고(`ModelAnalyzer.param_defaults`) 빌드가 `PARAMS_DEFAULTS` 로 기록합니다. 값
        # 검사는 `uju.params` 입니다.
        default = _params.validate_default(name, default)
        value = self._run_params.get(name)
        if value is None:
            return default
        return _params.coerce(name, value, default)

    @property
    def scenario_id(self) -> int:
        """The number of the current scenario."""
        return self._scenario_id

    @scenario_id.setter
    def scenario_id(self, value: int) -> None:
        if not _is_integer(value):
            raise ValueError("scenario_id must be an integer.")
        if value == self._scenario_id:
            return
        self._scenario_id = value
        self._clear_caches("scenario_id")

    def _get_table_pool(self) -> TablePool:
        """표를 담아 두는 풀(`uju.tables.pool.TablePool`)을 반환합니다. 폴더가 바뀌면 다시 만듭니다."""
        dirs = self._table_dirs or [Path(".")]
        cached = self._table_pool
        if cached is not None and cached[0] == dirs:
            return cached[1]
        pool = TablePool(dirs, self._string_pool)
        self._table_pool = (list(dirs), pool)
        return pool

    def _get_flat_tables(self) -> FlatTables:
        """표 전부를 이어 붙인 풀을 반환합니다. 처음 부를 때 만들거나 캐시에서 엽니다(`uju.tables.poolcache`).

        격자 참조(`uju.tablemethods`)가 읽을 표의 이름은 계약이나 앞선 조회에서 나오므로 미리 고를 수 없습니다.
        """
        pool = self._get_table_pool()
        if self._flat_tables is None or self._flat_tables[0] is not pool:
            self._flat_tables = pool, open_flat_tables(pool, self._table_digest)
        return self._flat_tables[1]

    def _get_grid_tables(self, name: str | None = None) -> FlatTables:
        """격자 참조(`grid_ref`, `grid_cell`)가 읽는 풀을 반환합니다. `name` 을 주면 그 표가 풀에 들어 있습니다.

        `uju run` 은 모델 인스턴스를 만들자마자 표 전부의 풀을 엽니다(:meth:`_get_flat_tables`). C 엔진이 그 풀의
        위치로 읽으므로 그 풀을 씁니다. 파이썬 경로(ujuboard, `uju inspect policy`)는 격자 참조가 찾은 표만 담는 풀을
        씁니다. 계약 하나가 격자로 읽는 표는 몇 개뿐이라 표 폴더 전부를 읽지 않습니다.

        두 풀은 같은 표의 위치가 다릅니다. 앞서 만든 참조가 제 풀을 가리키도록, 표 풀이 그대로인 동안은 먼저 연 풀을
        계속 씁니다.
        """
        pool = self._get_table_pool()
        grid = self._grid_tables
        if grid is None or grid.pool is not pool:
            if self._flat_tables is not None and self._flat_tables[0] is pool:
                return self._flat_tables[1]
            grid = self._grid_tables = GridTables(pool)
        return grid.current() if name is None else grid.tables_for(name)

    @property
    def table_dirs(self) -> list[Path]:
        """The folders tables are read from, in search order."""
        return list(self._table_dirs)

    @table_dirs.setter
    def table_dirs(self, value: str | Path | list[str | Path] | None) -> None:
        if value is None:
            value = []
        elif isinstance(value, (str, Path)):
            value = [value]
        new_dirs = [Path(folder) for folder in value]
        if new_dirs == self._table_dirs:
            return
        self._table_dirs = new_dirs
        self._table_digest = None
        self._clear_caches("table_lookup")

    @property
    def valuation_month(self) -> int | None:
        """The month of the valuation date (1 to 12), or `None` when it is not set."""
        return self._valuation_month

    @valuation_month.setter
    def valuation_month(self, value: int | None) -> None:
        if value is not None and not _is_integer(value, low=1, high=12):
            raise ValueError("valuation_month must be an integer from 1 to 12.")
        self._set_run_value("valuation_month", value)

    @property
    def valuation_year(self) -> int | None:
        """The year of the valuation date, or `None` when it is not set."""
        return self._valuation_year

    @valuation_year.setter
    def valuation_year(self, value: int | None) -> None:
        if value is not None and not _is_integer(value, low=1):
            raise ValueError("valuation_year must be a positive integer.")
        self._set_run_value("valuation_year", value)


def _static_analyzers(model_cls: type) -> dict:
    """모델 클래스의 정적 분석기 캐시(상품 → 분석기)입니다."""
    # `getattr` 로 읽으면 부모 클래스의 캐시를 물려받아 서로 다른 모델이 한 캐시를 씁니다.
    cache = model_cls.__dict__.get("_uju_static_analyzers")
    if cache is None:
        cache = model_cls._uju_static_analyzers = {}
    return cache


def use_static_analyzers(model_cls: type, build: Callable[[Any], Any]) -> None:
    """모델 클래스가 상품의 정적 분석기를 기본 분석기 대신 `build(상품)` 으로 만들게 합니다.

    정적 분석기는 계산(`Uju.compute`)뿐 아니라 계약 파일이 정해져 캐시를 지울 때도 만듭니다(`_runtime_facts`). 그래서
    인스턴스를 만들기 전에 부릅니다. ujuboard 가 앞선 분석을 다시 쓰는 그래프 뷰로 만들 때 씁니다(`uju.analysis.reuse`).
    """
    model_cls._uju_static_analyzer_builder = build


def framework_classes() -> tuple[type, ...]:
    """모델이 상속하는 프레임워크 클래스(`Uju` 와 표 기반 `_TableReader`)를 MRO 순서로 반환합니다."""
    return tuple(klass for klass in Uju.__mro__ if is_framework_class(klass))


def reserved_model_names() -> ReservedModelNames:
    """`Uju` 를 상속한 모델이 쓸 수 없는 이름을 반환합니다(`uju.frameworknames.reserved_names`).

    클래스를 만들 때의 검사(`uju.frameworknames.validate_framework_names`)와 같은 규칙입니다. 모델 코드를 생성하는
    도구가 클래스를 만들기 전에 이름을 검사할 수 있게 공개합니다.
    """
    return reserved_names(framework_classes())
