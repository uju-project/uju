"""A Korean term life policy: cash flows by month from issue to the end of cover.

A policy is either level, with one premium for the whole term, or renewable. A renewable policy is priced again at the
attained age each time its term ends, without new underwriting, until an age limit. At each renewal some policyholders
decline. There is no surrender value: a policy that lapses gets nothing.

`t` counts policy months, and the valuation date is the issue date. Premiums and expenses fall at the start of a month,
claims at its end.

Ported from the krlib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value

__version__ = "0.1"

MAX_YEARS = 102  # from the youngest age in the mortality table, 19, to the last, 120

MORTALITY_FACTOR = 0.85  # expected deaths over the table's
PRICING_RATE = 0.025  # a year
PREMIUM_UNIT = 100000000.0  # the death benefit the premium table is per

# Yearly lapse rates: in the first policy year, in the last premium year, and after it.
FIRST_LAPSE_RATE = 0.046
PAID_UP_LAPSE_RATE = 0.001
LATER_LAPSE_RATE = 0.008

# The share of policies that do not renew: a base rate times the jump in premium to the power of the sensitivity.
DECLINE_BASE = 0.2
DECLINE_SENSITIVITY = 0.0
DECLINE_MAX = 0.4

ACQUISITION_COST = 120000.0
MAINTENANCE_COST = 2000.0  # a month
CLAIM_COST = 300000.0
INFLATION = 0.02
FIRST_COMMISSION_RATE = 0.6  # of the first annual premium
RENEWAL_COMMISSION_RATE = 0.03

# The early payment rider pays part of the death benefit when death is expected within a year, less interest and the
# premiums still to come.
EARLY_FULL_LIMIT = 10000000.0  # up to this death benefit all of it can be paid early
EARLY_MAX_SHARE = 0.5
EARLY_CAP = 50000000.0
EARLY_MONTHS = 12
EARLY_TAKE_UP = 0.1  # the share of deaths paid early

WAIVER_RATE = 0.0008  # a year
WAIVER_END_RATE = 0.0  # a year

REINSTATEMENT_RATE = 0.1  # a year
REINSTATEMENT_MONTHS = 36  # a lapsed policy can come back within this time


def monthly_rate(annual: float) -> float:
    """The monthly rate that compounds to an annual decrement in twelve months."""
    return 1.0 - (1.0 - annual) ** (1.0 / 12.0)


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=(
            "in_force",
            "premiums",
            "death_claims",
            "accident_claims",
            "early_claims",
            "maturity_claims",
            "claim_expenses",
            "expenses",
            "commissions",
            "net_cash_flow",
            "deaths",
            "lapses",
            "declines",
            "maturities",
            "reinstated",
            "lapsed_pool",
            "paying",
            "waived",
        ),
        calc_end="months",
    )

    # ---- Policy data: one row of data/policies/*.parquet -----------------------------------------
    sex = policy_field(str, doc="M or F")
    issue_age = policy_field(int)
    renewable = policy_field(bool)
    term = policy_field(int, doc="Years of cover, or of one term of a renewable policy; 0 is cover to expiry_age")
    expiry_age = policy_field(int)
    pay_term = policy_field(int, doc="Years premiums are paid; 0 is for as long as the cover")
    renewal_age_limit = policy_field(int)
    first_term_only = policy_field(bool, doc="Project a renewable policy to its first renewal only")
    face_amount = policy_field(float, doc="Death benefit")
    rate_class = policy_field(str, doc="A class of the rate_classes table")
    form = policy_field(str, doc="PURE, or REFUND to pay all premiums back at maturity")
    accident_benefit = policy_field(bool, doc="Pay the death benefit twice on death by accident")
    premium_waiver = policy_field(bool)
    early_payment = policy_field(bool)
    reinstatement = policy_field(bool)
    policy_count = policy_field(float)

    # ---- Terms -----------------------------------------------------------------------------------
    @property
    def term_years(self) -> int:
        return self.term if self.term > 0 else self.expiry_age - self.issue_age

    @property
    def years(self) -> int:
        if not self.renewable:
            return self.term_years
        years = self.renewal_age_limit - self.issue_age
        return min(years, self.term_years) if self.first_term_only else years

    @property
    def months(self) -> int:
        return 12 * self.years

    @property
    def pay_years(self) -> int:
        return self.pay_term if self.pay_term > 0 else self.years

    @property
    def pay_months(self) -> int:
        return 12 * self.pay_years

    def starts_term(self, t: int) -> bool:
        return t == 0 or (self.renewable and t % (12 * self.term_years) == 0)

    # ---- Premium ---------------------------------------------------------------------------------
    @property
    def mortality(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # Annual rates of the table, one for each policy year.
        out = return_value()
        for year in range(self.years):
            put(out, year, self.table_lookup("mortality", self.sex, self.issue_age + year, "rate"))
        return out

    @property
    def anchor_mean_rate(self) -> float:
        age = int(self.table_lookup("anchors", self.form, self.sex, "age"))
        term = int(self.table_lookup("anchors", self.form, self.sex, "term"))
        total = 0.0
        for year in range(term):
            total += self.table_lookup("mortality", self.sex, age + year, "rate")
        return total / term

    @property
    def mean_rates(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # The table's mean rate over the term that starts in each policy year. Other years are 0.
        out = return_value()
        step = self.term_years
        for first in range(0, self.years, step):
            length = min(step, self.years_to_end - first)
            total = 0.0
            for year in range(first, first + length):
                total += self.table_lookup("mortality", self.sex, self.issue_age + year, "rate")
            put(out, first, total / length)
        return out

    @property
    def years_to_end(self) -> int:
        # The years the cover can last, also when only the first term is projected.
        return self.renewal_age_limit - self.issue_age if self.renewable else self.term_years

    @property
    def table_premiums(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # Monthly premium per PREMIUM_UNIT for the term that starts in each policy year. Where none is published, the
        # anchor premium is scaled by the mean mortality rate.
        out = return_value()
        step = self.term_years
        anchor = self.table_lookup("anchors", self.form, self.sex, "premium")
        for first in range(0, self.years, step):
            length = min(step, self.years_to_end - first)
            age = self.issue_age + first
            rate = self.table_lookup("published_premiums", self.form, self.sex, age, length, "premium", default=0.0)
            if rate == 0.0:
                rate = anchor * at(self.mean_rates, first) / self.anchor_mean_rate
            put(out, first, rate)
        return out

    @property
    def term_premiums(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # Monthly premium of the term that starts in each policy year, rounded to 10 won.
        out = return_value()
        step = self.term_years
        class_ratio = self.table_lookup("rate_classes", self.rate_class, self.sex, "premium_ratio")
        discount = 1.0 / (1.0 + PRICING_RATE)
        for first in range(0, self.years, step):
            length = min(step, self.years_to_end - first)
            paid = max(0, min(first + length, self.pay_years) - first)
            factor = 1.0
            if 0 < paid < length:
                # The same value paid over fewer years.
                factor = (1.0 - discount**length) / (1.0 - discount**paid)
            raw = at(self.table_premiums, first) * class_ratio * factor * self.face_amount / PREMIUM_UNIT
            put(out, first, int(raw / 10.0 + 0.5) * 10)
        return out

    def premium(self, t: int) -> float:
        # The premium of the current term, whether or not it is still due.
        step = self.term_years
        return at(self.term_premiums, t // 12 // step * step)

    def premium_due(self, t: int) -> float:
        return 1.0 if t < self.pay_months else 0.0

    def premiums_paid(self, t: int) -> float:
        if t == 0:
            return self.premium(t)
        return self.premiums_paid(t - 1) + self.premium(t) if t < self.pay_months else self.premiums_paid(t - 1)

    # ---- Assumptions -----------------------------------------------------------------------------
    @property
    def class_mortality_ratio(self) -> float:
        return self.table_lookup("rate_classes", self.rate_class, self.sex, "mortality_ratio")

    def death_rate(self, t: int) -> float:
        return monthly_rate(min(MORTALITY_FACTOR * (at(self.mortality, t // 12) * self.class_mortality_ratio), 1.0))

    @property
    def accident_shares(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # The share of deaths that are by accident, one for each policy year.
        out = return_value()
        for year in range(self.years):
            accident = self.table_lookup("mortality", self.sex, self.issue_age + year, "accident_rate")
            put(out, year, min(accident / at(self.mortality, year), 1.0))
        return out

    def lapse_rate(self, t: int) -> float:
        # Falls on a log-linear path from the first year's rate to the rate of the last premium year.
        year = t // 12
        if year >= self.pay_years:
            annual = LATER_LAPSE_RATE
        elif self.pay_years <= 1:
            annual = PAID_UP_LAPSE_RATE
        else:
            annual = FIRST_LAPSE_RATE * (PAID_UP_LAPSE_RATE / FIRST_LAPSE_RATE) ** (year / (self.pay_years - 1.0))
        return monthly_rate(annual)

    def decline_rate(self, t: int) -> float:
        # At the end of the last month of a term that can be renewed.
        step = self.term_years
        if not self.renewable or (t + 1) % (12 * step) != 0 or t >= self.months - 1:
            return 0.0
        renewal = (t + 1) // 12
        jump = at(self.term_premiums, renewal) / at(self.term_premiums, renewal - step)
        return min(DECLINE_BASE * jump**DECLINE_SENSITIVITY, DECLINE_MAX)

    @property
    def reinstatement_rate_m(self) -> float:
        return monthly_rate(REINSTATEMENT_RATE) if self.reinstatement else 0.0

    # ---- Number of policies ----------------------------------------------------------------------
    def in_force(self, t: int) -> float:
        if t == 0:
            return self.policy_count
        return self.stayed(t - 1) + self.reinstated(t - 1)

    def deaths(self, t: int) -> float:
        return self.in_force(t) * self.death_rate(t)

    def alive(self, t: int) -> float:
        return self.in_force(t) * (1.0 - self.death_rate(t))

    def lapses(self, t: int) -> float:
        return self.alive(t) * self.lapse_rate(t)

    def not_lapsed(self, t: int) -> float:
        return self.alive(t) * (1.0 - self.lapse_rate(t))

    def declines(self, t: int) -> float:
        return self.not_lapsed(t) * self.decline_rate(t)

    def stayed(self, t: int) -> float:
        return self.not_lapsed(t) * (1.0 - self.decline_rate(t))

    def lapsed_pool(self, t: int) -> float:
        # Lapsed policies that can still come back in month t.
        first = max(0, t - REINSTATEMENT_MONTHS)
        return sum(
            self.lapses(month) * (1.0 - self.reinstatement_rate_m) ** (t - 1 - month) for month in range(first, t)
        )

    def reinstated(self, t: int) -> float:
        return self.lapsed_pool(t) * self.reinstatement_rate_m

    def maturities(self, t: int) -> float:
        return self.stayed(t) + self.reinstated(t) if t == self.months - 1 else 0.0

    def waived_share(self, t: int) -> float:
        # A renewal starts again with no premium waived.
        if not self.premium_waiver or t >= self.pay_months or self.starts_term(t):
            return 0.0
        share = self.waived_share(t - 1)
        return share * (1.0 - monthly_rate(WAIVER_END_RATE)) + (1.0 - share) * monthly_rate(WAIVER_RATE)

    def waived(self, t: int) -> float:
        return self.in_force(t) * self.waived_share(t) * self.premium_due(t)

    def paying(self, t: int) -> float:
        return self.in_force(t) * self.premium_due(t) - self.waived(t)

    # ---- Cash flows ------------------------------------------------------------------------------
    def premiums(self, t: int) -> float:
        return self.premium(t) * self.paying(t)

    @property
    def early_share(self) -> float:
        return EARLY_TAKE_UP if self.early_payment else 0.0

    @property
    def early_amount(self) -> float:
        # The part of the death benefit that is paid early.
        if not self.early_payment:
            return 0.0
        if self.face_amount <= EARLY_FULL_LIMIT:
            return self.face_amount
        return min(EARLY_MAX_SHARE * self.face_amount, EARLY_CAP)

    def early_benefit(self, t: int) -> float:
        discount = 1.0 / (1.0 + PRICING_RATE)
        years = EARLY_MONTHS / 12.0
        premiums = EARLY_MONTHS * self.premium(t) * self.early_amount / self.face_amount * self.premium_due(t)
        return self.early_amount * discount**years - premiums * discount ** (years / 2.0)

    def death_claims(self, t: int) -> float:
        return self.face_amount * (1.0 - self.early_share) * self.deaths(t)

    def accident_claims(self, t: int) -> float:
        # The second payment of the death benefit.
        if not self.accident_benefit:
            return 0.0
        return self.face_amount * at(self.accident_shares, t // 12) * (1.0 - self.early_share) * self.deaths(t)

    def early_claims(self, t: int) -> float:
        return self.early_benefit(t) * self.early_share * self.deaths(t)

    def maturity_claims(self, t: int) -> float:
        return self.premiums_paid(t) * self.maturities(t) if self.form == "REFUND" else 0.0

    def claim_expenses(self, t: int) -> float:
        return CLAIM_COST * self.deaths(t)

    def expenses(self, t: int) -> float:
        acquisition = ACQUISITION_COST * self.in_force(t) if t == 0 else 0.0
        return acquisition + MAINTENANCE_COST * (1.0 + INFLATION) ** (t // 12) * self.in_force(t)

    def commissions(self, t: int) -> float:
        if t == 0:
            return FIRST_COMMISSION_RATE * (12.0 * self.premium(t)) * self.in_force(t)
        return RENEWAL_COMMISSION_RATE * self.premiums(t) if t >= 12 else 0.0

    def net_cash_flow(self, t: int) -> float:
        claims = self.death_claims(t) + self.accident_claims(t) + self.early_claims(t) + self.maturity_claims(t)
        return self.premiums(t) - claims - self.claim_expenses(t) - self.expenses(t) - self.commissions(t)
