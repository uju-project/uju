"""계약 필드의 선언입니다. 계약 필드 하나를 읽는 프로퍼티를 클래스 본문의 대입 한 줄로 적습니다.

    class Inputs(Uju):
        issue_age = policy_field(int, default=0, doc="Issue age")
        region_code = policy_field(str, default="", doc="Region code")
        face_amount = policy_field(float, doc="Face amount")
        age_band = policy_field(float, column="age_band_code", default=0)

메타클래스는 선언을 `self.policy_field(…)` 를 읽는 프로퍼티로 바꿉니다(:func:`declared_property`). IR 과 분석기는 그
프로퍼티를 손으로 쓴 정의와 똑같이 읽습니다.

| 종류 | 값 |
| :--- | :--- |
| `float` | 수(float64) |
| `int` | 정수. 소수이면 계약이 실패합니다(`uju.exact_int`) |
| `bool` | 0 이 아니면 참 |
| `str` | 대문자로 바꾼 문자열 |

기본값을 적지 않은 필드가 계약 파일에 없으면, 그 필드를 읽는 계약이 실패합니다. 파일의 빈 값(null, NaN)은 없는 필드가
아닙니다. 종류와 관계없이 0 이나 빈 문자열로 읽고 기본값을 쓰지 않습니다(`uju.policyfields`). 값이 하나도 없고 파일에
자료형도 없는 컬럼은 수의 종류(`float`, `int`, `bool`)가 0 으로, `str` 이 빈 문자열로 읽습니다.

필드 이름을 실행 중에 만드는 읽기와 상품마다 다른 정의(`@case`)는 선언으로 적을 수 없습니다. 프로퍼티의 본문에서
`self.policy_field(…)` 를 부릅니다.
"""

from __future__ import annotations

import builtins
import linecache
import math
import ntpath
import sys
from typing import Any, NamedTuple

#: 선언할 수 있는 값의 종류와, 그 종류의 기본값이 될 수 있는 자료형입니다.
_DEFAULT_TYPES: dict[type, tuple[type, ...]] = {float: (int, float), int: (int,), bool: (bool,), str: (str,)}

#: 기본값을 적지 않은 선언의 표시입니다.
NO_DEFAULT = object()


class PolicyField(NamedTuple):
    """계약 필드 하나의 선언입니다. 메타클래스가 프로퍼티로 바꾸므로 클래스에는 남지 않습니다."""

    kind: type
    column: str | None
    default: Any
    doc: str
    #: 선언한 위치(`파일 이름:줄`)입니다. 프로퍼티 소스의 이름에 넣어 오류의 위치를 알 수 있게 합니다. 생성 소스가
    #: 컴퓨터마다 달라지지 않도록 폴더는 적지 않습니다.
    origin: str


def policy_field(kind: type, *, column: str | None = None, default: Any = NO_DEFAULT, doc: str = "") -> PolicyField:
    """Declares one policy field: `x = policy_field(float, default=0)` is a property that reads the policy field `x`.

    With `column`, it reads the field of that name. Without `default`, a policy that reads the field fails
    when the field is missing. `doc` is the description (docstring) of the property.

    Raises:
        TypeError: If the kind is not one of `float`, `int`, `bool` and `str`, or the default does not match
            the kind.
    """
    if kind not in _DEFAULT_TYPES:
        raise TypeError(f"The kind of policy_field is one of float, int, bool and str: {kind!r}")
    if column is not None and (not isinstance(column, str) or not column):
        raise TypeError(f"The column of policy_field is a non-empty field name: {column!r}")
    if default is not NO_DEFAULT and not _fits(kind, default):
        raise TypeError(
            f"The default of policy_field({kind.__name__}) does not match the kind: {default!r}. For a field without a "
            "default, omit default"
        )
    if not isinstance(doc, str):
        raise TypeError(f"The doc of policy_field is a string: {doc!r}")
    caller = sys._getframe(1)
    return PolicyField(kind, column, default, doc, f"{ntpath.basename(caller.f_code.co_filename)}:{caller.f_lineno}")


def _fits(kind: type, default: Any) -> bool:
    """기본값의 자료형이 종류에 맞는지입니다. 하위 클래스의 값과 무한대, NaN 은 소스에 적을 수 없어 받지 않습니다."""
    return type(default) in _DEFAULT_TYPES[kind] and (kind is not float or math.isfinite(default))


def declared_property(name: str, field: PolicyField, module: str, class_name: str) -> property:
    """선언을 `self.policy_field(…)` 를 읽는 프로퍼티로 바꿉니다.

    프로퍼티의 소스를 만들어 `linecache` 에 넣습니다. IR(`uju.ir.parse`)과 분석기가 손으로 쓴 정의처럼 그 소스를
    읽습니다.
    """
    source = _property_source(name, field)
    filename = f"<policy_field {class_name}.{name} {field.origin}>"
    linecache.cache[filename] = (len(source), None, source.splitlines(keepends=True), filename)

    from .idioms import exact_int

    namespace: dict[str, Any] = {"__name__": module, "__builtins__": builtins, "exact_int": exact_int}
    exec(compile(source, filename, "exec"), namespace)  # noqa: S102 - 이 모듈이 만든 소스입니다.
    function = namespace[name]
    function.__qualname__ = f"{class_name}.{name}"
    return property(function)


def _property_source(name: str, field: PolicyField) -> str:
    if field.default is not NO_DEFAULT:
        default = f", default={field.default!r}"
    elif field.kind in (float, int, bool):
        # 분석기는 기본값의 자료형으로 필드가 수인지 압니다. NaN 은 `uju.policyfields.policy_value` 가 「기본값
        # 없음」으로 읽고, 수의 기본값이므로 파일에 자료형이 없는 컬럼을 0 으로 읽습니다. 기본값 없이 읽으면 그
        # 컬럼은 빈 문자이고 `!= 0` 이 참입니다.
        default = ", default=float('nan')"
    else:
        default = ""
    read = f"self.policy_field({field.column or name!r}{default})"
    if field.kind is int:
        read = f"exact_int({read})"
    elif field.kind is bool:
        read = f"({read} != 0)"
    lines = [f"def {name}(self) -> {field.kind.__name__}:", f"    return {read}"]
    if field.doc:
        lines.insert(1, f"    {field.doc!r}")
    return "\n".join(lines) + "\n"
