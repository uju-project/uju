"""실행 매개변수입니다. 결산월처럼 실행마다 정하는 수나 문자열을 모델이 읽습니다.

모델은 이름과 기본값을 적습니다. 값의 자료형은 기본값의 자료형입니다.

    @property
    def year_end_month(self) -> int:
        return self.run_param("year_end_month", 12)

이번 실행의 값은 작업 폴더 `uju.toml` 의 `[run.params]` 에 적습니다. 실행기가 모델 생성자의 `run_params` 로 넘기고
`shard.json` 에 적으며, `uju merge` 는 값이 다른 샤드를 합치지 않습니다.

이름 있는 축(`uju.axes`)의 폭은 배열의 모양이라 값마다 따로 빌드합니다. 실행 매개변수는 인스턴스의 값이라 한 빌드로 모든
값을 계산합니다.

분석기는 소스에서 매개변수의 이름과 기본값을 읽으므로(:func:`declarations_in`) 둘 다 리터럴로 적어야 합니다.
"""

from __future__ import annotations

import ast
from collections.abc import Mapping

from .valueforms import is_identifier

#: 매개변수의 값이 될 수 있는 자료형입니다. bool 은 안 됩니다.
ParamValue = int | float | str

_KINDS = ((int, "integer"), (float, "float"), (str, "string"))

#: 모델이 매개변수를 읽는 메서드의 이름입니다.
METHOD_NAME = "run_param"


def kind_of(value: object) -> str | None:
    """값의 자료형을 메시지에 적는 이름입니다. 매개변수의 값이 될 수 없으면 `None` 입니다."""
    if isinstance(value, bool):
        return None
    return next((name for kind, name in _KINDS if isinstance(value, kind)), None)


def _validate_name(name: object) -> str:
    if not is_identifier(name):
        raise ValueError(f"A run parameter name must be a Python identifier: {name!r}")
    return name


def validate_default(name: str, default: object) -> ParamValue:
    """모델이 적은 기본값을 검사합니다."""
    if kind_of(default) is None:
        raise ValueError(f"The default of run parameter {name} must be one integer, float or string: {default!r}")
    return default  # type: ignore[return-value]


def coerce(name: str, value: object, default: ParamValue) -> ParamValue:
    """실행이 준 값을 기본값의 자료형으로 바꿉니다. 자료형이 다르면 `ValueError` 입니다.

    기본값이 실수이면 정수도 받습니다. 기본값이 정수이면 실수는 받지 않습니다. `int()` 로 바꾸면 `12.5` 를 오류 없이 12
    로 계산하기 때문입니다.
    """
    expected = kind_of(default)
    given = kind_of(value)
    if given is None:
        raise ValueError(f"The value of run parameter {name} must be one integer, float or string: {value!r}")
    if expected == "float" and given == "integer":
        return float(value)  # type: ignore[arg-type]
    if given != expected:
        raise ValueError(
            f"Run parameter {name} takes {expected} values, but {given} {value!r} was given (model declares "
            f"{default!r})"
        )
    return value  # type: ignore[return-value]


def validate_values(values: Mapping[str, object] | None) -> dict[str, ParamValue]:
    """실행이 준 이름과 값을 검사합니다. 모델이 읽는 매개변수인지는 :func:`resolve_params` 가 검사합니다."""
    cleaned: dict[str, ParamValue] = {}
    for name, value in dict(values or {}).items():
        _validate_name(name)
        if kind_of(value) is None:
            raise ValueError(f"The value of run parameter {name} must be one integer, float or string: {value!r}")
        cleaned[name] = value  # type: ignore[assignment]
    return cleaned


def resolve_params(values: Mapping[str, object] | None, defaults: Mapping[str, ParamValue]) -> dict[str, ParamValue]:
    """모델의 기본값에 실행 입력의 `params` 를 덮어쓴, 이번 실행의 값입니다.

    모델이 읽지 않는 이름이거나 기본값과 자료형이 다르면 `ValueError` 입니다.
    """
    resolved: dict[str, ParamValue] = dict(defaults)
    for name, raw in dict(values or {}).items():
        _validate_name(name)
        if name not in defaults:
            known = ", ".join(sorted(defaults)) or "(none)"
            raise ValueError(
                f"[run.params] {name}: the model does not declare this run parameter. Declared names: {known}"
            )
        resolved[name] = coerce(name, raw, defaults[name])
    return resolved


def _literal(node: ast.expr) -> ParamValue | None:
    """리터럴의 값입니다. 매개변수의 기본값이 될 수 없으면 `None` 입니다."""
    try:
        value = ast.literal_eval(node)
    except ValueError:
        return None
    return value if kind_of(value) is not None else None


def declarations_in(tree: ast.AST, *, where: str = "") -> dict[str, ParamValue]:
    """소스에서 `self.run_param("이름", 기본값)` 을 찾아 이름마다의 기본값을 반환합니다.

    이름과 기본값이 리터럴이 아니거나, 한 이름에 다른 기본값을 적었으면 `ValueError` 입니다.
    """
    found: dict[str, ParamValue] = {}
    label = f" ({where})" if where else ""
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == METHOD_NAME
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "self"
        ):
            continue
        if len(node.args) != 2 or node.keywords:
            raise ValueError(
                f"A run_param declaration must have two positional arguments, a name and a default{label}: "
                f"{ast.unparse(node)}"
            )
        name_node, default_node = node.args
        if not (isinstance(name_node, ast.Constant) and isinstance(name_node.value, str)):
            raise ValueError(f"The name of run_param must be a string literal{label}: {ast.unparse(node)}")
        name = _validate_name(name_node.value)
        default = _literal(default_node)
        if default is None:
            raise ValueError(
                f"The default of run_param must be an integer, float or string literal{label}: {ast.unparse(node)}"
            )
        merge_declarations(found, {name: default}, where=where)
    return found


def merge_declarations(into: dict[str, ParamValue], found: Mapping[str, ParamValue], *, where: str = "") -> None:
    """`found` 의 기본값을 `into` 에 더합니다. 한 이름의 기본값은 자료형까지 같아야 합니다."""
    label = f" ({where})" if where else ""
    for name, default in found.items():
        seen = into.get(name)
        if seen is not None and (seen != default or type(seen) is not type(default)):
            raise ValueError(f"The default of run parameter {name} is declared twice{label}: {seen!r} and {default!r}")
        into[name] = default
