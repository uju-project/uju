"""A US deferred income annuity: cash flows by month from issue to age 120.

The policyholder pays one premium or two and gets an income for life from a date chosen at issue, often 20 years later.
Each premium buys income at a rate that is set when it is paid. There is no account value. On a death before the income
starts the premiums can be returned, and the income can have a guarantee of its own: a number of years, or the return
of the premiums as income (INSTALLMENT_REFUND) or in cash (CASH_REFUND). The policyholder can also move the start
date, take five months of income early, or take the guaranteed payments as a lump sum.

`t` counts policy months, and the valuation date is the issue date. Premiums fall at the start of a month, and income
at its start or its end, by policy. Death benefits fall at its end.

Ported from the uslib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, policy_field, return_value, round_half_away

__version__ = "0.1"

LAST_AGE = 120  # nobody lives past this age
MAX_MONTHS = 1201  # from the youngest age in the mortality table, 20, to the last age

SALE_YEAR = 2026  # calendar year
TABLE_YEAR = 2012  # of the mortality table; with improvement, rates fall every year after it

PRICING_RATE = 0.0475  # a year
PRICING_LOAD = 0.06  # of the premium
PRICING_PASSES = 3  # to solve for the months until the premium is returned
REFUND_STEP = 60  # months; the price of returning the premium on death adds up steps of this length

START_CHANGE_RATE = 0.0475  # a year, to price a new start date: a corporate bond yield less a spread
ADVANCE_MONTHS = 6  # the payment of the month and the five after it
COMMUTE_MARGIN = 0.005  # over the pricing rate, to discount payments taken as a lump sum

MAINTENANCE_COST = 50.0  # a year
INFLATION = 0.025


def monthly_rate(annual: float) -> float:
    """The monthly rate that compounds to an annual decrement in twelve months."""
    return 1.0 - (1.0 - annual) ** (1.0 / 12.0)


def discount(rate: float, years: float) -> float:
    return (1.0 + rate) ** (-years)


def either(first: float, second: float) -> float:
    """The probability that at least one of two lives is alive."""
    return first + second - first * second


def income_share(first: float, second: float, survivor_share: float, either_death: bool) -> float:
    """The expected share of the full income, from the probabilities that the two lives are alive."""
    if either_death:
        return first * second + survivor_share * (first + second - 2.0 * first * second)
    return first + survivor_share * (1.0 - first) * second


def income_value(
    first: Array,
    second: Array,
    survivor_share: float,
    either_death: bool,
    last_month: int,
    interval: int,
    in_advance: bool,
    start: int,
    guaranteed: float,
    rate: float,
    month: int,
) -> float:
    """The value in `month` of an income of 1 a year from the month `start`, guaranteed for some months."""
    first_now = first[month]
    second_now = second[month]
    if first_now <= 0.0:
        return 0.0
    joint = second_now > 0.0
    alive_at_start = first[start] / first_now
    if joint:
        alive_at_start = either(alive_at_start, second[start] / second_now)
    growth = 1.0 / (1.0 + rate)
    total = 0.0
    paid = interval  # months of income, this payment included
    pay_month = start if in_advance else start + interval
    while pay_month <= last_month:
        share = first[pay_month] / first_now
        if joint:
            share = income_share(share, second[pay_month] / second_now, survivor_share, either_death)
        if paid <= guaranteed:
            share = max(alive_at_start, share)
        total += interval / 12.0 * growth ** ((pay_month - month) / 12.0) * share
        paid += interval
        pay_month += interval
    return total


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=(
            "in_force",
            "premiums",
            "annuity_payments",
            "death_claims",
            "refund_claims",
            "commutations",
            "expenses",
            "net_cash_flow",
            "payment_share",
        ),
        calc_end="months",
    )

    # ---- Policy data: one row of data/policies/*.parquet -----------------------------------------
    issue_age = policy_field(int)
    sex = policy_field(str, default="", doc="M or F")
    joint = policy_field(bool, doc="Pay for a second life too")
    joint_age = policy_field(int)
    joint_sex = policy_field(str, default="", doc="M or F")
    survivor_share = policy_field(float, doc="Share of the income that is left after a death, on a joint policy")
    either_death = policy_field(bool, doc="Cut the income when either dies; otherwise only when the first life does")
    form = policy_field(str, default="", doc="LIFE_ONLY, LIFE_CERTAIN, CASH_REFUND or INSTALLMENT_REFUND")
    return_on_death = policy_field(bool, doc="Return the premiums on a death before the income starts")
    certain_years = policy_field(int, doc="Years paid in any case, on LIFE_CERTAIN")
    first_premium = policy_field(float, doc="Paid at issue")
    later_premium = policy_field(float)
    later_month = policy_field(int, doc="Month of the later premium")
    income_month = policy_field(int, doc="Month the income starts, as chosen at issue")
    payments_per_year = policy_field(int, doc="12, 4, 2 or 1")
    in_advance = policy_field(bool, doc="Pay at the start of a period, not at its end")
    yearly_increase = policy_field(float, doc="Of the income")
    policy_count = policy_field(float)
    improving_mortality = policy_field(bool, doc="Let the mortality rates improve by calendar year")
    priced_from_table = policy_field(bool, doc="Read the two price factors from tables; otherwise calculate them")
    rate_decimals = policy_field(int, doc="Decimals of the income bought by 1 of premium; -1 does not round")

    # Options. -1 turns each of them off.
    change_month = policy_field(int, doc="Month the start date is changed in")
    new_income_month = policy_field(int)
    advance_month = policy_field(int, doc="Month the next five payments are taken in as well")
    commute_month = policy_field(int, doc="Month guaranteed payments are taken as a lump sum in")
    commute_share = policy_field(float, doc="Share of the guaranteed payments that is taken")

    # ---- Terms -----------------------------------------------------------------------------------
    @property
    def life_months(self) -> int:
        youngest = min(self.issue_age, self.joint_age) if self.joint else self.issue_age
        return 12 * (LAST_AGE - youngest)

    @property
    def months(self) -> int:
        return max(self.life_months, self.income_start + self.guaranteed_months)

    @property
    def payment_interval(self) -> int:
        return 12 // self.payments_per_year

    @property
    def income_start(self) -> int:
        return self.new_income_month if self.change_month >= 0 else self.income_month

    @property
    def later_start(self) -> int:
        # The start date that is known when the later premium is paid.
        return self.new_income_month if 0 <= self.change_month <= self.later_month else self.income_month

    @property
    def total_premium(self) -> float:
        return self.first_premium + self.later_premium

    # ---- Mortality -------------------------------------------------------------------------------
    @property
    def alive(self) -> Annotated[Array[float], Shape(2, MAX_MONTHS)]:
        # The probability that each life is alive at the start of each month.
        out = return_value()
        for life in range(2 if self.joint else 1):
            age = self.issue_age if life == 0 else self.joint_age
            sex = self.sex if life == 0 else self.joint_sex
            share = 1.0
            rate = 0.0
            for month in range(self.life_months + 1):
                out[life, month] = share
                year = month // 12
                if month % 12 == 0:
                    annual = 1.0
                    if age + year < LAST_AGE:
                        annual = self.table_lookup("mortality", sex, age + year, "rate")
                        if self.improving_mortality:
                            improvement = self.table_lookup("improvement", sex, age + year, "rate")
                            annual *= (1.0 - improvement) ** (SALE_YEAR + year - TABLE_YEAR)
                    rate = monthly_rate(min(annual, 1.0))
                share *= 1.0 - rate
        return out

    def any_alive(self, t: int) -> float:
        return either(self.alive[0, t], self.alive[1, t])

    def last_deaths(self, t: int) -> float:
        # The death of the last life ends the policy.
        return either(self.alive[0, t], self.alive[1, t]) - either(self.alive[0, t + 1], self.alive[1, t + 1])

    @property
    def alive_at_start(self) -> float:
        return either(self.alive[0, self.income_start], self.alive[1, self.income_start])

    # ---- Price: the yearly income that one unit of premium buys ----------------------------------
    @property
    def refund_factors(self) -> Annotated[Array[float], Shape(2)]:
        # The price of returning one unit of each premium on a death before the income starts.
        out = return_value()
        if not self.return_on_death:
            return out
        for premium in range(2):
            month = 0 if premium == 0 else self.later_month
            start = self.income_month if premium == 0 else self.later_start
            if self.priced_from_table:
                age = self.issue_age + month // 12
                years = round_half_away((start - month) / 12.0, 0)
                out[premium] = self.table_lookup("refund_factors", self.sex, age, int(years), "factor")
                continue
            now = either(self.alive[0, month], self.alive[1, month])
            total = 0.0
            for begin in range(month, start, REFUND_STEP):
                end = min(begin + REFUND_STEP, start)
                left = either(self.alive[0, begin], self.alive[1, begin]) / now
                right = either(self.alive[0, end], self.alive[1, end]) / now
                total += (left - right) * discount(PRICING_RATE, (begin - month + (end - month)) / 24.0)
            out[premium] = total
        return out

    @property
    def priced_months(self) -> float:
        # Months of income that the price counts as guaranteed. With a refund it is the time until the income has
        # returned the premiums, which depends on the income itself.
        if self.form == "LIFE_CERTAIN":
            return 12.0 * self.certain_years
        if self.form == "LIFE_ONLY":
            return 0.0
        months = 0.0
        for _ in range(PRICING_PASSES):
            income = 0.0
            for premium in range(1 if self.later_premium == 0.0 else 2):
                value = income_value(
                    self.alive[0],
                    self.alive[1],
                    self.survivor_share,
                    self.either_death,
                    self.life_months,
                    self.payment_interval,
                    self.in_advance,
                    self.income_month if premium == 0 else self.later_start,
                    months,
                    PRICING_RATE,
                    0 if premium == 0 else self.later_month,
                )
                amount = self.first_premium if premium == 0 else self.later_premium
                income += amount * (1.0 - PRICING_LOAD - self.refund_factors[premium]) / value
            months = 12.0 * self.total_premium / income
        return months

    @property
    def income_factor(self) -> float:
        # The value, when the income starts, of an income of 1 a year.
        age = self.issue_age + self.income_start // 12
        return self.table_lookup("income_factors", self.sex, age, self.form, "factor")

    @property
    def income_rates(self) -> Annotated[Array[float], Shape(2)]:
        out = return_value()
        for premium in range(1 if self.later_premium == 0.0 else 2):
            month = 0 if premium == 0 else self.later_month
            start = self.income_month if premium == 0 else self.later_start
            if self.priced_from_table:
                value = discount(PRICING_RATE, (start - month) / 12.0)
                value *= self.alive[0, start] / self.alive[0, month]
                value *= self.income_factor
            else:
                value = income_value(
                    self.alive[0],
                    self.alive[1],
                    self.survivor_share,
                    self.either_death,
                    self.life_months,
                    self.payment_interval,
                    self.in_advance,
                    start,
                    self.priced_months,
                    PRICING_RATE,
                    month,
                )
            rate = (1.0 - PRICING_LOAD - self.refund_factors[premium]) / value
            out[premium] = rate if self.rate_decimals < 0 else round_half_away(rate, self.rate_decimals)
        return out

    @property
    def start_change_factor(self) -> float:
        # Keeps the value of the income the same when its start date moves.
        if self.change_month < 0:
            return 1.0
        old = income_value(
            self.alive[0],
            self.alive[1],
            self.survivor_share,
            self.either_death,
            self.life_months,
            self.payment_interval,
            self.in_advance,
            self.income_month,
            self.priced_months,
            START_CHANGE_RATE,
            self.change_month,
        )
        new = income_value(
            self.alive[0],
            self.alive[1],
            self.survivor_share,
            self.either_death,
            self.life_months,
            self.payment_interval,
            self.in_advance,
            self.new_income_month,
            self.priced_months,
            START_CHANGE_RATE,
            self.change_month,
        )
        return old / new

    @property
    def yearly_income(self) -> float:
        # In the first year of income.
        first = self.first_premium * self.income_rates[0]
        later = self.later_premium * self.income_rates[1]
        if self.change_month <= self.later_month:
            return first * self.start_change_factor + later
        return (first + later) * self.start_change_factor

    # ---- Income per policy -----------------------------------------------------------------------
    def scheduled(self, t: int) -> float:
        # The payment in month t if it is paid in full.
        month = t - self.income_start
        if month < 0 or (month if self.in_advance else month + 1) % self.payment_interval != 0:
            return 0.0
        return self.yearly_income / self.payments_per_year * (1.0 + self.yearly_increase) ** (month // 12)

    def scheduled_total(self, t: int) -> float:
        if t == 0:
            return self.scheduled(t)
        return self.scheduled_total(t - 1) + self.scheduled(t)

    @property
    def guaranteed_months(self) -> int:
        if self.form == "LIFE_CERTAIN":
            return 12 * self.certain_years
        if self.form != "INSTALLMENT_REFUND":
            return 0
        # Until the payments add up to the premiums.
        total = 0.0
        month = 0 if self.in_advance else self.payment_interval - 1
        while self.income_start + month <= self.life_months:
            total += self.yearly_income / self.payments_per_year * (1.0 + self.yearly_increase) ** (month // 12)
            if total >= self.total_premium:
                return month + 1
            month += self.payment_interval
        return max(0, self.life_months - self.income_start)

    def guaranteed(self, t: int) -> bool:
        return self.income_start <= t < self.income_start + self.guaranteed_months

    def life_share(self, t: int) -> float:
        # The expected share of a payment in month t that depends on who is alive.
        if t < self.income_start:
            return 0.0
        month = t if self.in_advance else t + 1
        if not self.joint:
            return self.alive[0, month]
        return income_share(self.alive[0, month], self.alive[1, month], self.survivor_share, self.either_death)

    def payment_share(self, t: int) -> float:
        if self.guaranteed(t):
            return max(self.alive_at_start, self.life_share(t))
        return max(0.0, self.life_share(t))

    def advance(self, t: int) -> float:
        # The payments of the next months, taken now.
        if self.advance_month < 0 or t != self.advance_month:
            return 0.0
        total = 0.0
        for month in range(t + 1, t + ADVANCE_MONTHS):
            share = self.life_share(t)
            if self.guaranteed(month):
                share = max(self.alive_at_start, share)
            total += self.scheduled(month) * share
        return total

    def regular_payment(self, t: int) -> float:
        # Nothing is due in the months that were taken early.
        if 0 <= self.advance_month < t < self.advance_month + ADVANCE_MONTHS:
            return 0.0
        return self.scheduled(t)

    def commuted_value(self, t: int) -> float:
        # Guaranteed payments taken as a lump sum.
        if self.commute_month < 0 or t != self.commute_month:
            return 0.0
        total = 0.0
        for month in range(max(t, self.income_start), self.income_start + self.guaranteed_months):
            total += self.scheduled(month) * discount(PRICING_RATE + COMMUTE_MARGIN, (month - t) / 12.0)
        return total * self.commute_share

    @property
    def alive_at_commutation(self) -> float:
        if self.commute_month < 0:
            return 0.0
        return either(self.alive[0, self.commute_month], self.alive[1, self.commute_month])

    def refund(self, t: int) -> float:
        # What the income so far has not returned of the premiums, in cash on the last death.
        if self.form != "CASH_REFUND" or t < self.income_start:
            return 0.0
        if self.in_advance:
            return max(0.0, self.total_premium - self.scheduled_total(t))
        return max(0.0, self.total_premium - (self.scheduled_total(t - 1) if t > 0 else 0.0))

    # ---- Cash flows ------------------------------------------------------------------------------
    def in_force(self, t: int) -> float:
        return self.policy_count * self.any_alive(t)

    def premiums(self, t: int) -> float:
        amount = self.first_premium if t == 0 else 0.0
        if t == self.later_month:
            amount += self.later_premium
        return self.policy_count * amount * self.any_alive(t)

    def annuity_payments(self, t: int) -> float:
        # The part of the payments that was taken as a lump sum is no longer paid to those who took it.
        payment = self.regular_payment(t)
        took = self.alive_at_commutation if 0 <= self.commute_month <= t and self.guaranteed(t) else 0.0
        paid = payment * (self.payment_share(t) - took) + payment * (1.0 - self.commute_share) * took
        return self.policy_count * paid + self.policy_count * self.advance(t)

    def death_claims(self, t: int) -> float:
        if not self.return_on_death or t >= self.income_start:
            return 0.0
        paid = self.first_premium + (self.later_premium if t >= self.later_month else 0.0)
        return self.policy_count * self.last_deaths(t) * paid

    def refund_claims(self, t: int) -> float:
        return self.policy_count * self.last_deaths(t) * self.refund(t)

    def commutations(self, t: int) -> float:
        return self.policy_count * self.any_alive(t) * self.commuted_value(t)

    def expenses(self, t: int) -> float:
        return MAINTENANCE_COST / 12.0 * (1.0 + INFLATION) ** (t // 12) * self.in_force(t)

    def claims(self, t: int) -> float:
        return self.death_claims(t) + self.refund_claims(t)

    def net_cash_flow(self, t: int) -> float:
        return self.premiums(t) - (self.annuity_payments(t) + self.claims(t) + self.commutations(t) + self.expenses(t))
