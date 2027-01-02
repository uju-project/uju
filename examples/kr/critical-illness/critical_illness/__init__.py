"""Korean critical illness insurance: cash flows by month from issue to the last age of the mortality table.

This is whole life insurance that pays a share of the death benefit early, when a critical illness is first diagnosed: a
serious cancer, heart attack, stroke, one of a few other illnesses, or the need for long-term care. The rest is paid on
death, and no more premiums are due after the diagnosis. Cancer and long-term care are covered after 90 days, and some
payments in the first year are halved. The death benefit is the largest of the face amount, the premiums paid and a
multiple of the policy value.

Policies before and after an illness are projected apart. What is paid on a death after an illness depends on the month
of the illness, so the model keeps the benefits of the policies by that month.

`t` counts policy months, and the valuation date is the issue date. Premiums and expenses fall at the start of a month.
Claims fall at its end and use the values there: methods whose names end in `_end` give values at the end of month `t`.

Ported from the krlib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

import math
from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value

__version__ = "0.1"

MAX_YEARS = 96  # from the youngest age in the mortality table, 15, to the last
LAST_AGE = 110
ILLNESS_END_AGE = 100

WAITING_DAYS = 90.0  # for cancer and long-term care
DAYS_A_MONTH = 365.0 / 12.0
FIRST_YEAR_FACTOR = 0.5  # of the early payment
MALE_BREAST_SHARE = 0.005  # of cancers
FEMALE_BREAST_SHARE = 0.268

# Yearly lapse rates of the FORMULA basis: in the first policy year, in the last premium year, and after it.
FIRST_LAPSE_RATE = 0.1
PAID_UP_LAPSE_RATE = 0.001
LATER_LAPSE_RATE = 0.008
LAPSE_TABLE_YEARS = 7
ILLNESS_LAPSE_FACTOR = 0.5  # after an illness, of the rate when premiums end

PRICING_RATE = 0.025

# The surrender charge falls to zero over seven years, or over the premium term if that is shorter.
CHARGE_YEARS = 7
CHARGE_PREMIUM_SHARE = 0.8 * 0.05 * 20  # of the annual premium
CHARGE_FACE_SHARE = 0.01

LOAN_RATE = 0.04
LOAN_LIMIT = 0.8  # of the surrender value

ACQUISITION_COST = 500000.0
MAINTENANCE_COST = 5000.0  # a month
CLAIM_COST = 300000.0
INFLATION = 0.01
FIRST_COMMISSION_RATE = 0.8  # of the first annual premium
RENEWAL_COMMISSION_RATE = 0.03


def monthly_rate(annual: float) -> float:
    """The monthly rate that compounds to an annual decrement in twelve months."""
    return 1.0 - (1.0 - annual) ** (1.0 / 12.0)


def monthly_mortality(annual: float, factor: float, t: int) -> float:
    """The monthly death rate for `factor` times an annual rate. A certain death is spread over the months of its year."""
    rate = 1.0 if annual >= 1.0 else min(annual * factor, 1.0)
    if rate >= 1.0:
        return 1.0 / (12 - t % 12)
    return monthly_rate(rate)


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=(
            "in_force",
            "before_illness",
            "after_illness",
            "premiums",
            "illness_claims",
            "death_claims",
            "later_death_claims",
            "surrender_claims",
            "later_surrender_claims",
            "claim_expenses",
            "expenses",
            "commissions",
            "net_cash_flow",
            "policy_value_end",
            "surrender_value_end",
        ),
        calc_end="months",
    )

    # ---- Policy data: one row of data/policies/*.parquet -----------------------------------------
    sex = policy_field(str, doc="M or F")
    issue_age = policy_field(int)
    face_amount = policy_field(float)
    pay_term = policy_field(int, doc="Years premiums are paid")
    annual_premium = policy_field(float)
    acceleration = policy_field(float, doc="Share of the death benefit paid early")
    surrender_share = policy_field(float, doc="Share of the standard surrender value paid while premiums are paid")
    first_year_cut = policy_field(
        str, doc="Early payments halved in the first year: BREAST for breast cancer only, or ALL"
    )
    value_factor = policy_field(float, doc="The death benefit is at least this multiple of the policy value")
    lapse_basis = policy_field(str, doc="FORMULA or TABLE")
    waiver_rate = policy_field(float, doc="A year; premiums are waived on a disability")
    loan_share = policy_field(float, doc="Part of the largest policy loan that is taken")
    loan_year = policy_field(int, doc="Policy year at whose end the loan is taken; 0 is no loan")
    mortality_factor = policy_field(float, doc="Expected deaths over the table's")
    illness_factor = policy_field(float, doc="Expected illnesses over the table's")
    after_illness_factor = policy_field(float, doc="Multiplies the death rate after an illness")
    policy_count = policy_field(float)

    # ---- Terms -----------------------------------------------------------------------------------
    @property
    def months(self) -> int:
        return 12 * (LAST_AGE - self.issue_age + 1)

    @property
    def pay_months(self) -> int:
        return 12 * self.pay_term

    # ---- Death and lapse rates -------------------------------------------------------------------
    @property
    def mortality(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # Annual rates of the table, one for each policy year. The last is 1.
        out = return_value()
        for year in range(LAST_AGE - self.issue_age + 1):
            put(out, year, self.table_lookup("mortality", self.sex, self.issue_age + year, "rate"))
        return out

    def death_rate(self, t: int) -> float:
        return monthly_mortality(at(self.mortality, t // 12), self.mortality_factor, t)

    def later_death_rate(self, t: int) -> float:
        # After an illness.
        factor = self.mortality_factor * self.after_illness_factor
        return monthly_mortality(at(self.mortality, t // 12), factor, t)

    def priced_death_rate(self, t: int) -> float:
        return monthly_mortality(at(self.mortality, t // 12), 1.0, t)

    def priced_later_death_rate(self, t: int) -> float:
        return monthly_mortality(at(self.mortality, t // 12), self.after_illness_factor, t)

    @property
    def lapse_rates(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # Yearly rates by policy year. FORMULA falls on a log-linear path to the rate of the last premium year.
        out = return_value()
        slope = math.log(FIRST_LAPSE_RATE / PAID_UP_LAPSE_RATE) / max(self.pay_term - 1, 1)
        for year in range(MAX_YEARS):
            rate = LATER_LAPSE_RATE
            if self.lapse_basis == "TABLE":
                rate = self.table_lookup("lapse", min(year + 1, LAPSE_TABLE_YEARS), "rate")
            elif year < self.pay_term:
                rate = FIRST_LAPSE_RATE * math.exp(-slope * year) if self.pay_term > 1 else PAID_UP_LAPSE_RATE
            put(out, year, rate)
        return out

    def lapse_rate(self, t: int) -> float:
        return monthly_rate(at(self.lapse_rates, t // 12))

    @property
    def later_lapse_rate(self) -> float:
        # After an illness: one rate for every month.
        return monthly_rate(ILLNESS_LAPSE_FACTOR * at(self.lapse_rates, self.pay_term))

    # ---- Illness rates ---------------------------------------------------------------------------
    @property
    def incidence(self) -> Annotated[Array[float], Shape(MAX_YEARS, 3)]:
        # Yearly rates of all illnesses (0), of those with a waiting period (1) and of cancer (2), by policy year.
        out = return_value()
        for year in range(ILLNESS_END_AGE - self.issue_age):
            age = self.issue_age + year
            cancer = self.table_lookup("incidence", self.sex, age, "cancer")
            care = self.table_lookup("incidence", self.sex, age, "care")
            heart_attack = self.table_lookup("incidence", self.sex, age, "heart_attack")
            stroke = self.table_lookup("incidence", self.sex, age, "stroke")
            other = self.table_lookup("incidence", self.sex, age, "other")
            put(out, year, 0, cancer + heart_attack + stroke + other + care)
            put(out, year, 1, cancer + care)
            put(out, year, 2, cancer)
        return out

    def waited_share(self, t: int) -> float:
        # The part of the month after the waiting period.
        return min(1.0, max(0.0, ((t + 1) * DAYS_A_MONTH - WAITING_DAYS) / DAYS_A_MONTH))

    def priced_illness_rate(self, t: int) -> float:
        rate = at(self.incidence, t // 12, 0)
        if rate <= 0.0:
            return 0.0
        return monthly_rate(rate) * (1.0 - (1.0 - self.waited_share(t)) * (at(self.incidence, t // 12, 1) / rate))

    def illness_rate(self, t: int) -> float:
        return min(self.priced_illness_rate(t) * self.illness_factor, 1.0)

    def halved_share(self, t: int) -> float:
        # Of the illnesses in the month, the share whose early payment is halved.
        if t >= 12:
            return 0.0
        if self.first_year_cut == "ALL":
            return 1.0
        if self.priced_illness_rate(t) <= 0.0:
            return 0.0
        rate = at(self.incidence, t // 12, 0)
        cancer = monthly_rate(rate) * at(self.incidence, t // 12, 2) / rate * self.waited_share(t)
        share = FEMALE_BREAST_SHARE if self.sex == "F" else MALE_BREAST_SHARE
        return min(share * cancer / self.priced_illness_rate(t), 1.0)

    # ---- Number of policies ----------------------------------------------------------------------
    def before_illness(self, t: int) -> float:
        if t == 0:
            return self.policy_count
        return self.before_illness(t - 1) - self.illnesses(t - 1) - self.deaths(t - 1) - self.surrenders(t - 1)

    def illnesses(self, t: int) -> float:
        return self.before_illness(t) * self.illness_rate(t)

    def halved_illnesses(self, t: int) -> float:
        return self.illnesses(t) * self.halved_share(t)

    def full_illnesses(self, t: int) -> float:
        return self.illnesses(t) * (1.0 - self.halved_share(t))

    def deaths(self, t: int) -> float:
        return self.before_illness(t) * (1.0 - self.illness_rate(t)) * self.death_rate(t)

    def surrenders(self, t: int) -> float:
        alive = self.before_illness(t) * (1.0 - self.illness_rate(t)) * (1.0 - self.death_rate(t))
        return alive * self.lapse_rate(t)

    def waived(self, t: int) -> float:
        # Policies before an illness whose premiums are waived on a disability.
        if t == 0:
            return 0.0
        new = 0.0
        if t <= self.pay_months:
            new = (self.before_illness(t - 1) - self.waived(t - 1)) * monthly_rate(self.waiver_rate)
        stay = (1.0 - self.illness_rate(t - 1)) * (1.0 - self.death_rate(t - 1)) * (1.0 - self.lapse_rate(t - 1))
        return (self.waived(t - 1) + new) * stay

    def paying(self, t: int) -> float:
        return self.before_illness(t) - self.waived(t) if t < self.pay_months else 0.0

    def after_illness(self, t: int) -> float:
        if t == 0:
            return 0.0
        alive = self.after_illness(t - 1) * (1.0 - self.later_death_rate(t - 1))
        return self.illnesses(t - 1) + alive * (1.0 - self.later_lapse_rate)

    def later_deaths(self, t: int) -> float:
        return self.after_illness(t) * self.later_death_rate(t)

    def later_surrenders(self, t: int) -> float:
        return self.after_illness(t) * (1.0 - self.later_death_rate(t)) * self.later_lapse_rate

    def in_force(self, t: int) -> float:
        return self.before_illness(t) + self.after_illness(t)

    # ---- Values per policy, on the pricing basis -------------------------------------------------
    def later_benefit_value(self, t: int) -> float:
        # Of the death benefit left after an illness, on the face amount.
        if t >= self.months:
            return 0.0
        rate = self.priced_later_death_rate(t)
        paid = rate * (1.0 - self.acceleration) * self.face_amount
        return self.discount * (paid + (1.0 - rate) * self.later_benefit_value(t + 1))

    def benefit_value(self, t: int) -> float:
        if t >= self.months:
            return 0.0
        illness = self.priced_illness_rate(t)
        death = self.priced_death_rate(t)
        paid = illness * self.acceleration * self.face_amount + (1.0 - illness) * death * self.face_amount
        later = illness * self.later_benefit_value(t + 1)
        return self.discount * (paid + later + (1.0 - illness) * (1.0 - death) * self.benefit_value(t + 1))

    def premium_value(self, t: int) -> float:
        # Of a premium of 1 a month.
        if t >= self.pay_months:
            return 0.0
        stay = (1.0 - self.priced_illness_rate(t)) * (1.0 - self.priced_death_rate(t))
        return 1.0 + self.discount * stay * self.premium_value(t + 1)

    @property
    def discount(self) -> float:
        return 1.0 / (1.0 + ((1.0 + PRICING_RATE) ** (1.0 / 12.0) - 1.0))

    @property
    def net_premium(self) -> float:
        return self.benefit_value(0) / self.premium_value(0)

    def policy_value_end(self, t: int) -> float:
        return self.benefit_value(t + 1) - self.net_premium * self.premium_value(t + 1)

    def standard_value_end(self, t: int) -> float:
        charge_months = 12 * min(self.pay_term, CHARGE_YEARS)
        charge = CHARGE_PREMIUM_SHARE * self.annual_premium + CHARGE_FACE_SHARE * self.face_amount
        left = charge * (charge_months - (t + 1)) / charge_months if t + 1 < charge_months else 0.0
        return max(0.0, self.policy_value_end(t) - left)

    def surrender_value_end(self, t: int) -> float:
        # Before an illness. After one, the standard value is paid.
        share = 1.0 if t + 1 >= self.pay_months else self.surrender_share
        return share * self.standard_value_end(t)

    def loan(self, t: int) -> float:
        # The policy loan with interest, at the start of the month. It is taken off what is paid out.
        if t == 0:
            return 0.0
        taken = 0.0
        if self.loan_year > 0 and t == 12 * self.loan_year:
            taken = self.loan_share * (LOAN_LIMIT * self.surrender_value_end(t - 1))
        return (self.loan(t - 1) + taken) * (1.0 + ((1.0 + LOAN_RATE) ** (1.0 / 12.0) - 1.0))

    # ---- Benefits --------------------------------------------------------------------------------
    def death_benefit_end(self, t: int) -> float:
        paid = self.annual_premium / 12.0 * min(t + 1, self.pay_months)
        return max(self.face_amount, paid, self.value_factor * self.policy_value_end(t))

    def full_benefit(self, t: int) -> float:
        # What is left to pay on death after an illness in month t.
        return (1.0 - self.acceleration) * self.death_benefit_end(t)

    def halved_benefit(self, t: int) -> float:
        # The same when the early payment was halved.
        return (1.0 - self.acceleration * FIRST_YEAR_FACTOR) * self.death_benefit_end(t)

    def lowest_benefit(self, t: int) -> float:
        # The least that is left to pay, over the illnesses before month t.
        if t == 0:
            return math.inf
        benefit = self.full_benefit(t - 1)
        if self.halved_share(t - 1) > 0.0:
            benefit = min(benefit, self.halved_benefit(t - 1))
        return min(self.lowest_benefit(t - 1), benefit)

    def highest_benefit(self, t: int) -> float:
        if t == 0:
            return 0.0
        benefit = self.full_benefit(t - 1)
        if self.halved_share(t - 1) > 0.0:
            benefit = max(benefit, self.halved_benefit(t - 1))
        return max(self.highest_benefit(t - 1), benefit)

    def total_benefit(self, t: int) -> float:
        # Of the policies after an illness, together.
        if t == 0:
            return 0.0
        stay = self.total_benefit(t - 1) * (1.0 - self.later_death_rate(t - 1)) * (1.0 - self.later_lapse_rate)
        new = self.full_illnesses(t - 1) * self.full_benefit(t - 1)
        return stay + (new + self.halved_illnesses(t - 1) * self.halved_benefit(t - 1))

    def later_survival(self, t: int) -> float:
        # Of a policy after an illness, from issue. Only ratios of two months are used.
        if t == 0:
            return 1.0
        return self.later_survival(t - 1) * (1.0 - self.later_death_rate(t - 1)) * (1.0 - self.later_lapse_rate)

    # ---- Cash flows ------------------------------------------------------------------------------
    def premiums(self, t: int) -> float:
        return self.annual_premium / 12.0 * self.paying(t)

    def illness_claims(self, t: int) -> float:
        benefit = self.acceleration * self.death_benefit_end(t)
        halved = self.acceleration * FIRST_YEAR_FACTOR * self.death_benefit_end(t)
        return self.full_illnesses(t) * benefit + self.halved_illnesses(t) * halved

    def death_claims(self, t: int) -> float:
        return max(0.0, self.death_benefit_end(t) - self.loan(t)) * self.deaths(t)

    def later_death_claims(self, t: int) -> float:
        # After an illness: what was left to pay, but at least the multiple of the policy value, less the loan.
        floor = self.value_factor * self.policy_value_end(t)
        loan = self.loan(t)
        if floor >= self.highest_benefit(t):
            return self.later_death_rate(t) * (max(0.0, floor - loan) * self.after_illness(t))
        if floor <= self.lowest_benefit(t) and loan <= self.lowest_benefit(t):
            return self.later_death_rate(t) * (self.total_benefit(t) - loan * self.after_illness(t))
        # The floor lies between the benefits, so each month of illness is on its own.
        total = 0.0
        for month in range(t):
            if self.later_survival(month + 1) <= 0.0:
                continue  # at the oldest ages none of them is left
            stay = self.later_survival(t) / self.later_survival(month + 1)
            total += self.full_illnesses(month) * stay * max(0.0, max(self.full_benefit(month), floor) - loan)
            total += self.halved_illnesses(month) * stay * max(0.0, max(self.halved_benefit(month), floor) - loan)
        return self.later_death_rate(t) * total

    def surrender_claims(self, t: int) -> float:
        return max(0.0, self.surrender_value_end(t) - self.loan(t)) * self.surrenders(t)

    def later_surrender_claims(self, t: int) -> float:
        return max(0.0, self.standard_value_end(t) - self.loan(t)) * self.later_surrenders(t)

    def claim_expenses(self, t: int) -> float:
        return CLAIM_COST * (self.illnesses(t) + self.deaths(t) + self.later_deaths(t))

    def expenses(self, t: int) -> float:
        cost = MAINTENANCE_COST * (1.0 + INFLATION) ** (t // 12) * self.in_force(t)
        return ACQUISITION_COST * self.in_force(t) + cost if t == 0 else cost

    def commissions(self, t: int) -> float:
        if t == 0:
            return FIRST_COMMISSION_RATE * self.annual_premium * self.in_force(t)
        return RENEWAL_COMMISSION_RATE * self.premiums(t) if t >= 12 else 0.0

    def net_cash_flow(self, t: int) -> float:
        claims = self.illness_claims(t) + self.death_claims(t) + self.later_death_claims(t)
        claims += self.surrender_claims(t) + self.later_surrender_claims(t)
        return self.premiums(t) - claims - self.claim_expenses(t) - self.expenses(t) - self.commissions(t)
