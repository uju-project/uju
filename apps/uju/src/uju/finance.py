"""Interest, cash flow and option functions for model definitions.

The functions are compiled together with the model when a definition calls them. Outside a model they are ordinary
Python functions. A rate is an effective rate per period (0.03 is 3 %), and arrays are one-dimensional.
"""

from __future__ import annotations

import math

import numpy as np

from .schema import Array
from .stats import normal_cdf, normal_pdf

# =============================================================================
# 이자율
# =============================================================================


def rate_over(rate: float, periods: float) -> float:
    """The rate earned over `periods` periods: `(1 + rate) ** periods - 1`.

    `rate_over(0.03, 1 / 12)` turns a yearly rate into a monthly one. Small rates keep their relative accuracy.
    """
    return math.expm1(periods * math.log1p(rate))


def discount_factor(rate: float, periods: float) -> float:
    """The value now of 1 paid after `periods` periods."""
    return math.exp(-periods * math.log1p(rate))


def discount_factors(spot_rates: Array) -> Array:
    """Discount factors of a spot curve. `spot_rates[k]` is the rate per period up to the end of period `k + 1`."""
    factors = np.zeros(len(spot_rates))
    for k in range(len(spot_rates)):
        factors[k] = discount_factor(spot_rates[k], k + 1)
    return factors


def forward_rates(spot_rates: Array) -> Array:
    """One-period forward rates of a spot curve. Element `k` is the rate of period `k + 1` alone."""
    factors = discount_factors(spot_rates)
    forwards = np.zeros(len(spot_rates))
    before = 1.0
    for k in range(len(spot_rates)):
        forwards[k] = before / factors[k] - 1.0
        before = factors[k]
    return forwards


def spot_rates(par_rates: Array) -> Array:
    """Spot rates of a par curve. `par_rates[k]` is the coupon of a bond that is worth its face value and matures after
    `k + 1` periods.
    """
    spots = np.zeros(len(par_rates))
    annuity = 0.0
    for k in range(len(par_rates)):
        factor = (1.0 - par_rates[k] * annuity) / (1.0 + par_rates[k])
        spots[k] = factor ** (-1.0 / (k + 1)) - 1.0
        annuity += factor
    return spots


# =============================================================================
# 현금흐름
# =============================================================================


def annuity_value(rate: float, periods: float, due: bool = False) -> float:
    """The value now of 1 paid at the end of each period, or at the start of each period if `due`."""
    value = 1.0 * periods if rate == 0.0 else -math.expm1(-periods * math.log1p(rate)) / rate
    return value * (1.0 + rate) if due else value


def level_payment(amount: float, rate: float, periods: float, due: bool = False) -> float:
    """The level payment per period that repays `amount` over `periods` periods."""
    return amount / annuity_value(rate, periods, due)


def present_value(cash_flows: Array, rate: float, first: float = 0.0) -> float:
    """The value now of `cash_flows`. Element `k` is paid after `first + k` periods."""
    factor = 1.0 / (1.0 + rate)
    total = 0.0
    for k in range(len(cash_flows) - 1, -1, -1):
        total = total * factor + cash_flows[k]
    return total * discount_factor(rate, first)


def duration(cash_flows: Array, rate: float, first: float = 0.0) -> float:
    """The Macaulay duration in periods: the average time of payment, weighted by present value."""
    factor = 1.0 / (1.0 + rate)
    total = 0.0
    weighted = 0.0
    for k in range(len(cash_flows) - 1, -1, -1):
        weighted = weighted * factor + (first + k) * cash_flows[k]
        total = total * factor + cash_flows[k]
    return weighted / total


def modified_duration(cash_flows: Array, rate: float, first: float = 0.0) -> float:
    """The relative fall of the present value for a small rise of `rate`."""
    return duration(cash_flows, rate, first) / (1.0 + rate)


def convexity(cash_flows: Array, rate: float, first: float = 0.0) -> float:
    """The second derivative of the present value by `rate`, divided by the present value."""
    factor = 1.0 / (1.0 + rate)
    total = 0.0
    weighted = 0.0
    for k in range(len(cash_flows) - 1, -1, -1):
        weighted = weighted * factor + (first + k) * (first + k + 1.0) * cash_flows[k]
        total = total * factor + cash_flows[k]
    return weighted / total * factor * factor


def internal_rate(cash_flows: Array, low: float = -0.5, high: float = 1.0) -> float:
    """The rate between `low` and `high` at which the present value of `cash_flows` is 0.

    Fails when the present values at `low` and at `high` have the same sign.
    """
    # 부호가 바뀌는 구간을 줄여 가며 뉴턴법을 씁니다. 다음 점이 구간 밖이거나 앞의 걸음의 절반보다 멀면 구간의 가운데로
    # 갑니다. 그래서 두 걸음마다 걸음이나 구간이 절반 이하로 줄어듭니다.
    at_low = _balance(cash_flows, low)
    if at_low * _balance(cash_flows, high) > 0.0:
        raise RuntimeError(f"internal_rate: the present value does not change its sign between {low} and {high}")
    count = len(cash_flows)
    below = low
    above = high
    rate = 0.0 if low < 0.0 < high else 0.5 * (low + high)
    step = high - low
    for _ in range(200):
        base = 1.0 + rate if rate < 0.0 else 1.0 / (1.0 + rate)
        value = 0.0
        slope = 0.0
        for k in range(count):
            slope = slope * base + value
            value = value * base + cash_flows[k if rate < 0.0 else count - 1 - k]
        if value == 0.0:
            return rate
        if value * at_low > 0.0:
            below = rate
        else:
            above = rate
        following = below
        if slope != 0.0:
            following = rate - value / slope if rate < 0.0 else rate + value / slope / (base * base)
        if not below < following < above or abs(following - rate) > 0.5 * step:
            following = 0.5 * (below + above)
        step = abs(following - rate)
        if step <= 1e-15 * (1.0 + abs(rate)):
            return following
        rate = following
    raise RuntimeError("internal_rate: the rate did not converge")


def _balance(cash_flows: Array, rate: float) -> float:
    """현재가치에 양수를 곱한 값입니다. 긴 현금흐름에서도 넘치지 않게 1 이하인 수만 거듭 곱합니다."""
    base = 1.0 + rate if rate < 0.0 else 1.0 / (1.0 + rate)
    count = len(cash_flows)
    total = 0.0
    for k in range(count):
        total = total * base + cash_flows[k if rate < 0.0 else count - 1 - k]
    return total


# =============================================================================
# 옵션
# =============================================================================


def call_price(
    spot: float, strike: float, years: float, rate: float, volatility: float, dividend: float = 0.0
) -> float:
    """The Black-Scholes price of a European call. `rate` and `dividend` are continuously compounded yearly rates."""
    asset = spot * math.exp(-dividend * years)
    payment = strike * math.exp(-rate * years)
    spread = volatility * math.sqrt(years)
    if spread <= 0.0:
        return max(asset - payment, 0.0)
    distance = math.log(asset / payment) / spread + 0.5 * spread
    return asset * normal_cdf(distance) - payment * normal_cdf(distance - spread)


def put_price(spot: float, strike: float, years: float, rate: float, volatility: float, dividend: float = 0.0) -> float:
    """The Black-Scholes price of a European put. The arguments are those of `call_price`."""
    asset = spot * math.exp(-dividend * years)
    payment = strike * math.exp(-rate * years)
    spread = volatility * math.sqrt(years)
    if spread <= 0.0:
        return max(payment - asset, 0.0)
    distance = math.log(asset / payment) / spread + 0.5 * spread
    return payment * normal_cdf(spread - distance) - asset * normal_cdf(-distance)


def _distance(spot: float, strike: float, years: float, rate: float, volatility: float, dividend: float) -> float:
    """블랙-숄즈 식의 d1 입니다."""
    spread = volatility * math.sqrt(years)
    return (math.log(spot / strike) + (rate - dividend) * years) / spread + 0.5 * spread


def call_delta(
    spot: float, strike: float, years: float, rate: float, volatility: float, dividend: float = 0.0
) -> float:
    """The change of `call_price` per unit of `spot`. Needs `years > 0` and `volatility > 0`."""
    return math.exp(-dividend * years) * normal_cdf(_distance(spot, strike, years, rate, volatility, dividend))


def put_delta(spot: float, strike: float, years: float, rate: float, volatility: float, dividend: float = 0.0) -> float:
    """The change of `put_price` per unit of `spot`. Needs `years > 0` and `volatility > 0`."""
    return -math.exp(-dividend * years) * normal_cdf(-_distance(spot, strike, years, rate, volatility, dividend))


def option_gamma(
    spot: float, strike: float, years: float, rate: float, volatility: float, dividend: float = 0.0
) -> float:
    """The change of the delta per unit of `spot`, the same for a call and a put."""
    density = normal_pdf(_distance(spot, strike, years, rate, volatility, dividend))
    return math.exp(-dividend * years) * density / (spot * volatility * math.sqrt(years))


def option_vega(
    spot: float, strike: float, years: float, rate: float, volatility: float, dividend: float = 0.0
) -> float:
    """The change of the price per unit of `volatility`, the same for a call and a put."""
    density = normal_pdf(_distance(spot, strike, years, rate, volatility, dividend))
    return spot * math.exp(-dividend * years) * density * math.sqrt(years)
