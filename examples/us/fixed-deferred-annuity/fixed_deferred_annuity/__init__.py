"""A US multi-year guaranteed annuity: cash flows by month from issue to age 100.

A single premium earns an interest rate that is guaranteed for some years. At the end of that period either a new one
begins at the rate of the day, or the rate is declared every year. Each new period opens with a month in which the
policyholder can leave without a charge, and that is when most of them do. At other times a surrender pays the account
value less a surrender charge, plus or minus a market value adjustment for the change in interest rates since the
period began. It never pays less than a floor that the law sets.

`t` counts policy months, and the valuation date is the issue date. The premium, withdrawals, expenses and new income
annuities fall at the start of a month, interest, deaths and surrenders at its end. Per-policy values such as
`account(t)` are those at the end of month `t`.

Ported from the uslib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value

__version__ = "0.1"

LAST_AGE = 100  # the annuity has to start by this age
MAX_YEARS = 60  # from the youngest age in the mortality table, 40, to the last age

FLOOR_SHARE = 0.875  # of the premium; the floor on the surrender value grows from it

# The surrender charge has a cap that falls with age.
CAP_FIRST_AGE = 94
CAP_LAST_AGE = 100
LAST_CHARGE_YEAR = 5  # of the surrender_charges table

# Market value adjustment.
GEOMETRIC_SPREAD = 0.0025  # a year
DECLARED_SPLIT = 0.06  # below this credited rate the duration factors are those of the low column
DURATIONS = 11  # rows of the duration_factors table

ANNUITY_RATE = 0.01  # the share of policies turned into an income when a period opens

# Yearly lapse rates: inside a guarantee period, in the year after it, and in the years that follow.
PERIOD_LAPSE = 0.01
SHOCK_LAPSE = 0.75
SECOND_LAPSE = 0.1
THIRD_LAPSE = 0.075
LATER_LAPSE = 0.03
MIN_LAPSE = 0.005
MAX_LAPSE = 0.9

# More policies lapse when the market pays more than the policy does.
LAPSE_SLOPE = 1.25
LAPSE_BUFFER = 0.005
LAPSE_POWER = 2.0  # in the first guarantee period
LATER_LAPSE_POWER = 2.5
LAPSE_VALUE_EFFECT = 5.0  # how fast the effect fades as the surrender pays less than the account value
LAPSE_ADJUSTED_FACTOR = 0.35  # of the effect while a market value adjustment applies

# A policy with a high lowest rate lapses less.
LOW_RATE = 0.01
HIGH_RATE = 0.025
LOW_RATE_FACTOR = 1.25
HIGH_RATE_FACTOR = 0.7

COMMISSION_RATE = 0.02
MAINTENANCE_COST = 50.0  # a year
INFLATION = 0.025


def monthly_rate(annual: float) -> float:
    """The monthly rate that compounds to an annual decrement in twelve months."""
    return 1.0 - (1.0 - annual) ** (1.0 / 12.0)


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=(
            "in_force",
            "premiums",
            "withdrawals",
            "death_claims",
            "surrender_claims",
            "annuity_claims",
            "maturity_claims",
            "commissions",
            "expenses",
            "net_cash_flow",
            "account",
            "floor_value",
            "surrender_charge",
            "market_adjustment",
            "surrender_benefit",
        ),
        calc_end="months",
    )

    # ---- Policy data: one row of data/policies/*.parquet -----------------------------------------
    issue_age = policy_field(int)
    sex = policy_field(str, default="", doc="M or F")
    premium = policy_field(float)
    policy_count = policy_field(float)
    guarantee_years = policy_field(int, doc="Length of a guarantee period")
    first_rate = policy_field(float, doc="Credited in the first guarantee period, a year")
    lowest_rate = policy_field(float, doc="Lowest rate that can ever be credited, a year")
    floor_rate = policy_field(float, doc="Interest on the floor of the surrender value, a year")
    floor_net_of_charges = policy_field(bool, doc="Take a withdrawal off the floor after charges, not before them")
    renews = policy_field(bool, doc="Start a new guarantee period after each one; otherwise declare a rate every year")
    free_rule = policy_field(
        str, default="", doc="Free withdrawals a year: SHARE of the account, or INTEREST of the last year"
    )
    free_share = policy_field(float)
    free_exempt = policy_field(bool, doc="Take charges and the market value adjustment only above the free amount")
    adjustment = policy_field(str, default="", doc="Market value adjustment: LINEAR, GEOMETRIC or DECLARED")
    adjustment_limit = policy_field(
        str,
        default="",
        doc="NONE, CHARGE, INTEREST: the surrender charge, or the interest if less, both ways; "
        "GAIN: the surrender charge on gains; FLOOR: the premium with interest at lowest_rate",
    )
    yield_at_issue = policy_field(float, doc="Reference yield of the market value adjustment at issue")
    scenario = policy_field(str, default="", doc="A row of the scenarios table")
    withdrawal_month = policy_field(int)
    withdrawal_amount = policy_field(float)

    # ---- Terms -----------------------------------------------------------------------------------
    @property
    def years(self) -> int:
        return LAST_AGE - self.issue_age

    @property
    def months(self) -> int:
        return 12 * self.years

    @property
    def period_months(self) -> int:
        return 12 * self.guarantee_years

    def period(self, t: int) -> int:
        # Guarantee periods completed before month t, also when the rate is declared every year after the first.
        return t // self.period_months

    def open_month(self, t: int) -> bool:
        # The first month after a guarantee period, when leaving is free.
        if t == 0 or t % self.period_months != 0:
            return False
        return self.renews or t == self.period_months

    # ---- Interest --------------------------------------------------------------------------------
    @property
    def market_rate(self) -> float:
        return self.table_lookup("scenarios", self.scenario, "market_rate")

    @property
    def reference_yield(self) -> float:
        # After issue.
        return self.table_lookup("scenarios", self.scenario, "reference_yield")

    def credited_rate(self, t: int) -> float:
        if t < self.period_months:
            return self.first_rate
        return max(self.lowest_rate, self.market_rate)

    def credited_rate_m(self, t: int) -> float:
        return (1.0 + self.credited_rate(t)) ** (1.0 / 12.0) - 1.0

    # ---- Account value ---------------------------------------------------------------------------
    def withdrawal(self, t: int) -> float:
        return self.withdrawal_amount if t == self.withdrawal_month else 0.0

    def opening_account(self, t: int) -> float:
        return self.premium if t == 0 else self.account(t - 1)

    def invested(self, t: int) -> float:
        return self.opening_account(t) - self.withdrawal(t)

    def account(self, t: int) -> float:
        return self.invested(t) * (1.0 + self.credited_rate_m(t))

    def interest_total(self, t: int) -> float:
        before = self.interest_total(t - 1) if t > 0 else 0.0
        return before + self.invested(t) * self.credited_rate_m(t)

    def lowest_account(self, t: int) -> float:
        # As if the lowest rate had been credited since issue.
        before = self.premium if t == 0 else self.lowest_account(t - 1)
        return (before - self.withdrawal(t)) * (1.0 + self.lowest_rate) ** (1.0 / 12.0)

    # ---- Free withdrawals ------------------------------------------------------------------------
    def free_amount(self, t: int) -> float:
        # What can be withdrawn without a charge in month t. A new amount is set every policy year.
        if t % 12 != 0:
            return self.free_left(t - 1)
        if self.free_rule == "SHARE":
            return self.free_share * self.opening_account(t)
        if t == 0:
            return 0.0
        return self.interest_total(t - 1) - (self.interest_total(t - 13) if t > 12 else 0.0)

    def free_left(self, t: int) -> float:
        return self.free_amount(t) - min(self.withdrawal(t), self.free_amount(t))

    def charged_withdrawal(self, t: int) -> float:
        if self.free_exempt:
            return max(0.0, self.withdrawal(t) - self.free_amount(t))
        return self.withdrawal(t)

    def charged_account(self, t: int) -> float:
        # The part of the account value that a surrender pays a charge on.
        if self.free_exempt:
            return max(0.0, self.account(t) - self.free_left(t))
        return self.account(t)

    # ---- Surrender charge ------------------------------------------------------------------------
    @property
    def charge_rates(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # One for each policy year.
        out = return_value()
        for year in range(self.years):
            if year >= self.guarantee_years and not self.renews:
                break
            charge_year = year % self.guarantee_years + 1
            if charge_year > LAST_CHARGE_YEAR:
                continue
            period = "FIRST" if year < self.guarantee_years else "LATER"
            rate = self.table_lookup("surrender_charges", period, charge_year, "rate")
            age = self.issue_age + year
            if age >= CAP_FIRST_AGE:
                rate = min(rate, self.table_lookup("charge_caps", min(age, CAP_LAST_AGE), "rate"))
            put(out, year, rate)
        return out

    def charge_rate(self, t: int) -> float:
        return 0.0 if self.open_month(t) else at(self.charge_rates, t // 12)

    def surrender_charge(self, t: int) -> float:
        return self.charge_rate(t) * self.charged_account(t)

    # ---- Market value adjustment -----------------------------------------------------------------
    def years_left(self, t: int) -> float:
        # Of the guarantee period, at the end of month t.
        if not self.renews and t >= self.period_months:
            return 0.0
        year = t // 12 + 1
        return (12 * year - (t + 1)) / 12.0 + (self.guarantee_years * (self.period(t) + 1) - year)

    def adjusts(self, t: int) -> bool:
        return self.years_left(t) > 0.0 and not self.open_month(t)

    @property
    def duration_factors(self) -> Annotated[Array[float], Shape(DURATIONS, 2)]:
        # By whole years left, for a low and a high credited rate.
        out = return_value()
        for years in range(DURATIONS):
            out[years, 0] = self.table_lookup("duration_factors", years, "low")
            out[years, 1] = self.table_lookup("duration_factors", years, "high")
        return out

    def duration_factor(self, t: int) -> float:
        column = 0 if self.credited_rate(t) < DECLARED_SPLIT else 1
        years = int(self.years_left(t))
        if years >= DURATIONS - 1:
            return self.duration_factors[DURATIONS - 1, column]
        low = self.duration_factors[years, column]
        return low + (self.duration_factors[years + 1, column] - low) * (self.years_left(t) - years)

    def adjustment_rate(self, t: int) -> float:
        # A later period begins at the scenario's yield, which does not change.
        if not self.adjusts(t):
            return 0.0
        if self.adjustment == "DECLARED":
            return (self.credited_rate(t) - self.market_rate) * self.duration_factor(t)
        locked = self.yield_at_issue if t < self.period_months else self.reference_yield
        if self.adjustment == "LINEAR":
            return (locked - self.reference_yield) * self.years_left(t)
        return ((1.0 + locked) / (1.0 + self.reference_yield + GEOMETRIC_SPREAD)) ** self.years_left(t) - 1.0

    def limited_adjustment(self, t: int) -> Annotated[Array[float], Shape(2)]:
        # On a surrender and on the withdrawal of month t.
        out = return_value()
        for i in range(2):
            base = self.charged_account(t) if i == 0 else self.charged_withdrawal(t)
            amount = self.adjustment_rate(t) * base
            limit = self.charge_rate(t) * base
            if self.adjustment_limit == "INTEREST":
                limit = min(limit, self.interest_total(t))
            if self.adjustment_limit == "CHARGE" or self.adjustment_limit == "INTEREST":
                amount = max(-limit, min(limit, amount))
            elif self.adjustment_limit == "GAIN":
                amount = min(limit, amount)
            elif self.adjustment_limit == "FLOOR":
                amount = max(amount, self.lowest_account(t) - self.account(t))
            out[i] = amount
        return out

    def market_adjustment(self, t: int) -> float:
        return self.limited_adjustment(t)[0]

    # ---- What a policy pays ----------------------------------------------------------------------
    def withdrawal_payment(self, t: int) -> float:
        charge = self.charge_rate(t) * self.charged_withdrawal(t)
        return self.withdrawal(t) + self.limited_adjustment(t)[1] - charge

    def floor_value(self, t: int) -> float:
        before = FLOOR_SHARE * self.premium if t == 0 else self.floor_value(t - 1)
        taken = self.withdrawal_payment(t) if self.floor_net_of_charges else self.withdrawal(t)
        return (before - taken) * (1.0 + ((1.0 + self.floor_rate) ** (1.0 / 12.0) - 1.0))

    def surrender_benefit(self, t: int) -> float:
        value = self.account(t) + self.market_adjustment(t) - self.surrender_charge(t)
        return max(value, self.floor_value(t))

    # ---- Assumptions -----------------------------------------------------------------------------
    @property
    def mortality(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        out = return_value()
        for year in range(self.years):
            put(out, year, self.table_lookup("mortality", self.sex, self.issue_age + year, "rate"))
        return out

    def death_rate(self, t: int) -> float:
        return monthly_rate(at(self.mortality, t // 12))

    def base_lapse(self, t: int) -> float:
        year = t // 12
        if self.renews:
            return SHOCK_LAPSE if year > 0 and year % self.guarantee_years == 0 else PERIOD_LAPSE
        later = year - self.guarantee_years
        if later < 0:
            return PERIOD_LAPSE
        if later == 0:
            return SHOCK_LAPSE
        if later == 1:
            return SECOND_LAPSE
        return THIRD_LAPSE if later == 2 else LATER_LAPSE

    def market_lapse(self, t: int) -> float:
        # Added to the base rate when the market pays more than the policy, taken off it when it pays less.
        power = LAPSE_POWER if t < self.period_months else LATER_LAPSE_POWER
        credited = self.credited_rate(t)
        if credited >= self.market_rate:
            effect = -LAPSE_SLOPE * (credited - self.market_rate) ** power
        elif credited >= self.market_rate - LAPSE_BUFFER:
            effect = 0.0
        else:
            effect = LAPSE_SLOPE * (self.market_rate - LAPSE_BUFFER - credited) ** power
        loss = 1.0 - self.surrender_benefit(t) / self.account(t)
        return effect * max(0.0, 1.0 - LAPSE_VALUE_EFFECT * loss)

    def lapse_rate(self, t: int) -> float:
        factor = 1.0
        if self.lowest_rate <= LOW_RATE:
            factor = LOW_RATE_FACTOR
        elif self.lowest_rate > HIGH_RATE:
            factor = HIGH_RATE_FACTOR
        rate = self.base_lapse(t) * factor + self.market_lapse(t) * (LAPSE_ADJUSTED_FACTOR if self.adjusts(t) else 1.0)
        return monthly_rate(min(MAX_LAPSE, max(MIN_LAPSE, rate)))

    # ---- Number of policies ----------------------------------------------------------------------
    def in_force(self, t: int) -> float:
        return self.policy_count if t == 0 else self.stayers(t - 1)

    def annuitized(self, t: int) -> float:
        return self.in_force(t) * ANNUITY_RATE if self.open_month(t) else 0.0

    def deferred(self, t: int) -> float:
        # Policies that do not turn into an income in month t.
        return self.in_force(t) * (1.0 - ANNUITY_RATE) if self.open_month(t) else self.in_force(t)

    def deaths(self, t: int) -> float:
        return self.deferred(t) * self.death_rate(t)

    def lapses(self, t: int) -> float:
        return self.deferred(t) * (1.0 - self.death_rate(t)) * self.lapse_rate(t)

    def stayers(self, t: int) -> float:
        return self.deferred(t) * (1.0 - self.death_rate(t)) * (1.0 - self.lapse_rate(t))

    # ---- Cash flows ------------------------------------------------------------------------------
    def premiums(self, t: int) -> float:
        return self.premium * self.policy_count if t == 0 else 0.0

    def withdrawals(self, t: int) -> float:
        return self.withdrawal_payment(t) * self.in_force(t)

    def death_claims(self, t: int) -> float:
        return max(self.account(t), self.surrender_benefit(t)) * self.deaths(t)

    def surrender_claims(self, t: int) -> float:
        return self.surrender_benefit(t) * self.lapses(t)

    def annuity_claims(self, t: int) -> float:
        # The account value moves to an income annuity, which this model does not follow.
        return self.invested(t) * self.annuitized(t)

    def maturity_claims(self, t: int) -> float:
        if t != self.months - 1:
            return 0.0
        return max(self.account(t), self.floor_value(t)) * self.stayers(t)

    def commissions(self, t: int) -> float:
        return COMMISSION_RATE * self.premiums(t)

    def expenses(self, t: int) -> float:
        return MAINTENANCE_COST / 12.0 * (1.0 + INFLATION) ** (t // 12) * self.in_force(t)

    def net_cash_flow(self, t: int) -> float:
        claims = self.death_claims(t) + self.surrender_claims(t) + self.annuity_claims(t) + self.maturity_claims(t)
        return self.premiums(t) - self.withdrawals(t) - claims - self.commissions(t) - self.expenses(t)
