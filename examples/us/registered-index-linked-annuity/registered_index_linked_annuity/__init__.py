"""A US registered index-linked annuity: cash flows by month from issue to age 90.

The premium goes into an index option, a term of one or more years. At the end of a term it earns an amount that depends
on how far a stock index has moved since the term began: the index return up to a cap, or a fixed step or edge. A buffer
takes the first part of a loss, and with a floor the loss stops there instead. At the end of a term most of the amount
starts a new term, and a part moves to an account with a fixed rate.

Before the end of a term the amount is worth its interim value. Like the insurer's own hedge, it is a bond that
pays the amount back at the end of the term and a set of options on the index, which are valued with the Black-Scholes
formula. Withdrawals, surrenders and death benefits before the end of a term are all based on it.

`t` counts months from issue. Per-policy values such as `account(t)` are those at the end of month `t`, after any
withdrawal.

Ported from the uslib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

import math
from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value
from uju.finance import call_price, put_price
from uju.stats import normal_cdf

__version__ = "0.1"

LAST_AGE = 90
MIN_YEARS = 10
MAX_YEARS = 50  # from the youngest age in the mortality table, 40, to the last
LAST_INDEX_MONTH = 72  # of the market table; its last values hold from there on

# The market, the same in every scenario.
RISK_FREE_RATE = 0.04
DIVIDEND_YIELD = 0.02
VOLATILITY = 0.2

# The interim value.
TRADING_COST = 0.001  # of the value of the options
DISCOUNT_SPREAD = 0.01  # over the risk-free rate
EXPENSE_REBATE = 0.001  # at the start of a term

# A cap that is set again at the start of a term spends the yield above the insurer's spread on options.
EARNED_RATE = 0.04
INSURER_SPREAD = 0.0222
HIGHEST_CAP = 5.0
CAP_STEPS = 80  # of the search for the cap

# The end of a term.
RENEWED_SHARE = 0.85  # starts a new term
FIXED_SHARE = 0.15  # moves to the fixed account
FIXED_RATE = 0.03  # on the fixed account, a year

FREE_SHARE = 0.1  # of the account value on the last policy anniversary, which can be withdrawn without a charge
CHARGE_YEARS = 6
PREMIUM_BACK_AGE = 80  # the death benefit is at least the premium for issue ages up to this one

LAPSE_RATE = 0.02
LATER_LAPSE_RATE = 0.06  # from the policy year without a surrender charge
MIN_VALUE_RATIO = 0.25  # fewer policies lapse when the interim value is low
TERM_END_LAPSE = 0.1  # at the end of a term
TERM_END_LAPSE_CHARGED = 0.03  # the same, while there is a surrender charge

ACQUISITION_RATE = 0.06  # of the premium
ACQUISITION_COST = 200.0
MAINTENANCE_COST = 60.0  # a year
INFLATION = 0.025


def monthly_rate(annual: float) -> float:
    """The monthly rate that compounds to an annual decrement in twelve months."""
    return 1.0 - (1.0 - annual) ** (1.0 / 12.0)


def index_call(level: float, strike: float, years: float) -> float:
    """Price of a call on the index, per unit of the index at the start of the term."""
    return call_price(level, strike, years, math.log1p(RISK_FREE_RATE), VOLATILITY, math.log1p(DIVIDEND_YIELD))


def index_put(level: float, strike: float, years: float) -> float:
    """Price of a put on the index, per unit of the index at the start of the term."""
    return put_price(level, strike, years, math.log1p(RISK_FREE_RATE), VOLATILITY, math.log1p(DIVIDEND_YIELD))


def index_binary(level: float, strike: float, years: float) -> float:
    """Price of an option that pays 1 if the index ends at the strike or above."""
    growth = math.log1p(RISK_FREE_RATE) - math.log1p(DIVIDEND_YIELD) - 0.5 * VOLATILITY**2
    distance = (math.log(level / strike) + growth * years) / (VOLATILITY * math.sqrt(years))
    return math.exp(-math.log1p(RISK_FREE_RATE) * years) * normal_cdf(distance)


def bought_options(
    crediting: str, rate: float, protection: float, participation: float, level: float, years: float
) -> float:
    """Value of the options that pay what a term credits, per unit of the amount in it."""
    if crediting == "STEP":
        return rate * index_binary(level, 1.0, years)
    if crediting == "EDGE":
        return rate * index_binary(level, 1.0 - protection, years)
    call = participation * index_call(level, 1.0, years)
    return call + index_put(level, 1.0 - protection, years) if crediting == "FLOOR" else call


def sold_options(
    crediting: str, rate: float, protection: float, participation: float, level: float, years: float
) -> float:
    """Value of the options that take away what is above the cap and the losses that are not protected."""
    loss = index_put(level, 1.0 if crediting == "FLOOR" else 1.0 - protection, years)
    if crediting == "STEP" or crediting == "EDGE" or rate <= 0.0:
        return loss
    return participation * index_call(level, 1.0 + rate / participation, years) + loss


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=(
            "in_force",
            "premiums",
            "withdrawals",
            "death_claims",
            "surrender_claims",
            "maturity_claims",
            "expenses",
            "net_cash_flow",
            "index_amount",
            "interim_value",
            "fixed_account",
            "account",
            "surrender_value",
            "death_benefit",
        ),
        calc_end="months",
    )

    # ---- Policy data: one row of data/policies/*.parquet -----------------------------------------
    issue_age = policy_field(int)
    sex = policy_field(str, default="", doc="M or F")
    premium = policy_field(float)
    policy_count = policy_field(float)

    # The index option.
    term_years = policy_field(int)
    crediting = policy_field(str, default="", doc="CAP, FLOOR, STEP or EDGE")
    rate = policy_field(float, doc="The cap, step or edge over a term; 0 is no cap")
    protection = policy_field(float, doc="The buffer, or for FLOOR the largest loss, over a term")
    participation = policy_field(float, doc="Share of the index return that is credited, before the cap")
    rate_resets = policy_field(bool, doc="Set the cap again at the start of each later term")
    interim_method = policy_field(str, default="", doc="PORTFOLIO, DISCOUNTED, OPTIONS or TIME")
    reprice_budget = policy_field(bool, doc="Write off the options of the bond by their price, not evenly")
    scenario = policy_field(str, default="", doc="A scenario of the market table")

    # Withdrawals.
    withdrawal_rate = policy_field(float, doc="Share of the account value withdrawn at the end of each policy year")
    withdrawal_month = policy_field(int, doc="Months from issue to one more withdrawal; 0 is none")
    withdrawal_amount = policy_field(float)

    # ---- Terms -----------------------------------------------------------------------------------
    @property
    def months(self) -> int:
        return 12 * max(LAST_AGE - self.issue_age, MIN_YEARS)

    @property
    def term_months(self) -> int:
        return 12 * self.term_years

    def term_start(self, t: int) -> int:
        # Months from issue to the start of the index term of month t.
        return t - t % self.term_months

    def term_end(self, t: int) -> bool:
        return (t + 1) % self.term_months == 0

    def years_left(self, t: int) -> float:
        # In the index term, at the end of month t.
        return (self.term_months - t % self.term_months - 1) / 12.0

    def years_done(self, t: int) -> int:
        # Whole policy years at the end of month t.
        return (t + 1) // 12

    # ---- Tables ----------------------------------------------------------------------------------
    @property
    def index_levels(self) -> Annotated[Array[float], Shape(LAST_INDEX_MONTH + 1)]:
        out = return_value()
        for month in range(LAST_INDEX_MONTH + 1):
            put(out, month, self.table_lookup("market", self.scenario, month, "level"))
        return out

    @property
    def market_yields(self) -> Annotated[Array[float], Shape(LAST_INDEX_MONTH + 1)]:
        out = return_value()
        for month in range(LAST_INDEX_MONTH + 1):
            put(out, month, self.table_lookup("market", self.scenario, month, "market_yield"))
        return out

    @property
    def charge_rates(self) -> Annotated[Array[float], Shape(MAX_YEARS + 1)]:
        # By whole policy years.
        out = return_value()
        for year in range(CHARGE_YEARS):
            put(out, year, self.table_lookup("charges", year, "rate"))
        return out

    @property
    def death_rates(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # Monthly.
        out = return_value()
        for year in range(self.months // 12):
            put(out, year, monthly_rate(self.table_lookup("mortality", self.sex, self.issue_age + year, "rate")))
        return out

    # ---- The index term --------------------------------------------------------------------------
    def index_ratio(self, t: int) -> float:
        # The index at the end of month t over the index at the start of the term.
        now = at(self.index_levels, min(t + 1, LAST_INDEX_MONTH))
        return now / at(self.index_levels, min(self.term_start(t), LAST_INDEX_MONTH))

    @property
    def guaranteed_rate(self) -> float:
        return self.table_lookup("guaranteed_rates", self.crediting, self.term_years, "rate")

    @property
    def reset_cap(self) -> float:
        # The cap for which the options of a new term cost what the insurer can spend on them.
        if not self.rate_resets:
            return 0.0
        target = 1.0 - (1.0 + EARNED_RATE - INSURER_SPREAD) ** (-self.term_years)
        years = float(self.term_years)
        low = 0.0
        high = HIGHEST_CAP
        for _ in range(CAP_STEPS):
            middle = 0.5 * (low + high)
            bought = bought_options("CAP", middle, self.protection, self.participation, 1.0, years)
            if bought - sold_options("CAP", middle, self.protection, self.participation, 1.0, years) < target:
                low = middle
            else:
                high = middle
        return 0.5 * (low + high)

    def term_rate(self, t: int) -> float:
        # The cap, step or edge of the term.
        if self.rate <= 0.0:
            return 0.0
        declared = self.reset_cap if self.rate_resets and t >= self.term_months else self.rate
        return max(self.guaranteed_rate, declared)

    def credited(self, t: int) -> float:
        # What the term would credit if it ended at the end of month t, with the cap and the buffer earned so far.
        # It is what the term does credit at its end.
        earned = 1.0 - self.years_left(t) / self.term_years
        growth = self.index_ratio(t) - 1.0
        rate = self.term_rate(t) * earned
        protection = self.protection * earned
        if self.crediting == "EDGE":
            return rate if growth >= -protection else growth + protection
        if growth < 0.0:
            return max(growth, -protection) if self.crediting == "FLOOR" else min(0.0, growth + protection)
        if self.crediting == "STEP":
            return rate
        return min(self.participation * growth, rate) if self.rate > 0.0 else self.participation * growth

    # ---- Interim value, per unit of the amount in the index term ---------------------------------
    def bought(self, t: int) -> float:
        if self.term_end(t):
            return 0.0
        rate = self.term_rate(t)
        years = self.years_left(t)
        return bought_options(self.crediting, rate, self.protection, self.participation, self.index_ratio(t), years)

    def sold(self, t: int) -> float:
        if self.term_end(t):
            return 0.0
        rate = self.term_rate(t)
        years = self.years_left(t)
        return sold_options(self.crediting, rate, self.protection, self.participation, self.index_ratio(t), years)

    def option_budget(self, t: int) -> float:
        # What is left to write off of the price of the options at the start of the term.
        rate = self.term_rate(t)
        years = self.years_left(t) if self.reprice_budget else float(self.term_years)
        if years <= 0.0:
            return 0.0
        bought = bought_options(self.crediting, rate, self.protection, self.participation, 1.0, years)
        price = bought - sold_options(self.crediting, rate, self.protection, self.participation, 1.0, years)
        return price if self.reprice_budget else price * self.years_left(t) / self.term_years

    def bond(self, t: int) -> float:
        if self.interim_method == "DISCOUNTED":
            return (1.0 + RISK_FREE_RATE + DISCOUNT_SPREAD) ** (-self.years_left(t))
        value = 1.0 - self.option_budget(t)
        if self.interim_method == "OPTIONS":
            return value
        start = at(self.market_yields, min(self.term_start(t), LAST_INDEX_MONTH))
        now = at(self.market_yields, min(t + 1, LAST_INDEX_MONTH))
        return value * ((1.0 + start) / (1.0 + now)) ** self.years_left(t)

    def interim_factor(self, t: int) -> float:
        if self.term_end(t):
            return 1.0
        if self.interim_method == "TIME":
            return 1.0 + self.credited(t)
        value = self.bond(t) + self.bought(t) - self.sold(t)
        if self.interim_method == "PORTFOLIO":
            value -= TRADING_COST * (self.bought(t) + self.sold(t))
        if self.interim_method == "DISCOUNTED":
            value += EXPENSE_REBATE * self.years_left(t) / self.term_years
        return value

    # ---- Account value per policy ----------------------------------------------------------------
    def matured(self, t: int) -> float:
        # The amount in the index term with what the term credited at its end.
        before = self.index_amount(t - 1) if t > 0 else self.premium
        return before * (1.0 + self.credited(t)) if self.term_end(t) else before

    def amount_before_withdrawal(self, t: int) -> float:
        return self.matured(t) * RENEWED_SHARE if self.term_end(t) else self.matured(t)

    def fixed_before_withdrawal(self, t: int) -> float:
        before = self.fixed_account(t - 1) if t > 0 else 0.0
        moved = self.matured(t) * FIXED_SHARE if self.term_end(t) else 0.0
        return (before + moved) * (1.0 + FIXED_RATE) ** (1.0 / 12.0)

    def account_before_withdrawal(self, t: int) -> float:
        return self.amount_before_withdrawal(t) * self.interim_factor(t) + self.fixed_before_withdrawal(t)

    def withdrawal(self, t: int) -> float:
        value = self.account_before_withdrawal(t)
        regular = min(self.withdrawal_rate, FREE_SHARE) * value if (t + 1) % 12 == 0 else 0.0
        extra = self.withdrawal_amount if t + 1 == self.withdrawal_month else 0.0
        return min(regular + extra, max(0.0, value))

    def kept(self, t: int) -> float:
        # The share of every amount that the withdrawal leaves.
        value = self.account_before_withdrawal(t)
        return 1.0 - self.withdrawal(t) / value if value > 0.0 else 1.0

    def index_amount(self, t: int) -> float:
        return self.amount_before_withdrawal(t) * self.kept(t)

    def interim_value(self, t: int) -> float:
        return self.index_amount(t) * self.interim_factor(t)

    def fixed_account(self, t: int) -> float:
        return self.fixed_before_withdrawal(t) * self.kept(t)

    def account(self, t: int) -> float:
        return self.interim_value(t) + self.fixed_account(t)

    # ---- Charges and benefits per policy ---------------------------------------------------------
    def free_amount(self, t: int) -> float:
        # What could be withdrawn without a charge before the withdrawal of month t. Nothing in the first year.
        if (t + 1) % 12 == 0:
            return FREE_SHARE * self.account_before_withdrawal(t)
        return self.free_left(t - 1) if t > 0 else 0.0

    def free_left(self, t: int) -> float:
        return max(0.0, self.free_amount(t) - self.withdrawal(t))

    def charge_rate(self, t: int) -> float:
        return at(self.charge_rates, self.years_done(t))

    def withdrawal_charge(self, t: int) -> float:
        return self.charge_rate(t) * max(0.0, self.withdrawal(t) - self.free_amount(t))

    def surrender_value(self, t: int) -> float:
        return self.account(t) - self.charge_rate(t) * max(0.0, self.account(t) - self.free_left(t))

    def premium_left(self, t: int) -> float:
        # The premium, cut by withdrawals in proportion.
        before = self.premium_left(t - 1) if t > 0 else self.premium
        return before * self.kept(t)

    def death_benefit(self, t: int) -> float:
        if self.issue_age > PREMIUM_BACK_AGE:
            return self.account(t)
        return max(self.account(t), self.premium_left(t))

    # ---- Number of policies ----------------------------------------------------------------------
    def lapse_rate(self, t: int) -> float:
        # Monthly.
        annual = LAPSE_RATE if self.years_done(t) < CHARGE_YEARS else LATER_LAPSE_RATE
        return monthly_rate(annual * min(1.0, max(MIN_VALUE_RATIO, self.interim_factor(t))) ** 2)

    def term_end_lapse(self, t: int) -> float:
        if not self.term_end(t):
            return 0.0
        return TERM_END_LAPSE_CHARGED if self.charge_rate(t) > 0.0 else TERM_END_LAPSE

    def in_force(self, t: int) -> float:
        return self.policy_count if t == 0 else self.stayers(t - 1)

    def deaths(self, t: int) -> float:
        return self.in_force(t) * at(self.death_rates, t // 12)

    def survivors(self, t: int) -> float:
        return self.in_force(t) * (1.0 - at(self.death_rates, t // 12))

    def lapses(self, t: int) -> float:
        rate = self.lapse_rate(t)
        return self.survivors(t) * rate + self.survivors(t) * (1.0 - rate) * self.term_end_lapse(t)

    def stayers(self, t: int) -> float:
        return self.survivors(t) * (1.0 - self.lapse_rate(t)) * (1.0 - self.term_end_lapse(t))

    # ---- Cash flows ------------------------------------------------------------------------------
    def premiums(self, t: int) -> float:
        return self.premium * self.policy_count if t == 0 else 0.0

    def withdrawals(self, t: int) -> float:
        return (self.withdrawal(t) - self.withdrawal_charge(t)) * self.in_force(t)

    def death_claims(self, t: int) -> float:
        return self.death_benefit(t) * self.deaths(t)

    def surrender_claims(self, t: int) -> float:
        return self.surrender_value(t) * self.lapses(t)

    def maturity_claims(self, t: int) -> float:
        return self.account(t) * self.stayers(t) if t == self.months - 1 else 0.0

    def expenses(self, t: int) -> float:
        acquisition = ACQUISITION_RATE * self.premium + ACQUISITION_COST if t == 0 else 0.0
        return (acquisition + MAINTENANCE_COST / 12.0 * (1.0 + INFLATION) ** (t // 12)) * self.in_force(t)

    def net_cash_flow(self, t: int) -> float:
        claims = self.death_claims(t) + self.surrender_claims(t) + self.maturity_claims(t)
        return self.premiums(t) - self.withdrawals(t) - claims - self.expenses(t)
