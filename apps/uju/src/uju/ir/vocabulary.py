"""정의의 본문이 부를 수 있는 이름과 그 뜻입니다.

파서(:mod:`uju.ir.parse`)는 여기에 없는 호출을 받지 않습니다. 의존 그래프(:mod:`uju.ir.graph`)는 무엇이 바뀌면 값이
달라지는지(`varies_by`)를, 타입 추론(:mod:`uju.ir.infer`)은 값의 종류(`kind`)를 읽습니다. 모델이 쓰는 이름만 넣습니다.
"""

from __future__ import annotations

import dataclasses

#: 계약이나 시나리오가 바뀌면 달라지는 값입니다.
POLICY = "policy"
SCENARIO = "scenario"


@dataclasses.dataclass(frozen=True)
class InputMethod:
    """`self.<메서드>(…)` 로 부르는 입력 읽기 하나입니다."""

    #: 값의 종류입니다. `float`, `str`, `int`, `lanes`(시나리오마다의 실수), `none`(첫 인자에 적음), `default`(기본값과
    #: 같은 종류) 중 하나입니다.
    kind: str = "float"
    #: 무엇이 바뀌면 값이 달라지는지입니다.
    varies_by: frozenset[str] = frozenset()
    #: 받는 키워드 인자입니다.
    keywords: frozenset[str] = frozenset({"default"})


#: `Uju` 의 공개 메서드 가운데 입력을 읽는 것입니다.
INPUT_METHODS: dict[str, InputMethod] = {
    "table_lookup": InputMethod(),
    "table_lookup_text": InputMethod("str"),
    "table_cell": InputMethod(),
    "table_cell_text": InputMethod("str"),
    "table_row_count": InputMethod("int", keywords=frozenset()),
    "table_column_count": InputMethod("int", keywords=frozenset()),
    "policy_field": InputMethod("default", varies_by=frozenset({POLICY})),
    "global_value": InputMethod("default"),
    "grid_cell": InputMethod(),
    "grid_ref": InputMethod("none", keywords=frozenset()),
    "scenario_column": InputMethod("lanes", keywords=frozenset()),
    "scenario_column_date": InputMethod("lanes", keywords=frozenset()),
    "run_param": InputMethod("default", keywords=frozenset()),
}


@dataclasses.dataclass(frozen=True)
class RunScalarSpec:
    """`self.<이름>` 으로 읽는, 실행이 정하는 값 하나입니다."""

    kind: str = "int"
    varies_by: frozenset[str] = frozenset()


RUN_SCALARS: dict[str, RunScalarSpec] = {
    "scenario_id": RunScalarSpec(varies_by=frozenset({SCENARIO})),
    "policy_id": RunScalarSpec(varies_by=frozenset({POLICY})),
    "policy_file_stem": RunScalarSpec("str", varies_by=frozenset({POLICY})),
    "run_id": RunScalarSpec(),
    "valuation_year": RunScalarSpec(),
    "valuation_month": RunScalarSpec(),
    "projection_months": RunScalarSpec(),
}


@dataclasses.dataclass(frozen=True)
class FunctionSpec:
    """`at(…)` 이나 `math.exp(…)` 처럼 부르는 함수 하나입니다."""

    #: 값의 종류입니다. `float`, `int`, `bool`, `str`, `none`, `argument`(첫 인자와 같음), `widest`(인자 중 가장 넓은 수),
    #: `computed`(:mod:`uju.ir.infer` 가 함수마다 정함) 중 하나입니다. 배열을 내는 함수이면 원소의 종류입니다.
    kind: str
    #: 첫 인자인 배열이나 Record 에 값을 적는지입니다. 적는 함수만 문장으로 부를 수 있습니다.
    writes: bool = False
    #: 받는 키워드 인자입니다.
    keywords: frozenset[str] = frozenset()
    #: 원소마다 계산하는지입니다. 인자에 배열이 있으면 값도 배열이고, 모두 수이면 값도 수입니다. 실패하지 않습니다.
    each: bool = False
    #: 배열 전체나 축 하나를 값 하나로 줄이는지입니다. 둘째 인자나 키워드로 축을 받습니다.
    reduces: bool = False


#: 실수를 받아 실수를 내는 `math` 함수마다의 인자 수입니다.
REAL_FUNCTIONS: dict[str, int] = {
    **dict.fromkeys(("sqrt", "fabs", "exp", "expm1", "log", "log1p", "log2", "log10"), 1),
    **dict.fromkeys(("sin", "cos", "tan", "asin", "acos", "atan", "sinh", "cosh", "tanh", "erf", "erfc"), 1),
    **dict.fromkeys(("pow", "fmod", "atan2", "copysign"), 2),
}

_AXIS = frozenset({"axis"})
_DTYPE = frozenset({"dtype"})

#: 배열을 받거나 만드는 numpy 함수입니다. 배열을 받는 함수는 `axis` 같은 설정만 키워드로 받습니다.
_NUMPY_FUNCTIONS: dict[str, FunctionSpec] = {
    # 배열 만들기
    **dict.fromkeys(
        ("zeros", "ones", "full", "zeros_like", "ones_like", "full_like"), FunctionSpec("computed", keywords=_DTYPE)
    ),
    "array": FunctionSpec("computed", keywords=_DTYPE),
    "arange": FunctionSpec("computed"),
    "linspace": FunctionSpec("computed", keywords=frozenset({"num"})),
    **dict.fromkeys(("copy", "transpose", "reshape", "outer"), FunctionSpec("computed")),
    "concatenate": FunctionSpec("computed", keywords=_AXIS),
    # 원소마다의 계산
    **dict.fromkeys(("sqrt", "exp", "expm1", "log", "log1p", "log2", "log10"), FunctionSpec("float", each=True)),
    **dict.fromkeys(("sin", "cos", "tan", "arcsin", "arccos", "arctan", "arctan2"), FunctionSpec("float", each=True)),
    **dict.fromkeys(("sinh", "cosh", "tanh", "rint"), FunctionSpec("float", each=True)),
    **dict.fromkeys(("floor", "ceil", "trunc"), FunctionSpec("argument", each=True)),
    **dict.fromkeys(("abs", "sign", "square"), FunctionSpec("argument", each=True)),
    "round": FunctionSpec("argument", keywords=frozenset({"decimals"}), each=True),
    "power": FunctionSpec("widest"),
    **dict.fromkeys(("minimum", "maximum", "clip"), FunctionSpec("widest", each=True)),
    **dict.fromkeys(("isnan", "isinf", "isfinite"), FunctionSpec("bool", each=True)),
    **dict.fromkeys(("logical_and", "logical_or", "logical_xor", "logical_not"), FunctionSpec("bool", each=True)),
    "where": FunctionSpec("computed"),
    # 축 줄이기
    **dict.fromkeys(("sum", "prod", "min", "max"), FunctionSpec("argument", keywords=_AXIS, reduces=True)),
    "mean": FunctionSpec("float", keywords=_AXIS, reduces=True),
    **dict.fromkeys(("var", "std"), FunctionSpec("float", keywords=frozenset({"axis", "ddof"}), reduces=True)),
    **dict.fromkeys(("any", "all"), FunctionSpec("bool", keywords=_AXIS, reduces=True)),
    **dict.fromkeys(("argmin", "argmax", "count_nonzero"), FunctionSpec("int", keywords=_AXIS, reduces=True)),
    # 누적, 곱, 찾기
    **dict.fromkeys(("cumsum", "cumprod", "diff"), FunctionSpec("computed", keywords=_AXIS)),
    **dict.fromkeys(("dot", "matmul", "polyval"), FunctionSpec("computed")),
    "interp": FunctionSpec("computed", keywords=frozenset({"left", "right"})),
    "searchsorted": FunctionSpec("computed", keywords=frozenset({"side"})),
}

#: `배열.sum()` 처럼 배열의 메서드로도 부를 수 있는 numpy 함수입니다.
ARRAY_METHODS: frozenset[str] = frozenset(
    {
        *("sum", "prod", "mean", "var", "std", "min", "max", "any", "all", "argmin", "argmax"),
        *("cumsum", "cumprod", "copy", "clip", "round", "dot"),
    }
)

#: `sum(value for i in range(…))` 처럼 범위를 돌며 값을 모으는 내장 함수입니다(:class:`uju.ir.nodes.Gather`).
GATHERING_FUNCTIONS: frozenset[str] = frozenset({"sum", "min", "max", "any", "all"})

#: 부를 수 있는 함수입니다. 이름은 `<모듈>.<함수>` 이고 IR 에도 이 이름으로
#: 적습니다(:attr:`uju.ir.nodes.Call.function`). `return_value` 는 호출이 아니라 :class:`uju.ir.nodes.ReturnSlot` 이
#: 되고, `range` 는 `for` 에만 쓸 수 있어 없습니다. `sum` 은 :data:`GATHERING_FUNCTIONS` 에만 있습니다.
FUNCTIONS: dict[str, FunctionSpec] = {
    "uju.at": FunctionSpec("computed"),
    "uju.put": FunctionSpec("none", writes=True),
    "uju.text_at": FunctionSpec("str"),
    "uju.text_array": FunctionSpec("computed"),
    "uju.lane_at": FunctionSpec("computed"),
    "uju.lane_put": FunctionSpec("none", writes=True),
    "uju.carry_into": FunctionSpec("none", writes=True),
    "uju.num_to_text": FunctionSpec("str"),
    "uju.text_to_num": FunctionSpec("float"),
    "uju.text_left": FunctionSpec("str"),
    "uju.text_right": FunctionSpec("str"),
    "uju.text_mid": FunctionSpec("str"),
    "uju.text_length": FunctionSpec("int"),
    "uju.round_half_away": FunctionSpec("float"),
    "uju.round_away": FunctionSpec("float"),
    "uju.round_toward_zero": FunctionSpec("float"),
    "uju.exact_int": FunctionSpec("int"),
    "uju.stats.random_uniform": FunctionSpec("float"),
    "builtins.int": FunctionSpec("int"),
    "builtins.float": FunctionSpec("float"),
    "builtins.min": FunctionSpec("widest"),
    "builtins.max": FunctionSpec("widest"),
    "builtins.abs": FunctionSpec("argument"),
    "builtins.len": FunctionSpec("int"),
    **{f"math.{name}": FunctionSpec("float") for name in REAL_FUNCTIONS},
    **dict.fromkeys(("math.floor", "math.ceil", "math.trunc"), FunctionSpec("int")),
    **dict.fromkeys(("math.isnan", "math.isinf", "math.isfinite"), FunctionSpec("bool")),
    "calendar.monthrange": FunctionSpec("computed"),
    **{f"numpy.{name}": spec for name, spec in _NUMPY_FUNCTIONS.items()},
}

#: 모델의 문법으로 쓴 uju 의 모듈입니다. 정의가 이 모듈의 함수를 부르면 모델의 함수처럼 함께 컴파일합니다. 이름이
#: :data:`FUNCTIONS` 에도 있는 함수는 C 런타임에 구현이 따로 있습니다.
LIBRARY_MODULES: frozenset[str] = frozenset({"uju.dates", "uju.finance", "uju.life", "uju.linalg", "uju.stats"})

#: 정의가 부르지 못하는 모듈마다, 대신 쓸 :data:`LIBRARY_MODULES` 의 모듈입니다. 거절하는 메시지에 적습니다.
LIBRARY_FOR: dict[str, str] = {
    "datetime": "uju.dates",
    "numpy.linalg": "uju.linalg",
    "numpy.random": "uju.stats",
    "random": "uju.stats",
    "statistics": "uju.stats",
}

#: `with` 에 쓸 수 있는 함수입니다.
CONTEXT_FUNCTIONS: frozenset[str] = frozenset({"numpy.errstate"})

#: `except` 로 받을 수 있는 예외입니다. 표와 계약 필드 읽기가 내는 예외들입니다.
CATCHABLE_ERRORS: frozenset[type] = frozenset({ValueError, KeyError, IndexError, FileNotFoundError})

#: `raise` 로 낼 수 있는 예외입니다.
RAISABLE_ERRORS: frozenset[type] = frozenset({RuntimeError, NotImplementedError})
