"""US universal life: cash flows by month from the valuation date to the end of the mortality table.

Premiums go into an account that earns interest. Every month the insurer takes a fee and the cost of insurance out of
it, which is charged on the part of the death benefit that the account does not cover. The death benefit is the face
amount (LEVEL) or the face amount plus the account value (INCREASING), and never less than a multiple of the account
value, so that the policy counts as life insurance for tax. A surrender pays the account value less a surrender charge.

`t` counts months from the valuation date. A policy can be in force for some time by then, and policy years are counted
from its issue. Premiums, charges and expenses fall at the start of a month, interest, claims and surrenders at its end.
Per-policy values such as `account(t)` are those at the end of month `t`.

Ported from the uslib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value

__version__ = "0.1"

LAST_AGE = 120  # of the mortality table
MAX_YEARS = 103  # from the youngest age in the mortality table, 18, to the last

# Yearly interest rates.
CREDITED_RATE = 0.04
GUARANTEED_RATE = 0.02  # also credited on the part of the account that backs a loan
LOAN_RATE = 0.0275

INSURANCE_RATE_FACTOR = 0.6  # the charge for the cost of insurance over the guaranteed one
LAST_RATE_YEAR = 87  # of the insurance_rates table
LAST_PERSISTENCE_YEAR = 16  # the last rows of these two tables hold for all later years
LAST_LAPSE_YEAR = 11

POLICY_FEE = 7.5  # a month
UNIT_FEE = 0.26  # a month for each 1,000 of the face amount
LATER_UNIT_FEE = 0.156
UNIT_FEE_YEARS = 10

SURRENDER_CHARGE = 9.0  # for each 1,000 of the face amount at issue
CHARGE_YEARS = 9  # the surrender charge falls by month to nothing

SHOCK_LAPSE_FACTOR = 2.0  # in the first year without a surrender charge
MAX_LAPSE = 0.35

MAINTENANCE_COST = 75.0  # a year
INFLATION = 0.025
PREMIUM_TAX_RATE = 0.025


def monthly_rate(annual: float) -> float:
    """The monthly rate that compounds to an annual decrement in twelve months."""
    return 1.0 - (1.0 - annual) ** (1.0 / 12.0)


def monthly_interest(annual: float) -> float:
    return (1.0 + annual) ** (1.0 / 12.0) - 1.0


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=(
            "in_force",
            "premiums",
            "death_claims",
            "surrender_claims",
            "expenses",
            "premium_taxes",
            "net_cash_flow",
            "death_benefit",
            "insurance_cost",
            "monthly_charge",
            "account",
            "surrender_charge",
            "surrender_value",
            "loan",
        ),
        calc_end="months",
    )

    # ---- Policy data: one row of data/policies/*.parquet -----------------------------------------
    issue_age = policy_field(int)
    sex = policy_field(str, default="", doc="M or F")
    rate_class = policy_field(str, default="", doc="A class of the rate_classes table")
    face_amount = policy_field(float)
    benefit_form = policy_field(str, default="", doc="LEVEL, or INCREASING to add the account value")
    yearly_premium = policy_field(float, doc="Planned; policyholders pay less of it every year")
    premium_load = policy_field(float, doc="Share of a premium that does not reach the account")
    policy_count = policy_field(float)
    elapsed_months = policy_field(int, doc="Policy months before the valuation date")
    first_account = policy_field(float, doc="Account value on the valuation date")
    first_loan = policy_field(float, doc="Policy loan on the valuation date")

    # ---- Terms -----------------------------------------------------------------------------------
    @property
    def years(self) -> int:
        # From issue.
        return LAST_AGE - self.issue_age + 1

    @property
    def months(self) -> int:
        # From the valuation date.
        return 12 * self.years - self.elapsed_months

    def year(self, t: int) -> int:
        # Whole policy years before month t, counted from issue.
        return (self.elapsed_months + t) // 12

    # ---- Tables: one value for each policy year --------------------------------------------------
    @property
    def death_rates(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        out = return_value()
        factor = self.table_lookup("rate_classes", self.rate_class, "factor")
        for year in range(self.years):
            annual = self.table_lookup("mortality", self.issue_age + year, "rate") * factor
            put(out, year, monthly_rate(min(annual, 1.0)))
        return out

    @property
    def lapse_rates(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        out = return_value()
        for year in range(self.years):
            annual = self.table_lookup("lapse", min(year + 1, LAST_LAPSE_YEAR), "rate")
            if year == CHARGE_YEARS:
                annual *= SHOCK_LAPSE_FACTOR
            put(out, year, monthly_rate(min(MAX_LAPSE, annual)))
        return out

    @property
    def premiums_due(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # A month.
        out = return_value()
        for year in range(self.years):
            share = self.table_lookup("persistence", min(year + 1, LAST_PERSISTENCE_YEAR), "share")
            put(out, year, self.yearly_premium / 12.0 * share)
        return out

    @property
    def insurance_rates(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # A month for each 1,000 at risk, guaranteed.
        out = return_value()
        for year in range(self.years):
            row = min(year + 1, LAST_RATE_YEAR)
            rate = self.table_lookup("insurance_rates", self.sex, self.rate_class, self.issue_age, row, "rate")
            put(out, year, rate)
        return out

    @property
    def corridor(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # The least death benefit, as a multiple of the account value.
        out = return_value()
        for year in range(self.years):
            put(out, year, self.table_lookup("corridor", self.issue_age + year, "factor"))
        return out

    # ---- Account value per policy ----------------------------------------------------------------
    def premium(self, t: int) -> float:
        return at(self.premiums_due, self.year(t))

    def opening_account(self, t: int) -> float:
        # With the premium of the month.
        before = self.first_account if t == 0 else self.account(t - 1)
        return before + self.premium(t) * (1.0 - self.premium_load)

    def death_benefit(self, t: int) -> float:
        account = max(0.0, self.opening_account(t))
        benefit = self.face_amount
        if self.benefit_form == "INCREASING":
            benefit += account
        return max(benefit, at(self.corridor, self.year(t)) * account)

    def at_risk(self, t: int) -> float:
        benefit = self.death_benefit(t) / (1.0 + monthly_interest(GUARANTEED_RATE))
        return max(0.0, benefit - max(0.0, self.opening_account(t)))

    def insurance_cost(self, t: int) -> float:
        return INSURANCE_RATE_FACTOR * at(self.insurance_rates, self.year(t)) / 1000.0 * self.at_risk(t)

    def monthly_charge(self, t: int) -> float:
        fee = UNIT_FEE if self.year(t) < UNIT_FEE_YEARS else LATER_UNIT_FEE
        return POLICY_FEE + fee * (self.face_amount / 1000.0) + self.insurance_cost(t)

    def invested(self, t: int) -> float:
        return self.opening_account(t) - self.monthly_charge(t)

    def interest(self, t: int) -> float:
        loan = self.first_loan if t == 0 else self.loan(t - 1)
        free = self.invested(t) - loan
        return free * monthly_interest(CREDITED_RATE) + loan * monthly_interest(GUARANTEED_RATE)

    def account(self, t: int) -> float:
        # The model keeps a policy in force when its account runs out, and lets the value go below zero.
        return self.invested(t) + self.interest(t)

    def loan(self, t: int) -> float:
        before = self.first_loan if t == 0 else self.loan(t - 1)
        return before * (1.0 + monthly_interest(LOAN_RATE))

    def surrender_charge(self, t: int) -> float:
        years = (self.elapsed_months + t + 1) / 12.0
        return max(0.0, SURRENDER_CHARGE - SURRENDER_CHARGE / CHARGE_YEARS * years) * self.face_amount / 1000.0

    def surrender_value(self, t: int) -> float:
        # After the loan is paid back.
        return max(0.0, max(0.0, self.account(t) - self.surrender_charge(t)) - self.loan(t))

    # ---- Number of policies ----------------------------------------------------------------------
    def in_force(self, t: int) -> float:
        if t == 0:
            return self.policy_count
        return self.in_force(t - 1) - self.deaths(t - 1) - self.lapses(t - 1)

    def death_rate(self, t: int) -> float:
        return at(self.death_rates, self.year(t))

    def lapse_rate(self, t: int) -> float:
        return at(self.lapse_rates, self.year(t))

    def deaths(self, t: int) -> float:
        return self.in_force(t) * self.death_rate(t)

    def lapses(self, t: int) -> float:
        return self.in_force(t) * (1.0 - self.death_rate(t)) * self.lapse_rate(t)

    # ---- Cash flows ------------------------------------------------------------------------------
    def premiums(self, t: int) -> float:
        return self.premium(t) * self.in_force(t)

    def death_claims(self, t: int) -> float:
        loan = self.first_loan if t == 0 else self.loan(t - 1)
        return (self.death_benefit(t) - loan) * self.deaths(t)

    def surrender_claims(self, t: int) -> float:
        return self.surrender_value(t) * self.lapses(t)

    def expenses(self, t: int) -> float:
        return MAINTENANCE_COST / 12.0 * (1.0 + INFLATION) ** self.year(t) * self.in_force(t)

    def premium_taxes(self, t: int) -> float:
        return PREMIUM_TAX_RATE * self.premiums(t)

    def net_cash_flow(self, t: int) -> float:
        claims = self.death_claims(t) + self.surrender_claims(t)
        return self.premiums(t) - claims - self.expenses(t) - self.premium_taxes(t)
