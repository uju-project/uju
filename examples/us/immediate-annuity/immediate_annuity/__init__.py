"""A US single premium immediate annuity: cash flows by month from the first payment month to age 120.

The premium is paid once and the income starts in the first month. It lasts for life, for one life or two, and can
have a guarantee: payments for a certain number of years, payments until the premium is returned (INSTALLMENT_REFUND),
or the rest of the premium in cash on death (CASH_REFUND). With two lives the income is cut to a share of itself when
either of them dies, or only when the first one does.

`t` counts months from the annuity date, which is the valuation date. Payments fall at the start of a month or at its
end, by policy. The premium itself is received before the projection starts.

Ported from the uslib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value

__version__ = "0.1"

LAST_AGE = 120  # nobody lives past this age
MAX_YEARS = 81  # from the youngest age in the mortality table, 40, to the last age

ANNUITY_YEAR = 2026  # calendar year of the first payment
TABLE_YEAR = 2012  # of the mortality table; rates improve every year after it
MORTALITY_FACTOR = 1.084  # expected deaths over the table's

MAINTENANCE_COST = 60.0  # a year
INFLATION = 0.025


def monthly_rate(annual: float) -> float:
    """The monthly rate that compounds to an annual decrement in twelve months."""
    return 1.0 - (1.0 - annual) ** (1.0 / 12.0)


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=(
            "in_force",
            "annuity_payments",
            "refund_claims",
            "expenses",
            "net_cash_flow",
            "any_alive",
            "payment_share",
        ),
        calc_end="months",
    )

    # ---- Policy data: one row of data/policies/*.parquet -----------------------------------------
    form = policy_field(str, default="", doc="LIFE_ONLY, LIFE_CERTAIN, CERTAIN_ONLY, CASH_REFUND or INSTALLMENT_REFUND")
    premium = policy_field(float)
    yearly_income = policy_field(float, doc="In the first year")
    age = policy_field(int)
    sex = policy_field(str, default="", doc="M or F")
    joint = policy_field(bool, doc="Pay for a second life too")
    joint_age = policy_field(int)
    joint_sex = policy_field(str, default="", doc="M or F")
    survivor_share = policy_field(float, doc="Share of the income that is left after a death, on a joint policy")
    either_death = policy_field(bool, doc="Cut the income when either dies; otherwise only when the first life does")
    certain_months = policy_field(int, doc="Months paid in any case, on the CERTAIN forms")
    payments_per_year = policy_field(int, doc="12, 4, 2 or 1")
    in_advance = policy_field(bool, doc="Pay at the start of a period, not at its end")
    yearly_increase = policy_field(float, doc="Of the income")
    policy_count = policy_field(float)
    fixed_deaths = policy_field(bool, doc="Use the two death months below, not the mortality table")
    death_month = policy_field(int, doc="-1 is never")
    joint_death_month = policy_field(int, doc="-1 is never")

    # ---- Terms -----------------------------------------------------------------------------------
    @property
    def life_months(self) -> int:
        youngest = min(self.age, self.joint_age) if self.joint else self.age
        return 12 * (LAST_AGE - youngest)

    @property
    def months(self) -> int:
        return max(self.life_months, self.guaranteed_months)

    @property
    def payment_interval(self) -> int:
        return 12 // self.payments_per_year

    # ---- Mortality -------------------------------------------------------------------------------
    @property
    def death_rates(self) -> Annotated[Array[float], Shape(2, MAX_YEARS)]:
        # Monthly, for each life and year.
        out = return_value()
        for life in range(2 if self.joint else 1):
            age = self.age if life == 0 else self.joint_age
            sex = self.sex if life == 0 else self.joint_sex
            for year in range(MAX_YEARS):
                annual = 1.0
                if age + year < LAST_AGE:
                    improvement = self.table_lookup("improvement", sex, age + year, "rate")
                    annual = self.table_lookup("mortality", sex, age + year, "rate")
                    annual *= (1.0 - improvement) ** (ANNUITY_YEAR + year - TABLE_YEAR)
                out[life, year] = monthly_rate(min(MORTALITY_FACTOR * annual, 1.0))
        return out

    def alive_after(self, t: int) -> Annotated[Array[float], Shape(2)]:
        # The probability that each life is alive at the end of month t.
        out = return_value()
        for life in range(2 if self.joint else 1):
            if self.fixed_deaths:
                death_month = self.death_month if life == 0 else self.joint_death_month
                out[life] = 0.0 if 0 <= death_month <= t else 1.0
            else:
                before = self.alive_after(t - 1)[life] if t > 0 else 1.0
                out[life] = before * (1.0 - self.death_rates[life, min(t // 12, MAX_YEARS - 1)])
        return out

    def any_alive(self, t: int) -> float:
        # At the end of month t.
        first = self.alive_after(t)[0]
        second = self.alive_after(t)[1]
        return first + second - first * second

    def last_deaths(self, t: int) -> float:
        # The death of the last life ends the annuity.
        return (self.any_alive(t - 1) if t > 0 else 1.0) - self.any_alive(t)

    # ---- Payments per policy ---------------------------------------------------------------------
    @property
    def incomes(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        out = return_value()
        income = self.yearly_income
        for year in range(MAX_YEARS):
            put(out, year, income)
            income *= 1.0 + self.yearly_increase
        return out

    def scheduled(self, t: int) -> float:
        # The payment in month t if it is paid in full.
        month = t if self.in_advance else t + 1
        if month % self.payment_interval != 0:
            return 0.0
        return at(self.incomes, t // 12) / self.payments_per_year

    def scheduled_total(self, t: int) -> float:
        if t == 0:
            return self.scheduled(t)
        return self.scheduled_total(t - 1) + self.scheduled(t)

    @property
    def guaranteed_months(self) -> int:
        if self.form == "LIFE_CERTAIN" or self.form == "CERTAIN_ONLY":
            return self.certain_months
        if self.form != "INSTALLMENT_REFUND":
            return 0
        # Until the payments add up to the premium.
        total = 0.0
        month = 1 if self.in_advance else self.payment_interval
        while month <= self.life_months:
            total += at(self.incomes, (month - 1) // 12) / self.payments_per_year
            if total >= self.premium:
                return month
            month += self.payment_interval
        return self.life_months

    def payment(self, t: int) -> float:
        if self.form == "INSTALLMENT_REFUND" and t == self.guaranteed_months - 1:
            # The last guaranteed payment is only what is left of the premium.
            return max(0.0, self.premium - (self.scheduled_total(t - 1) if t > 0 else 0.0))
        return self.scheduled(t)

    def life_share(self, t: int) -> float:
        # The expected share of a payment in month t that depends on who is alive.
        if self.form == "CERTAIN_ONLY":
            return 0.0
        month = t - 1 if self.in_advance else t
        first = self.alive_after(month)[0] if month >= 0 else 1.0
        if not self.joint:
            return first
        second = self.alive_after(month)[1] if month >= 0 else 1.0
        if self.either_death:
            return first * second + self.survivor_share * (first + second - 2.0 * first * second)
        return first + self.survivor_share * (1.0 - first) * second

    def payment_share(self, t: int) -> float:
        return 1.0 if t < self.guaranteed_months else self.life_share(t)

    def refund(self, t: int) -> float:
        # What the payments so far have not returned of the premium, in cash on the last death.
        if self.form != "CASH_REFUND":
            return 0.0
        if self.in_advance:
            return max(0.0, self.premium - self.scheduled_total(t))
        return max(0.0, self.premium - (self.scheduled_total(t - 1) if t > 0 else 0.0))

    # ---- Cash flows ------------------------------------------------------------------------------
    def in_force(self, t: int) -> float:
        # Policies that still pay, or may pay, after month t.
        if t < self.guaranteed_months:
            return self.policy_count
        return 0.0 if self.form == "CERTAIN_ONLY" else self.policy_count * self.any_alive(t)

    def annuity_payments(self, t: int) -> float:
        return self.policy_count * self.payment(t) * self.payment_share(t)

    def refund_claims(self, t: int) -> float:
        return self.policy_count * self.last_deaths(t) * self.refund(t)

    def expenses(self, t: int) -> float:
        return MAINTENANCE_COST / 12.0 * (1.0 + INFLATION) ** (t // 12) * self.in_force(t)

    def net_cash_flow(self, t: int) -> float:
        return -(self.annuity_payments(t) + self.refund_claims(t) + self.expenses(t))
