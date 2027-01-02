"""Korean long-term care insurance: cash flows by month from issue to the age cover ends.

The public long-term care system certifies people who need help in daily life in six grades, from 1, the most severe, to 6.
The policy pays when the policyholder is certified in its benefit grade or a more severe one: a lump sum, and a monthly
annuity for a number of years while the policyholder is alive at each anniversary. A rider pays a lump sum on dementia.
Cover starts after a waiting period; a certification before that ends the policy and returns the premiums. Most forms
have no surrender value while premiums are paid.

Policies are in one of three states: healthy, light care (certified in a grade the policy does not pay for) and care
(certified in one it pays for). The rates of entry are not in a table. They are the rates that, with the deaths in each
state, give the share of people in care by age that the public system reports.

`t` counts policy months, and the valuation date is the issue date. Premiums, expenses and certifications fall at the
start of a month, and deaths and surrenders at its end. The month after the last one holds the policies that reach the
end of cover.

Ported from the krlib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

import math
from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value

__version__ = "0.1"

# Arrays by age hold the ages from FIRST_AGE, the youngest in the mortality table, to 100.
FIRST_AGE = 30
AGES = 71
GRADE_POINTS = 6  # ages in the grade_shares table
RATIO_POINTS = 4  # rows of the account_ratios table
MAX_ANNUITY_YEARS = 10

# Yearly death rates against the mortality table.
LIGHT_MORTALITY = 1.8
CARE_MORTALITY = 3.0
DEMENTIA_MORTALITY = 2.5
MAX_RATE = 0.999999

DIRECT_SHARE = 0.2  # of those who come into care, the share that was healthy before
MAX_PROGRESSION = 1.0  # a year, from light care to care

# Below this age the prevalence is not known, and the entry rates fall with age as in the incidence table.
PUBLIC_AGE = 65
LOW_AGE = 40
HIGH_AGE = 60

# The share of people with dementia, a logistic curve over age.
DEMENTIA_HIGHEST = 0.8298
DEMENTIA_SLOPE = 0.08706045
DEMENTIA_MIDDLE_AGE = 100.12641335
DEMENTIA_MALE = 0.9568
DEMENTIA_FEMALE = 1.0346
DEMENTIA_WAITING_MONTHS = 15

# In the first months benefits are halved, except after an accident.
HALF_BENEFIT = 0.5
DISEASE_SHARE = 0.95  # of certifications

# Yearly lapse rates: in the first policy year, in the last premium year, and after it. The form with a standard
# surrender value has one rate for every year.
FIRST_LAPSE_RATE = 0.08
PAID_UP_LAPSE_RATE = 0.001
LATER_LAPSE_RATE = 0.008
STANDARD_LAPSE_RATE = 0.04

PRICING_RATE = 0.02

# The surrender charge falls to zero over seven years, or over the premium term if that is shorter.
CHARGE_PREMIUMS = 13.0
CHARGE_YEARS = 7
LOW_VALUE_SHARE = 0.5  # of the account, on the forms with a low surrender value

ACQUISITION_PREMIUMS = 5.2  # cost at issue, in monthly premiums
MAINTENANCE_COST = 200.0  # a month
CLAIM_COST = 30000.0
INFLATION = 0.02
FIRST_COMMISSION_PREMIUMS = 7.8
RENEWAL_COMMISSION_RATE = 0.03


def monthly_rate(annual: float) -> float:
    """The monthly rate that compounds to an annual decrement in twelve months."""
    return 1.0 - (1.0 - annual) ** (1.0 / 12.0)


def death_force(rate: float) -> float:
    """The yearly hazard of an annual death rate."""
    return -math.log(1.0 - min(rate, MAX_RATE))


def logistic(age: int, highest: float, slope: float, middle_age: float) -> float:
    return highest / (1.0 + math.exp(-slope * (age - middle_age)))


def straight_line(x: float, low: float, high: float, start: float, end: float) -> float:
    """The value at `x` on the line from `start` at `low` to `end` at `high`, and `end` above it."""
    return start + (end - start) * (min(x, high) - low) / (high - low)


def savings_factor(months: int) -> float:
    """What a premium of 1 a month has grown to with interest."""
    rate = (1.0 + PRICING_RATE) ** (1.0 / 12.0) - 1.0
    return (1.0 + rate) * ((1.0 + rate) ** months - 1.0) / rate


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=(
            "in_force",
            "healthy",
            "light_care",
            "care",
            "premiums",
            "lump_sum_claims",
            "annuity_claims",
            "dementia_claims",
            "death_claims",
            "surrender_claims",
            "returned_premiums",
            "expenses",
            "claim_expenses",
            "commissions",
            "net_cash_flow",
            "account_value",
            "surrender_value",
        ),
        calc_end="months",
    )

    # ---- Policy data: one row of data/policies/*.parquet -----------------------------------------
    sex = policy_field(str, doc="M or F")
    issue_age = policy_field(int)
    end_age = policy_field(int, doc="Age cover ends")
    pay_term = policy_field(int, doc="Years premiums are paid")
    grade = policy_field(int, doc="Benefit grade: the policy pays for this grade and the more severe ones")
    lump_sum = policy_field(float)
    annuity_years = policy_field(int, doc="0 is no annuity")
    severe_annuity = policy_field(float, doc="A month, for grade 1")
    annuity = policy_field(float, doc="A month, for the other grades")
    dementia_benefit = policy_field(float, doc="0 is no rider")
    waiting_months = policy_field(int, doc="Months before cover starts")
    half_benefit_months = policy_field(int, doc="Months from issue in which benefits are halved")
    surrender_form = policy_field(
        str,
        doc="STANDARD, HALF (half the account while premiums are paid) or NONE (nothing until then, and half after)",
    )
    premium = policy_field(float, doc="A month")
    policy_count = policy_field(float)

    # ---- Terms -----------------------------------------------------------------------------------
    @property
    def cover_months(self) -> int:
        return 12 * (self.end_age - self.issue_age)

    @property
    def months(self) -> int:
        return self.cover_months + 1

    @property
    def pay_months(self) -> int:
        return 12 * self.pay_term

    def age_row(self, t: int) -> int:
        # The place of the attained age in the arrays by age.
        return self.issue_age + t // 12 - FIRST_AGE

    # ---- Prevalence of care, by age --------------------------------------------------------------
    @property
    def mortality(self) -> Annotated[Array[float], Shape(AGES)]:
        out = return_value()
        for row in range(AGES):
            put(out, row, self.table_lookup("mortality", self.sex, FIRST_AGE + row, "rate"))
        return out

    @property
    def certified(self) -> Annotated[Array[float], Shape(AGES)]:
        # People certified in any grade.
        out = return_value()
        highest = self.table_lookup("prevalence", self.sex, "highest")
        slope = self.table_lookup("prevalence", self.sex, "slope")
        middle_age = self.table_lookup("prevalence", self.sex, "middle_age")
        for row in range(AGES):
            put(out, row, logistic(FIRST_AGE + row, highest, slope, middle_age))
        return out

    @property
    def grade_share(self) -> Annotated[Array[float], Shape(AGES, 3)]:
        # Of the certified, the share in the benefit grade or a more severe one (0), how fast it changes with age (1), and
        # the share in grade 1 (2). The table has a few ages, with a straight line between.
        out = return_value()
        for row in range(AGES):
            age = FIRST_AGE + row
            put(out, row, 0, self.table_lookup("grade_shares", self.grade, 0, "share"))
            put(out, row, 2, self.table_lookup("grade_shares", 1, 0, "share"))
            for point in range(GRADE_POINTS - 1):
                low = self.table_lookup("grade_shares", self.grade, point, "age")
                high = self.table_lookup("grade_shares", self.grade, point + 1, "age")
                start = self.table_lookup("grade_shares", self.grade, point, "share")
                end = self.table_lookup("grade_shares", self.grade, point + 1, "share")
                severe_start = self.table_lookup("grade_shares", 1, point, "share")
                severe_end = self.table_lookup("grade_shares", 1, point + 1, "share")
                if age > low:
                    put(out, row, 0, straight_line(age, low, high, start, end))
                    put(out, row, 2, straight_line(age, low, high, severe_start, severe_end))
                if low <= age < high:
                    put(out, row, 1, (end - start) / (high - low))
        return out

    @property
    def own_entry_rates(self) -> Annotated[Array[float], Shape(AGES, 3)]:
        # Yearly rates from healthy to light care (0) and to care (1), and from light care to care (2).
        #
        # The share of people in a state changes with age by those who come in, less those who die faster than the
        # average. Each rate is what has to come in to keep the shares on the curves above.
        out = return_value()
        slope = self.table_lookup("prevalence", self.sex, "slope")
        highest = self.table_lookup("prevalence", self.sex, "highest")
        for row in range(AGES):
            certified = at(self.certified, row)
            certified_change = slope * certified * (1.0 - certified / highest)
            share = at(self.grade_share, row, 0)
            care = share * certified
            care_change = at(self.grade_share, row, 1) * certified + share * certified_change
            light = certified - care
            light_change = certified_change - care_change

            light_force = death_force(LIGHT_MORTALITY * at(self.mortality, row))
            care_force = death_force(CARE_MORTALITY * at(self.mortality, row))
            force = (1.0 - certified) * death_force(at(self.mortality, row)) + light * light_force + care * care_force

            to_care = max(0.0, care_change + care * (care_force - force))
            has_light = light > 1e-12
            progression = min((1.0 - DIRECT_SHARE) * to_care / light, MAX_PROGRESSION) if has_light else 0.0
            to_light = max(0.0, light_change + light * (progression + light_force - force))
            put(out, row, 0, to_light / (1.0 - certified))
            put(out, row, 1, (DIRECT_SHARE if has_light else 1.0) * to_care / (1.0 - certified))
            put(out, row, 2, progression)
        return out

    @property
    def young_factors(self) -> Annotated[Array[float], Shape(AGES)]:
        # Entry rates below PUBLIC_AGE, as a share of the rate at that age.
        out = return_value()
        low = self.table_lookup("incidence", self.sex, LOW_AGE, "grade_1")
        low += self.table_lookup("incidence", self.sex, LOW_AGE, "grade_2")
        high = self.table_lookup("incidence", self.sex, HIGH_AGE, "grade_1")
        high += self.table_lookup("incidence", self.sex, HIGH_AGE, "grade_2")
        slope = math.log(high / low) / (HIGH_AGE - LOW_AGE)
        for row in range(AGES):
            put(out, row, math.exp(-slope * max(PUBLIC_AGE - FIRST_AGE - row, 0)))
        return out

    @property
    def dementia_rates(self) -> Annotated[Array[float], Shape(AGES)]:
        # Yearly rates of a first diagnosis, found in the same way from the share of people with dementia.
        out = return_value()
        factor = DEMENTIA_MALE if self.sex == "M" else DEMENTIA_FEMALE
        for row in range(AGES):
            public_row = max(row, PUBLIC_AGE - FIRST_AGE)
            share = logistic(FIRST_AGE + public_row, factor * DEMENTIA_HIGHEST, DEMENTIA_SLOPE, DEMENTIA_MIDDLE_AGE)
            curve = share / factor
            change = factor * DEMENTIA_SLOPE * curve * (1.0 - curve / DEMENTIA_HIGHEST)
            dementia_force = death_force(DEMENTIA_MORTALITY * at(self.mortality, public_row))
            force = (1.0 - share) * death_force(at(self.mortality, public_row)) + share * dementia_force
            rate = max(0.0, change + share * (dementia_force - force)) / (1.0 - share)
            put(out, row, rate * at(self.young_factors, row))
        return out

    # ---- Monthly rates ---------------------------------------------------------------------------
    def light_entry_rate(self, t: int) -> float:
        row = self.age_row(t)
        return at(self.own_entry_rates, max(row, PUBLIC_AGE - FIRST_AGE), 0) * at(self.young_factors, row) / 12.0

    def care_entry_rate(self, t: int) -> float:
        row = self.age_row(t)
        return at(self.own_entry_rates, max(row, PUBLIC_AGE - FIRST_AGE), 1) * at(self.young_factors, row) / 12.0

    def progression_rate(self, t: int) -> float:
        return at(self.own_entry_rates, self.age_row(t), 2) / 12.0

    def dementia_rate(self, t: int) -> float:
        if t < DEMENTIA_WAITING_MONTHS:
            return 0.0
        return at(self.dementia_rates, self.age_row(t)) / 12.0

    def healthy_death_rate(self, t: int) -> float:
        return monthly_rate(at(self.mortality, self.age_row(t)))

    def light_death_rate(self, t: int) -> float:
        return monthly_rate(min(LIGHT_MORTALITY * at(self.mortality, self.age_row(t)), 1.0))

    def care_death_rate(self, t: int) -> float:
        return monthly_rate(min(CARE_MORTALITY * at(self.mortality, self.age_row(t)), 1.0))

    def dementia_death_rate(self, t: int) -> float:
        return monthly_rate(min(DEMENTIA_MORTALITY * at(self.mortality, self.age_row(t)), 1.0))

    def lapse_rate(self, t: int) -> float:
        # Falls on a log-linear path from the first year's rate to the rate of the last premium year.
        if self.surrender_form == "STANDARD":
            return monthly_rate(STANDARD_LAPSE_RATE)
        year = t // 12
        if year >= self.pay_term:
            return monthly_rate(LATER_LAPSE_RATE)
        if self.pay_term <= 1:
            return monthly_rate(PAID_UP_LAPSE_RATE)
        ratio = PAID_UP_LAPSE_RATE / FIRST_LAPSE_RATE
        return monthly_rate(FIRST_LAPSE_RATE * ratio ** (year / (self.pay_term - 1)))

    # ---- Number of policies ----------------------------------------------------------------------
    def healthy(self, t: int) -> float:
        if t == 0:
            return self.policy_count
        return self.stayed_healthy(t - 1) * (1.0 - self.healthy_death_rate(t - 1)) * (1.0 - self.lapse_rate(t - 1))

    def light_care(self, t: int) -> float:
        if t == 0:
            return 0.0
        return self.stayed_light(t - 1) * (1.0 - self.light_death_rate(t - 1)) * (1.0 - self.lapse_rate(t - 1))

    def care(self, t: int) -> float:
        # These policies pay no premium and have no surrender value.
        if t == 0:
            return 0.0
        return (self.care(t - 1) + self.covered_entries(t - 1)) * (1.0 - self.care_death_rate(t - 1))

    def paying(self, t: int) -> float:
        return self.healthy(t) + self.light_care(t)

    def in_force(self, t: int) -> float:
        return self.paying(t) + self.care(t)

    def healthy_to_light(self, t: int) -> float:
        return self.healthy(t) * self.light_entry_rate(t) if t < self.cover_months else 0.0

    def healthy_to_care(self, t: int) -> float:
        return self.healthy(t) * self.care_entry_rate(t) if t < self.cover_months else 0.0

    def light_to_care(self, t: int) -> float:
        return self.light_care(t) * self.progression_rate(t) if t < self.cover_months else 0.0

    def stayed_healthy(self, t: int) -> float:
        return self.healthy(t) - self.healthy_to_light(t) - self.healthy_to_care(t)

    def stayed_light(self, t: int) -> float:
        return self.light_care(t) + self.healthy_to_light(t) - self.light_to_care(t)

    def covered_entries(self, t: int) -> float:
        return self.healthy_to_care(t) + self.light_to_care(t) if t >= self.waiting_months else 0.0

    def early_entries(self, t: int) -> float:
        # In the waiting period. The policy ends.
        return self.healthy_to_care(t) + self.light_to_care(t) if t < self.waiting_months else 0.0

    def paying_deaths(self, t: int) -> float:
        if t >= self.cover_months:
            return 0.0
        healthy_deaths = self.stayed_healthy(t) * self.healthy_death_rate(t)
        return healthy_deaths + self.stayed_light(t) * self.light_death_rate(t)

    def surrenders(self, t: int) -> float:
        if t >= self.cover_months:
            return 0.0
        alive = self.stayed_healthy(t) * (1.0 - self.healthy_death_rate(t))
        return (alive + self.stayed_light(t) * (1.0 - self.light_death_rate(t))) * self.lapse_rate(t)

    def with_dementia(self, t: int) -> float:
        if t == 0 or self.dementia_benefit == 0.0:
            return 0.0
        count = (self.with_dementia(t - 1) + self.dementia_diagnoses(t - 1)) * (1.0 - self.dementia_death_rate(t - 1))
        return min(count, self.in_force(t))

    def dementia_diagnoses(self, t: int) -> float:
        if t >= self.cover_months or self.dementia_benefit == 0.0:
            return 0.0
        return (self.in_force(t) - self.with_dementia(t)) * self.dementia_rate(t)

    # ---- Annuity ---------------------------------------------------------------------------------
    def annuity_starts(self, t: int) -> Annotated[Array[float], Shape(MAX_ANNUITY_YEARS)]:
        # Policies that start a year of annuity payments this month, by years since care began: the entries of the month,
        # and those that started a year of payments twelve months ago and are alive.
        out = return_value()
        if self.annuity_years > 0 and t < self.cover_months:
            put(out, 0, self.covered_entries(t))
            if t >= 12:
                alive = 1.0
                for month in range(t - 12, t):
                    alive *= 1.0 - self.care_death_rate(month)
                for year in range(1, self.annuity_years):
                    put(out, year, at(self.annuity_starts(t - 12), year - 1) * alive)
        return out

    def annuity_tests(self, t: int) -> float:
        # Each year of payments after the first starts with a check that the policyholder is alive.
        return sum(at(self.annuity_starts(t), year) for year in range(1, MAX_ANNUITY_YEARS))

    def annuity_amount(self, t: int) -> float:
        # The average monthly payment to policies that enter care in month t.
        row = max(self.age_row(t), PUBLIC_AGE - FIRST_AGE)
        severe = at(self.grade_share, row, 2)
        share = at(self.grade_share, row, 0)
        amount = (severe * self.severe_annuity + (share - severe) * self.annuity) / share
        return amount * self.benefit_factor(t)

    # ---- Cash flows ------------------------------------------------------------------------------
    def premiums(self, t: int) -> float:
        return self.premium * self.paying(t) if t < min(self.pay_months, self.cover_months) else 0.0

    def benefit_factor(self, t: int) -> float:
        return 1.0 if t >= self.half_benefit_months else 1.0 - (1.0 - HALF_BENEFIT) * DISEASE_SHARE

    def lump_sum_claims(self, t: int) -> float:
        return self.lump_sum * self.benefit_factor(t) * self.covered_entries(t)

    def annuity_claims(self, t: int) -> float:
        if self.annuity_years == 0 or t >= self.cover_months:
            return 0.0
        total = 0.0
        for year in range(self.annuity_years):
            for month in range(max(t - 11, 12 * year), t + 1):
                total += self.annuity_amount(month - 12 * year) * at(self.annuity_starts(month), year)
        return total

    def dementia_claims(self, t: int) -> float:
        return self.dementia_benefit * self.dementia_diagnoses(t)

    def death_claims(self, t: int) -> float:
        # There is no death benefit. The account of a policy that is not in care is paid out.
        return self.account_value(t) * self.paying_deaths(t)

    def surrender_claims(self, t: int) -> float:
        return self.surrender_value(t) * self.surrenders(t)

    def returned_premiums(self, t: int) -> float:
        return self.premium * min(t + 1, self.pay_months) * self.early_entries(t)

    def expenses(self, t: int) -> float:
        if t >= self.cover_months:
            return 0.0
        cost = MAINTENANCE_COST * (1.0 + INFLATION) ** (t // 12) * self.in_force(t)
        return ACQUISITION_PREMIUMS * self.premium * self.policy_count + cost if t == 0 else cost

    def claim_expenses(self, t: int) -> float:
        return CLAIM_COST * (self.covered_entries(t) + self.annuity_tests(t) + self.dementia_diagnoses(t))

    def commissions(self, t: int) -> float:
        if t == 0:
            return FIRST_COMMISSION_PREMIUMS * self.premium * self.policy_count
        return RENEWAL_COMMISSION_RATE * self.premiums(t) if t >= 12 else 0.0

    def net_cash_flow(self, t: int) -> float:
        claims = self.lump_sum_claims(t) + self.annuity_claims(t) + self.dementia_claims(t) + self.death_claims(t)
        claims += self.surrender_claims(t) + self.returned_premiums(t)
        return self.premiums(t) - claims - self.expenses(t) - self.claim_expenses(t) - self.commissions(t)

    # ---- Values per policy, at the start of month t ----------------------------------------------
    @property
    def account_ratios(self) -> Annotated[Array[float], Shape(RATIO_POINTS, 2)]:
        # The account (1) against the premiums paid, at a few points of the time from the last premium to the end of cover
        # (0).
        out = return_value()
        for point in range(RATIO_POINTS):
            put(out, point, 0, self.table_lookup("account_ratios", point, "elapsed"))
            put(out, point, 1, self.table_lookup("account_ratios", point, "ratio"))
        return out

    def account_ratio(self, t: int) -> float:
        # A straight line between the points.
        elapsed = (t - self.pay_months) / (self.cover_months - self.pay_months)
        ratio = at(self.account_ratios, 0, 1)
        for point in range(RATIO_POINTS - 1):
            low = at(self.account_ratios, point, 0)
            high = at(self.account_ratios, point + 1, 0)
            if elapsed > low:
                start = at(self.account_ratios, point, 1)
                ratio = straight_line(elapsed, low, high, start, at(self.account_ratios, point + 1, 1))
        return ratio

    def account_value(self, t: int) -> float:
        # While premiums are paid, a level part of each goes into the account.
        if t > self.pay_months:
            return self.account_ratio(t) * self.premium * self.pay_months
        saved_share = at(self.account_ratios, 0, 1) * self.pay_months / savings_factor(self.pay_months)
        return saved_share * self.premium * savings_factor(t)

    def surrender_value(self, t: int) -> float:
        if self.surrender_form == "STANDARD":
            charge_months = 12 * min(CHARGE_YEARS, self.pay_term)
            charge = CHARGE_PREMIUMS * self.premium * (1.0 - t / charge_months) if t < charge_months else 0.0
            return max(self.account_value(t) - charge, 0.0)
        if self.surrender_form == "HALF":
            return LOW_VALUE_SHARE * self.account_value(t) if t < self.pay_months else self.account_value(t)
        return 0.0 if t < self.pay_months else LOW_VALUE_SHARE * self.account_value(t)
