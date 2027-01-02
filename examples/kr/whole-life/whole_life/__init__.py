"""A Korean whole life policy: cash flows by month from issue to the end of the mortality table.

Premiums are level and paid for a fixed number of years, and the death benefit is level for life. What makes the product
Korean is the surrender value. On the low and no surrender value forms it is only a fraction of the standard form's while
premiums are paid, and it steps up to the full value on the day they are paid up.

`t` counts policy months, and the valuation date is the issue date. Premiums and expenses fall at the start of a month,
claims and surrenders at its end. Per-policy values such as `account_value(t)` are those at the end of month `t`.

Ported from the krlib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value

__version__ = "0.1"

MAX_YEARS = 101  # from the youngest age in the mortality table, 15, to the last, 115

PRICING_RATE = 0.025  # a year
CREDITING_FLOOR = 0.0075  # the lowest rate a linked policy is credited with
LOAN_MARGIN = 0.015  # the loan rate is the crediting rate plus this
LOAN_LIMIT = 0.8  # of the surrender value

# The law caps the surrender charge, at one net annual premium priced for 20 years of payment plus 1 % of the death
# benefit, and ends it after seven years. This model charges the cap.
CAP_PAY_YEARS = 20
CAP_FACE_RATE = 0.01
CHARGE_YEARS = 7

FIRST_COMMISSION_SHARE = 0.65  # of the acquisition cost, and at most one annual premium
RENEWAL_COMMISSION_RATE = 0.03
MAINTENANCE_COST = 5000.0  # a month
MAINTENANCE_RATE = 0.02  # of the premium
CLAIM_COST = 300000.0
INFLATION = 0.02

BONUS_LAPSE = 0.3  # the share of policies that surrender when a persistency bonus is paid


def monthly_rate(annual: float) -> float:
    """The monthly rate that compounds to an annual decrement in twelve months."""
    return 1.0 - (1.0 - annual) ** (1.0 / 12.0)


def monthly_interest(annual: float) -> float:
    return (1.0 + annual) ** (1.0 / 12.0) - 1.0


def monthly_mortality(annual: float, t: int) -> float:
    """As `monthly_rate`, but a certain death is spread evenly over the twelve months of its year."""
    if annual >= 1.0:
        return 1.0 / (12 - t % 12)
    return monthly_rate(annual)


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=(
            "in_force",
            "premiums",
            "death_claims",
            "surrender_claims",
            "reduction_claims",
            "claim_expenses",
            "expenses",
            "commissions",
            "net_cash_flow",
            "account_value",
            "surrender_charge",
            "standard_value",
            "surrender_value",
            "premiums_paid",
            "refund_ratio",
            "loan",
        ),
        calc_end="months",
    )

    # ---- Policy data: one row of data/policies/*.parquet -----------------------------------------
    sex = policy_field(str, default="", doc="M or F")
    issue_age = policy_field(int)
    face_amount = policy_field(float, doc="Death benefit")
    annual_premium = policy_field(float)
    pay_term = policy_field(int, doc="Years premiums are paid; 0 is for life")
    value_ratio = policy_field(float, doc="Surrender value while premiums are paid, as a share of the standard form's")
    rate_basis = policy_field(str, default="", doc="FIXED credits the pricing rate, LINKED the declared rate")
    declared_rate = policy_field(float)
    lapse_basis = policy_field(str, default="", doc="A row of the lapse table")
    mortality_factor = policy_field(float, doc="Expected deaths over the table's")
    policy_count = policy_field(float)

    # Options. Zero turns each of them off.
    waiver_rate = policy_field(float, doc="Yearly rate of disability, after which premiums are waived")
    loan_year = policy_field(int, doc="Policy year a loan is taken at the start of; 2 or later")
    loan_use = policy_field(float, doc="Share of the loan limit that is taken")
    bonus_rate = policy_field(float, doc="Bonus when paid up, as a share of the premiums paid")
    reduction_year = policy_field(int, doc="Policy year the cover is reduced at the end of")
    reduction_ratio = policy_field(float, doc="Share of the cover given up")
    reinstatement_rate = policy_field(float, doc="Share of lapsed policies that come back a year later")

    # ---- Terms -----------------------------------------------------------------------------------
    @property
    def years(self) -> int:
        # The last year is the one at the last age of the mortality table, where the rate is 1.
        last_age = int(self.table_lookup("last_age", self.sex, "age"))
        return last_age - self.issue_age + 1

    @property
    def months(self) -> int:
        return 12 * self.years

    @property
    def pay_years(self) -> int:
        return self.pay_term if self.pay_term > 0 else self.years

    @property
    def pay_months(self) -> int:
        return 12 * self.pay_years

    # ---- Assumptions -----------------------------------------------------------------------------
    @property
    def mortality(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # Annual rates of the table, one for each policy year.
        out = return_value()
        for year in range(self.years):
            put(out, year, self.table_lookup("mortality", self.sex, self.issue_age + year, "rate"))
        return out

    @property
    def first_lapse_rate(self) -> float:
        return self.table_lookup("lapse", self.lapse_basis, "first_year")

    @property
    def paid_up_lapse_rate(self) -> float:
        return self.table_lookup("lapse", self.lapse_basis, "paid_up")

    @property
    def later_lapse_rate(self) -> float:
        return self.table_lookup("lapse", self.lapse_basis, "later")

    @property
    def crediting_rate(self) -> float:
        if self.rate_basis == "LINKED":
            return max(self.declared_rate, CREDITING_FLOOR)
        return PRICING_RATE

    @property
    def crediting_rate_m(self) -> float:
        return monthly_interest(self.crediting_rate)

    @property
    def loan_rate_m(self) -> float:
        return monthly_interest(self.crediting_rate + LOAN_MARGIN)

    @property
    def waiver_rate_m(self) -> float:
        return monthly_rate(self.waiver_rate)

    def table_death_rate(self, t: int) -> float:
        return monthly_mortality(at(self.mortality, t // 12), t)

    def death_rate(self, t: int) -> float:
        annual = at(self.mortality, t // 12)
        if annual < 1.0:
            annual = min(annual * self.mortality_factor, 1.0)
        return monthly_mortality(annual, t)

    def lapse_rate(self, t: int) -> float:
        # Falls on a log-linear path from the first year's rate to the rate of the last premium year.
        year = t // 12
        if year >= self.pay_years:
            annual = self.later_lapse_rate
        elif self.pay_years == 1:
            annual = self.paid_up_lapse_rate
        else:
            ratio = self.paid_up_lapse_rate / self.first_lapse_rate
            annual = self.first_lapse_rate * ratio ** (year / (self.pay_years - 1))
        rate = monthly_rate(annual)
        if self.bonus_rate > 0.0 and self.pay_term > 0 and t == self.pay_months - 1:
            rate += BONUS_LAPSE
        return min(rate, 1.0)

    # ---- Net premium and the cap on the surrender charge -----------------------------------------
    @property
    def net_premium(self) -> float:
        # The monthly premium that pays for the death benefit at the pricing rate and the table's mortality.
        discount = 1.0 / (1.0 + monthly_interest(PRICING_RATE))
        benefit = 0.0
        annuity = 0.0
        for month in range(self.months - 1, -1, -1):
            death = monthly_mortality(at(self.mortality, month // 12), month)
            benefit = discount * (death + (1.0 - death) * benefit)
            if month < self.pay_months:
                annuity = 1.0 + discount * (1.0 - death) * annuity
        return self.face_amount * benefit / annuity

    @property
    def charge_cap(self) -> float:
        discount = 1.0 / (1.0 + PRICING_RATE)
        benefit = 0.0
        annuity = 0.0
        for year in range(self.years - 1, -1, -1):
            death = at(self.mortality, year)
            benefit = discount * (death + (1.0 - death) * benefit)
            if year < CAP_PAY_YEARS:
                annuity = 1.0 + discount * (1.0 - death) * annuity
        return self.face_amount * benefit / annuity + CAP_FACE_RATE * self.face_amount

    # ---- Values per policy, at the end of month t ------------------------------------------------
    def cover_ratio(self, t: int) -> float:
        # What is left of the cover after a reduction.
        if self.reduction_year > 0 and t >= 12 * self.reduction_year:
            return 1.0 - self.reduction_ratio
        return 1.0

    def full_account_value(self, t: int) -> float:
        # As if the cover were never reduced.
        if t >= self.months - 1:
            return 0.0
        death = self.table_death_rate(t)
        value = self.full_account_value(t - 1) if t > 0 else 0.0
        if t < self.pay_months:
            value += self.net_premium
        return (value * (1.0 + self.crediting_rate_m) - death * self.face_amount) / (1.0 - death)

    def account_value(self, t: int) -> float:
        return self.full_account_value(t) * self.cover_ratio(t)

    def surrender_charge(self, t: int) -> float:
        charge_months = 12 * min(self.pay_years, CHARGE_YEARS)
        return self.charge_cap * max(0.0, 1.0 - (t + 1) / charge_months) * self.cover_ratio(t)

    def standard_value(self, t: int) -> float:
        # The surrender value of the standard form.
        return max(0.0, self.account_value(t) - self.surrender_charge(t))

    def surrender_value(self, t: int) -> float:
        # The step from value_ratio to 1 is at the end of the last premium month. Nothing is paid up on a policy whose
        # premiums are for life.
        if self.pay_term == 0 or t < self.pay_months - 1:
            return self.value_ratio * self.standard_value(t)
        return self.standard_value(t) + self.bonus_rate * self.premiums_paid(t)

    def premium(self, t: int) -> float:
        if t >= self.pay_months:
            return 0.0
        return self.annual_premium / 12.0 * self.cover_ratio(t)

    def premiums_paid(self, t: int) -> float:
        if t == 0:
            return self.premium(t)
        return self.premiums_paid(t - 1) + self.premium(t)

    def refund_ratio(self, t: int) -> float:
        return self.surrender_value(t) / self.premiums_paid(t)

    def loan(self, t: int) -> float:
        # The balance at the start of the month, before a new loan.
        if t == 0:
            return 0.0
        return (self.loan(t - 1) + self.new_loan(t - 1)) * (1.0 + self.loan_rate_m)

    def new_loan(self, t: int) -> float:
        if t == 0 or t != 12 * (self.loan_year - 1):
            return 0.0
        return self.loan_use * max(0.0, LOAN_LIMIT * self.surrender_value(t - 1) - self.loan(t))

    # ---- Number of policies ----------------------------------------------------------------------
    def paying(self, t: int) -> float:
        # Policies whose premiums are not waived, at the start of the month. After the payment term none is due.
        if t == 0:
            return self.policy_count
        stayed = self.paying(t - 1) - self.newly_waived(t - 1)
        return stayed * (1.0 - self.death_rate(t - 1)) * (1.0 - self.lapse_rate(t - 1)) + self.reinstated(t)

    def newly_waived(self, t: int) -> float:
        if t >= self.pay_months:
            return 0.0
        return self.paying(t) * self.waiver_rate_m

    def waived(self, t: int) -> float:
        if t == 0:
            return 0.0
        stayed = self.waived(t - 1) + self.newly_waived(t - 1)
        return stayed * (1.0 - self.death_rate(t - 1)) * (1.0 - self.lapse_rate(t - 1))

    def in_force(self, t: int) -> float:
        return self.paying(t) + self.waived(t)

    def deaths(self, t: int) -> float:
        return self.in_force(t) * self.death_rate(t)

    def lapses(self, t: int) -> float:
        return self.in_force(t) * (1.0 - self.death_rate(t)) * self.lapse_rate(t)

    def reinstated(self, t: int) -> float:
        if t < 12:
            return 0.0
        return self.reinstatement_rate * self.lapses(t - 12)

    def surrenders(self, t: int) -> float:
        # A policy that comes back a year later was not paid its surrender value.
        if t + 12 >= self.months:
            return self.lapses(t)
        return self.lapses(t) - self.reinstatement_rate * self.lapses(t)

    # ---- Cash flows ------------------------------------------------------------------------------
    def premiums(self, t: int) -> float:
        return self.premium(t) * (self.paying(t) - self.newly_waived(t))

    def death_claims(self, t: int) -> float:
        return max(0.0, self.face_amount * self.cover_ratio(t) - self.loan(t)) * self.deaths(t)

    def surrender_claims(self, t: int) -> float:
        return max(0.0, self.surrender_value(t) - self.loan(t)) * self.surrenders(t)

    def reduction_claims(self, t: int) -> float:
        # The part of the cover given up is paid out like a surrender, to the policies still there after it.
        if self.reduction_year == 0 or t != 12 * self.reduction_year - 1:
            return 0.0
        stayed = self.in_force(t) * (1.0 - self.death_rate(t)) * (1.0 - self.lapse_rate(t))
        return self.reduction_ratio * max(0.0, self.surrender_value(t) - self.loan(t)) * stayed

    def claim_expenses(self, t: int) -> float:
        return CLAIM_COST * self.deaths(t)

    @property
    def first_commission(self) -> float:
        # The acquisition cost is set at the cap on the surrender charge.
        return min(FIRST_COMMISSION_SHARE * self.charge_cap, self.annual_premium)

    def expenses(self, t: int) -> float:
        cost = MAINTENANCE_COST * (1.0 + INFLATION) ** (t // 12) * self.in_force(t)
        if t == 0:
            cost += (self.charge_cap - self.first_commission) * self.in_force(t)
        return cost + MAINTENANCE_RATE * self.premiums(t)

    def commissions(self, t: int) -> float:
        if t == 0:
            return self.first_commission * self.in_force(t)
        if t < 12:
            return 0.0
        return RENEWAL_COMMISSION_RATE * self.premiums(t)

    def net_cash_flow(self, t: int) -> float:
        claims = self.death_claims(t) + self.surrender_claims(t) + self.reduction_claims(t)
        return self.premiums(t) - claims - self.claim_expenses(t) - self.expenses(t) - self.commissions(t)
