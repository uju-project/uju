"""A Korean immediate annuity: cash flows by month from a single premium to the last payment.

There are three kinds. LIFE pays as long as the annuitant lives, and at least for a guaranteed number of years. CERTAIN
pays for a fixed number of years whether or not the annuitant lives. INHERITANCE pays only the interest for a fixed number
of years and returns the whole premium at the end, or the account value and a death benefit to the heirs before it.

`t` counts policy months, and the valuation date is the issue date. The premium comes in at the start of month 0, and
payments, claims and surrenders fall at the end of a month.

Ported from the krlib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value

__version__ = "0.1"

LAST_AGE = 110  # in the mortality table
MAX_YEARS = 71  # from the youngest age in the mortality table, 40, to the last

# Shares of the premium.
ACQUISITION_CHARGE = 0.022
ADMINISTRATION_CHARGE = 0.013
RISK_CHARGE = 0.0147  # pays for the death benefit; not on LIFE, which has none
DEATH_BENEFIT = 0.1
COMMISSION = 0.02
ACQUISITION_COST = 0.015

PAYMENT_COST = 0.008  # of each payment


def monthly_rate(annual: float) -> float:
    """The monthly rate that compounds to an annual decrement in twelve months."""
    return 1.0 - (1.0 - annual) ** (1.0 / 12.0)


def monthly_mortality(annual: float, t: int) -> float:
    """As `monthly_rate`, but a certain death is spread evenly over the twelve months of its year."""
    if annual >= 1.0:
        return 1.0 / (12 - t % 12)
    return monthly_rate(annual)


def guaranteed_rate(year: int) -> float:
    """The lowest crediting rate, by policy year."""
    if year < 5:
        return 0.0125
    return 0.01 if year < 10 else 0.0075


def value_of_payments(months: int, rate: float) -> float:
    """The value now of 1 at the end of each of the next months."""
    if rate == 0.0:
        return float(months)
    return (1.0 - (1.0 + rate) ** (-months)) / rate


def value_of_savings(months: int, rate: float) -> float:
    """The value after the next months of 1 saved at the end of each."""
    if rate == 0.0:
        return float(months)
    return ((1.0 + rate) ** months - 1.0) / rate


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=(
            "in_force",
            "premiums",
            "annuity_payments",
            "death_claims",
            "surrender_claims",
            "maturity_claims",
            "commissions",
            "expenses",
            "net_cash_flow",
            "account_value",
            "payment",
        ),
        calc_end="months",
    )

    # ---- Policy data: one row of data/policies/*.parquet -----------------------------------------
    kind = policy_field(str, doc="LIFE, INHERITANCE or CERTAIN")
    sex = policy_field(str, doc="M or F")
    issue_age = policy_field(int)
    single_premium = policy_field(float)
    term = policy_field(int, doc="Years of payments; on LIFE the guaranteed years")
    keeps_back = policy_field(
        bool, doc="INHERITANCE only: keep back part of the interest so that the account grows back to the premium"
    )
    declared_rate = policy_field(float, doc="Crediting rate a year, before the guaranteed rate")
    lapse_rate = policy_field(float, doc="Yearly rate of surrender; LIFE cannot be surrendered")
    policy_count = policy_field(float)

    # ---- Terms -----------------------------------------------------------------------------------
    @property
    def years(self) -> int:
        if self.kind == "LIFE":
            return max(self.term, LAST_AGE - self.issue_age + 1)
        return self.term

    @property
    def months(self) -> int:
        return 12 * self.years

    @property
    def term_months(self) -> int:
        return 12 * self.term

    # ---- Assumptions -----------------------------------------------------------------------------
    @property
    def mortality(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # Annual rates of the table, one for each policy year.
        out = return_value()
        for year in range(self.years):
            put(out, year, self.table_lookup("mortality", self.sex, self.issue_age + year, "rate"))
        return out

    def death_rate(self, t: int) -> float:
        return monthly_mortality(at(self.mortality, t // 12), t)

    def surrender_rate(self, t: int) -> float:
        # Nobody surrenders in the last year.
        if self.kind == "LIFE" or t >= self.months - 12:
            return 0.0
        return monthly_rate(self.lapse_rate)

    def crediting_rate(self, t: int) -> float:
        annual = max(self.declared_rate, guaranteed_rate(t // 12))
        return (1.0 + annual) ** (1.0 / 12.0) - 1.0

    # ---- Payment per policy ----------------------------------------------------------------------
    @property
    def risk_charge(self) -> float:
        return 0.0 if self.kind == "LIFE" else RISK_CHARGE

    @property
    def invested_premium(self) -> float:
        return self.single_premium * (1.0 - (ACQUISITION_CHARGE + ADMINISTRATION_CHARGE) - self.risk_charge)

    @property
    def life_payment(self) -> float:
        # Level for life, set at issue from the crediting rate and the table's mortality.
        discount = 1.0 / (1.0 + max(self.declared_rate, guaranteed_rate(0))) ** (1.0 / 12.0)
        alive = 1.0
        value = 0.0
        for month in range(self.months):
            alive *= 1.0 - monthly_mortality(at(self.mortality, month // 12), month)
            value += discount ** (month + 1) * (1.0 if month < self.term_months else alive)
        return self.invested_premium / value

    def kept_back(self, t: int) -> float:
        if self.kind != "INHERITANCE" or not self.keeps_back:
            return 0.0
        missing = self.single_premium - self.account_value(t)
        return missing / value_of_savings(self.term_months - t, self.crediting_rate(t))

    def payment(self, t: int) -> float:
        if self.kind == "LIFE":
            return self.life_payment
        if self.kind == "CERTAIN":
            return self.account_value(t) / value_of_payments(self.term_months - t, self.crediting_rate(t))
        return self.account_value(t) * self.crediting_rate(t) - self.kept_back(t)

    def account_value(self, t: int) -> float:
        # At the start of the month.
        return self.invested_premium if t == 0 else self.closing_value(t - 1)

    def closing_value(self, t: int) -> float:
        return self.account_value(t) * (1.0 + self.crediting_rate(t)) - self.payment(t)

    # ---- Number of policies ----------------------------------------------------------------------
    def living(self, t: int) -> float:
        # As if nobody surrendered.
        return self.policy_count if t == 0 else self.survivors(t - 1)

    def survivors(self, t: int) -> float:
        return self.living(t) * (1.0 - self.death_rate(t))

    def persisting(self, t: int) -> float:
        # The share that stays, as if nobody died.
        return 1.0 if t == 0 else self.stayers(t - 1)

    def stayers(self, t: int) -> float:
        return self.persisting(t) * (1.0 - self.surrender_rate(t))

    def in_force(self, t: int) -> float:
        if self.kind == "LIFE":
            return max(self.living(t), self.policy_count if t < self.term_months else 0.0)
        if self.kind == "CERTAIN":
            return self.policy_count * self.persisting(t)
        return self.living(t) * self.persisting(t)

    def paid(self, t: int) -> float:
        # Policies that get the payment of month t.
        if self.kind == "LIFE":
            return max(self.survivors(t), self.policy_count if t < self.term_months else 0.0)
        if self.kind == "CERTAIN":
            return self.in_force(t)
        return self.in_force(t) * (1.0 - self.death_rate(t))

    def deaths(self, t: int) -> float:
        return self.living(t) * self.persisting(t) * self.death_rate(t)

    def surrenders(self, t: int) -> float:
        if self.kind == "CERTAIN":
            return self.in_force(t) * self.surrender_rate(t)
        return self.survivors(t) * self.persisting(t) * self.surrender_rate(t)

    # ---- Cash flows ------------------------------------------------------------------------------
    def premiums(self, t: int) -> float:
        return self.single_premium * self.policy_count if t == 0 else 0.0

    def annuity_payments(self, t: int) -> float:
        return self.payment(t) * self.paid(t)

    def death_claims(self, t: int) -> float:
        if self.kind == "LIFE":
            return 0.0
        benefit = DEATH_BENEFIT * self.single_premium
        if self.kind == "INHERITANCE":
            benefit += self.closing_value(t)
        return self.deaths(t) * benefit

    def surrender_claims(self, t: int) -> float:
        if self.kind == "LIFE":
            return 0.0
        return self.surrenders(t) * max(self.closing_value(t), 0.0)

    def maturity_claims(self, t: int) -> float:
        if self.kind != "INHERITANCE" or t != self.months - 1:
            return 0.0
        return self.survivors(t) * self.stayers(t) * self.single_premium

    def commissions(self, t: int) -> float:
        return self.single_premium * COMMISSION * self.policy_count if t == 0 else 0.0

    def expenses(self, t: int) -> float:
        cost = PAYMENT_COST * self.payment(t) * self.paid(t)
        if t == 0:
            cost += self.single_premium * ACQUISITION_COST * self.policy_count
        return cost

    def net_cash_flow(self, t: int) -> float:
        claims = self.death_claims(t) + self.surrender_claims(t) + self.maturity_claims(t)
        return self.premiums(t) - self.annuity_payments(t) - claims - self.commissions(t) - self.expenses(t)
