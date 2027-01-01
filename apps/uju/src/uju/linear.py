"""시점 식의 값을 `기울기 × t + [하한, 상한]` 으로 어림하는 산술입니다."""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Callable, Sequence
from fractions import Fraction
from typing import NamedTuple

#: 구간의 끝입니다. 유한한 값은 `Fraction` 입니다. 그래야 `12 * (t / 12)` 의 기울기가 정확히 1 입니다. 끝이 없으면
#: 무한대입니다.
Bound = Fraction | float


class TimeRange(NamedTuple):
    """식을 계산하는 위치에서 `t` 가 가질 수 있는 값의 범위입니다."""

    low: Bound = Fraction(0)
    high: Bound = math.inf


@dataclasses.dataclass(frozen=True)
class Linear:
    """`slope × t + d` 인 값입니다. `d` 는 `low` 이상 `high` 이하입니다."""

    slope: Fraction
    low: Bound
    high: Bound
    #: 언제나 정수인지입니다. 구간을 모르는 값도 정수인 것은 알 수 있습니다.
    integral: bool = False

    @classmethod
    def constant(cls, value: float) -> Linear:
        return cls(Fraction(0), Fraction(value), Fraction(value), integral=isinstance(value, int))

    @property
    def fixed(self) -> Fraction | None:
        """`t` 와 무관하게 하나로 정해진 값입니다. 정해지지 않으면 `None` 입니다."""
        known = self.slope == 0 and self.low == self.high and math.isfinite(self.low)
        return Fraction(self.low) if known else None

    def __add__(self, other: Linear) -> Linear:
        return Linear(
            self.slope + other.slope, self.low + other.low, self.high + other.high, self.integral and other.integral
        )

    def __neg__(self) -> Linear:
        return Linear(-self.slope, -self.high, -self.low, self.integral)

    def __mul__(self, factor: Fraction) -> Linear:
        """상수를 곱합니다. 상수가 정수인지는 `Fraction` 으로 알 수 없으므로 결과가 정수인지는 부르는 쪽이 정합니다."""
        if factor < 0:
            return -self * -factor
        if factor == 0:
            return Linear.constant(0)
        return Linear(self.slope * factor, self.low * factor, self.high * factor)

    def widened(self, below: Bound, above: Bound) -> Linear:
        return dataclasses.replace(self, low=self.low - below, high=self.high + above)

    def from_t(self, times: TimeRange) -> tuple[Bound, Bound]:
        """`값 - t` 의 최솟값과 최댓값입니다."""
        slope = self.slope - 1
        if slope == 0:
            return self.low, self.high
        ends = (slope * times.low, slope * times.high)
        return self.low + min(ends), self.high + max(ends)

    def least(self, times: TimeRange) -> Bound:
        """값의 최솟값입니다."""
        return self.low if self.slope == 0 else self.low + min(self.slope * times.low, self.slope * times.high)

    def along_t(self, times: TimeRange) -> Linear:
        """기울기가 1 이 되게 나눕니다. 기울기가 다른 값끼리 비교할 때 씁니다."""
        return Linear(Fraction(1), *self.from_t(times), self.integral)


UNKNOWN = Linear(Fraction(0), -math.inf, math.inf)
#: `t` 자신입니다.
TIME = Linear(Fraction(1), Fraction(0), Fraction(0), integral=True)

#: 정수끼리 계산하면 결과도 정수인 연산입니다.
_INTEGRAL_OPERATORS = frozenset({"+", "-", "*", "//", "%"})


def calculated(operator: str | None, left: Linear, right: Linear) -> Linear:
    """`left <operator> right` 의 값입니다. ``operator`` 는 `"+"` 같은 연산 기호이고, 모르는 연산이면 `None` 입니다."""
    integral = operator in _INTEGRAL_OPERATORS and left.integral and right.integral
    return dataclasses.replace(_calculated_span(operator, left, right), integral=integral)


def _calculated_span(operator: str | None, left: Linear, right: Linear) -> Linear:
    match operator:
        case "+":
            return left + right
        case "-":
            return left + -right
        case "*":
            if right.fixed is not None:
                return left * right.fixed
            return right * left.fixed if left.fixed is not None else UNKNOWN
    divisor = right.fixed
    if divisor is None or divisor <= 0:
        return UNKNOWN
    whole = left.integral and divisor.denominator == 1
    match operator:
        case "/":
            return left * (1 / divisor)
        case "//":
            # 정수를 정수 k 로 나누면 버리는 값이 (k - 1) / k 이하이고, 그 밖에는 1 보다 작습니다.
            return (left * (1 / divisor)).widened((divisor - 1) / divisor if whole else Fraction(1), 0)
        case "%":
            return Linear(Fraction(0), Fraction(0), divisor - 1 if whole else divisor)
    return UNKNOWN


def between(first: Linear, last: Linear, times: TimeRange) -> Linear:
    """`first` 이상 `last` 이하인 정수입니다. `range(…)` 를 도는 변수가 그렇습니다."""
    return Linear(Fraction(1), first.from_t(times)[0], last.from_t(times)[1], integral=True)


def truncated(value: Linear) -> Linear:
    """`int(…)` 의 값입니다. 0 쪽으로 자르므로 원래 값과의 차이가 1 보다 작습니다."""
    return value if value.integral else dataclasses.replace(value.widened(1, 1), integral=True)


def _with_common_slope(values: Sequence[Linear], times: TimeRange) -> Sequence[Linear]:
    if len({value.slope for value in values}) == 1:
        return values
    return [value.along_t(times) for value in values]


def any_of(values: Sequence[Linear], times: TimeRange) -> Linear:
    """`values` 가운데 어느 하나인 값입니다. 조건식의 결과와, 여러 번 대입한 지역 변수가 그렇습니다."""
    values = _with_common_slope(values, times)
    return Linear(
        values[0].slope,
        min(value.low for value in values),
        max(value.high for value in values),
        all(value.integral for value in values),
    )


def extreme_of(pick: Callable[..., Bound], values: Sequence[Linear], times: TimeRange) -> Linear:
    """`min(…)` 이나 `max(…)` 의 값입니다. `pick` 은 그 함수입니다."""
    values = _with_common_slope(values, times)
    return Linear(
        values[0].slope,
        pick(value.low for value in values),
        pick(value.high for value in values),
        all(value.integral for value in values),
    )
