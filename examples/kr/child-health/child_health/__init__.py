"""Korean child health insurance: cash flows by month from issue to the age cover ends.

The policy covers a child for most of a lifetime: disability, cancer, stroke and heart disease, surgery, hospital days,
fractures, burns and liability to others. It can start before birth. Cover of the child then starts at birth, with
benefits for the newborn in the first year, and a miscarriage ends the policy and returns the premiums. Premiums are
waived after a serious diagnosis of the child, and on some policies when the parent who pays dies or is disabled.

There is no death benefit: the account is paid out on death and at the end of cover. The account is not built up from a
pricing basis. It follows the ratio of refund to premiums paid that an illustration gives.

`t` counts policy months, and the valuation date is the issue date. Premiums, expenses and claims fall at the start of a
month, and deaths and surrenders at its end. The month after the last one holds the policies that reach the end of cover.

Ported from the krlib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

import math
from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value

__version__ = "0.1"

MAX_YEARS = 111  # ages 0 to 110
LAST_TABLE_AGE = 120  # in the mortality table
MAX_PAY_YEARS = 30

# The causes in the incidence table. The rates of the two kinds of hospital days are days a year.
CAUSES = 11
DISABILITY = 0
DISEASE_DISABILITY = 1
CANCER = 2
MINOR_CANCER = 3
STROKE = 4
HEART = 5
ACCIDENT_DAYS = 6
ILLNESS_DAYS = 7
FRACTURE = 8
BURN = 9
LIABILITY = 10
DIAGNOSES = 4  # from CANCER to HEART; each pays once
INCIDENCE_POINTS = 14  # ages in the table
LAST_INCIDENCE_AGE = 100
WIDE_FACTOR = 4.0  # on strokes and heart disease, for the wide definition

# The average part of the benefit that a claim pays.
DISABILITY_SEVERITY = 0.12
DISEASE_DISABILITY_SEVERITY = 0.15
CANCER_SURGERY_SHARE = 0.85  # of diagnoses
STROKE_SURGERY_SHARE = 0.5
HEART_SURGERY_SHARE = 0.7
HOSPITAL_LIMIT_FACTOR = 0.92  # for the limit of days in one stay
LIABILITY_CLAIM = 600000.0  # with a limit of LIABILITY_UNIT
LIABILITY_UNIT = 100000000.0
LIABILITY_CYCLE = 36  # the cover renews every three years, and water leaks are not covered in the first months
LEAK_MONTHS = 3
LEAK_SHARE = 0.4

NEWBORN_MONTHS = 12
NEWBORN_ROWS = 9
MISCARRIAGE_RATE = 0.012  # a year

WAIVER_DISABILITY_SHARE = 0.08  # of disabilities that waive the premium
PARENT_DISABILITY_RATIO = 0.25  # against the parent's deaths

# Lapse rate of the STEPS basis in policy years 11 to 15.
MIDDLE_LAPSE_RATE = 0.03

GROWTH_POINTS = 13  # rows of the refund_growth table
END_POINTS = 5  # rows of the refund_end table
STEP_SHARE = 0.05  # of the STEPS surrender form, every STEP_MONTHS after the last premium
STEP_MONTHS = 24

# The surrender charge falls to zero over seven years.
NET_PREMIUM_SHARE = 0.75
CHARGE_PREMIUM_RATE = 0.05
CHARGE_MAX_TERM = 20
CHARGE_FACE_RATE = 0.01
CHARGE_FACE_AGE = 40  # the first year's claims are turned into a face amount with a man's death rate at this age
CHARGE_MAX_PREMIUMS = 13.0
CHARGE_YEARS = 7

ACQUISITION_SHARE = 0.9  # of the first surrender charge
FIRST_COMMISSION_SHARE = 0.65  # of the acquisition cost
RENEWAL_COMMISSION_RATE = 0.03
MAINTENANCE_COST = 400.0  # a month
MAINTENANCE_PREMIUM_RATE = 0.05
CLAIM_COST = 30000.0
INFLATION = 0.02


def monthly_rate(annual: float) -> float:
    """The monthly rate that compounds to an annual decrement in twelve months."""
    return 1.0 - (1.0 - annual) ** (1.0 / 12.0)


def straight_line(x: float, low: float, high: float, start: float, end: float) -> float:
    """The value at `x` on the line from `start` at `low` to `end` at `high`, and `end` above it."""
    return start + (min(x, high) - low) / (high - low) * (end - start)


def cause_name(cause: int) -> str:
    if cause == DISABILITY:
        return "disability"
    if cause == DISEASE_DISABILITY:
        return "disease_disability"
    if cause == CANCER:
        return "cancer"
    if cause == MINOR_CANCER:
        return "minor_cancer"
    if cause == STROKE:
        return "stroke"
    if cause == HEART:
        return "heart"
    if cause == ACCIDENT_DAYS:
        return "accident_days"
    if cause == ILLNESS_DAYS:
        return "illness_days"
    if cause == FRACTURE:
        return "fracture"
    return "burn" if cause == BURN else "liability"


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=(
            "in_force",
            "premiums",
            "disability_claims",
            "diagnosis_claims",
            "surgery_claims",
            "hospital_claims",
            "injury_claims",
            "liability_claims",
            "newborn_claims",
            "death_claims",
            "surrender_claims",
            "maturity_claims",
            "returned_premiums",
            "claim_expenses",
            "expenses",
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
    birth_month = policy_field(int, doc="Month of the birth, for a policy issued before it; 0 is a child already born")
    end_age = policy_field(int, doc="Age cover ends")
    pay_term = policy_field(int, doc="Years premiums are paid")
    premium = policy_field(float, doc="A month")
    newborn_premium = policy_field(float, doc="A month on top, until a year after birth")
    surrender_form = policy_field(
        str,
        doc="STANDARD; or nothing while premiums are paid and then surrender_share of it (NONE), or up to it (STEPS)",
    )
    surrender_share = policy_field(float)
    child_waiver = policy_field(bool, doc="Premiums are waived after a serious diagnosis of the child")
    parent_waiver = policy_field(bool, doc="Premiums are waived on death or disability of the parent")
    parent_age = policy_field(int)
    parent_sex = policy_field(str, doc="M or F")
    disability_benefit = policy_field(float, doc="After an accident")
    disease_disability_benefit = policy_field(float)
    cancer_benefit = policy_field(float)
    minor_cancer_benefit = policy_field(float)
    stroke_benefit = policy_field(float)
    heart_benefit = policy_field(float)
    surgery_benefit = policy_field(float)
    hospital_day_benefit = policy_field(float)
    fracture_benefit = policy_field(float)
    burn_benefit = policy_field(float)
    liability_limit = policy_field(float)
    newborn_benefit = policy_field(float)
    wide_definition = policy_field(bool, doc="Covers milder strokes and heart disease too")
    waiting_months = policy_field(int, doc="Months before cover of cancer starts")
    half_benefit_months = policy_field(int, doc="Months from issue in which diagnosis benefits are halved")
    premium_discount = policy_field(float)
    discount_months = policy_field(int)
    lapse_basis = policy_field(str, doc="A row of the lapse table: FORMULA, STEPS or FLAT")
    mortality_factor = policy_field(float, doc="Expected deaths over the table's")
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

    @property
    def newborn_end(self) -> int:
        return self.birth_month + NEWBORN_MONTHS if self.birth_month > 0 else 0

    def covered(self, t: int) -> bool:
        # The child is born, and cover has not ended.
        return self.birth_month <= t < self.cover_months

    def life_year(self, t: int) -> int:
        # Years since issue or since birth, whichever is later. Arrays by year use it.
        return max(t - self.birth_month, 0) // 12

    # ---- Assumptions -----------------------------------------------------------------------------
    @property
    def mortality(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        out = return_value()
        for year in range(self.end_age - self.issue_age + 1):
            rate = self.table_lookup("mortality", self.sex, self.issue_age + year, "rate")
            put(out, year, rate * self.mortality_factor)
        return out

    def death_rate(self, t: int) -> float:
        return monthly_rate(at(self.mortality, self.life_year(t))) if t >= self.birth_month else 0.0

    @property
    def parent_mortality(self) -> Annotated[Array[float], Shape(MAX_PAY_YEARS)]:
        out = return_value()
        for year in range(self.pay_term):
            age = min(self.parent_age + year, LAST_TABLE_AGE)
            put(out, year, self.table_lookup("mortality", self.parent_sex, age, "rate"))
        return out

    def miscarriage_rate(self, t: int) -> float:
        return monthly_rate(MISCARRIAGE_RATE) if t < self.birth_month else 0.0

    @property
    def lapse_rates(self) -> Annotated[Array[float], Shape(3)]:
        # Yearly rates: in the first month (0), at the last premium (1) and after it (2).
        out = return_value()
        put(out, 0, self.table_lookup("lapse", self.lapse_basis, "first"))
        put(out, 1, self.table_lookup("lapse", self.lapse_basis, "last"))
        put(out, 2, self.table_lookup("lapse", self.lapse_basis, "later"))
        return out

    def lapse_rate(self, t: int) -> float:
        first = at(self.lapse_rates, 0)
        last = at(self.lapse_rates, 1)
        if t >= self.pay_months:
            return monthly_rate(at(self.lapse_rates, 2))
        if self.lapse_basis == "FLAT":
            return monthly_rate(first)
        if self.lapse_basis == "STEPS":
            return monthly_rate(first if t < 120 else MIDDLE_LAPSE_RATE if t < 180 else last)
        # A log-linear path.
        return monthly_rate(math.exp(math.log(first) + t / self.pay_months * (math.log(last) - math.log(first))))

    @property
    def incidence(self) -> Annotated[Array[float], Shape(MAX_YEARS, CAUSES)]:
        # Yearly rates. The table has a few ages, with a log-linear path between.
        out = return_value()
        for cause in range(CAUSES):
            factor = WIDE_FACTOR if self.wide_definition and STROKE <= cause <= HEART else 1.0
            name = cause_name(cause)
            for year in range(self.end_age - self.issue_age + 1):
                age = min(self.issue_age + year, LAST_INCIDENCE_AGE)
                rate = self.table_lookup("incidence", name, self.sex, 0, "rate")
                for point in range(INCIDENCE_POINTS - 1):
                    low = self.table_lookup("incidence", name, self.sex, point, "age")
                    high = self.table_lookup("incidence", name, self.sex, point + 1, "age")
                    if age >= high:
                        rate = self.table_lookup("incidence", name, self.sex, point + 1, "rate")
                    elif age > low:
                        start = math.log(self.table_lookup("incidence", name, self.sex, point, "rate"))
                        end = math.log(self.table_lookup("incidence", name, self.sex, point + 1, "rate"))
                        rate = math.exp(straight_line(age, low, high, start, end))
                put(out, year, cause, rate * factor)
        return out

    def yearly_rates(self, t: int) -> Annotated[Array[float], Shape(CAUSES)]:
        out = return_value()
        if t >= self.birth_month:
            for cause in range(CAUSES):
                put(out, cause, at(self.incidence, self.life_year(t), cause))
        return out

    def monthly_rates(self, t: int) -> Annotated[Array[float], Shape(CAUSES)]:
        out = return_value()
        for cause in range(CAUSES):
            if cause != ACCIDENT_DAYS and cause != ILLNESS_DAYS:  # these are days, not a probability
                put(out, cause, monthly_rate(at(self.yearly_rates(t), cause)))
        return out

    def child_waiver_rate(self, t: int) -> float:
        # A year, as for the parent's.
        if not self.child_waiver or t < max(self.birth_month, self.newborn_end) or t >= self.pay_months:
            return 0.0
        rates = at(self.yearly_rates(t), CANCER) + at(self.yearly_rates(t), STROKE) + at(self.yearly_rates(t), HEART)
        disabilities = at(self.yearly_rates(t), DISABILITY) + at(self.yearly_rates(t), DISEASE_DISABILITY)
        return rates + WAIVER_DISABILITY_SHARE * disabilities

    def parent_waiver_rate(self, t: int) -> float:
        if not self.parent_waiver or t >= self.pay_months:
            return 0.0
        return at(self.parent_mortality, t // 12) * (1.0 + PARENT_DISABILITY_RATIO)

    def waiver_rate(self, t: int) -> float:
        return monthly_rate(1.0 - (1.0 - self.child_waiver_rate(t)) * (1.0 - self.parent_waiver_rate(t)))

    # ---- Number of policies ----------------------------------------------------------------------
    def paying(self, t: int) -> float:
        # Policies whose premiums are not waived.
        if t == 0:
            return self.policy_count
        stay = self.paying(t - 1) * (1.0 - self.miscarriage_rate(t - 1)) - self.new_waivers(t - 1)
        return stay * (1.0 - self.death_rate(t - 1)) * (1.0 - self.lapse_rate(t - 1))

    def waived(self, t: int) -> float:
        if t == 0:
            return 0.0
        stay = self.waived(t - 1) * (1.0 - self.miscarriage_rate(t - 1)) + self.new_waivers(t - 1)
        return stay * (1.0 - self.death_rate(t - 1))

    def new_waivers(self, t: int) -> float:
        return self.paying(t) * (1.0 - self.miscarriage_rate(t)) * self.waiver_rate(t)

    def in_force(self, t: int) -> float:
        return self.paying(t) + self.waived(t)

    def miscarriages(self, t: int) -> float:
        return self.in_force(t) * self.miscarriage_rate(t)

    def deaths(self, t: int) -> float:
        if t >= self.cover_months:
            return 0.0
        return (self.in_force(t) - self.miscarriages(t)) * self.death_rate(t)

    def surrenders(self, t: int) -> float:
        if t >= self.cover_months:
            return 0.0
        stay = self.paying(t) * (1.0 - self.miscarriage_rate(t)) - self.new_waivers(t)
        return stay * (1.0 - self.death_rate(t)) * self.lapse_rate(t)

    # ---- Cost of claims, per policy --------------------------------------------------------------
    def unpaid(self, t: int) -> Annotated[Array[float], Shape(DIAGNOSES)]:
        # The share of policies that have not had the diagnosis, from cancer to heart disease.
        out = return_value()
        for i in range(DIAGNOSES):
            if t == 0:
                put(out, i, 1.0)
            else:
                put(out, i, at(self.unpaid(t - 1), i) * (1.0 - at(self.monthly_rates(t - 1), CANCER + i)))
        return out

    def first_diagnoses(self, t: int) -> Annotated[Array[float], Shape(DIAGNOSES)]:
        out = return_value()
        if self.covered(t):
            for i in range(DIAGNOSES):
                if CANCER + i >= STROKE or t >= self.waiting_months:
                    put(out, i, at(self.monthly_rates(t), CANCER + i) * at(self.unpaid(t), i))
        return out

    def disability_cost(self, t: int) -> float:
        if not self.covered(t):
            return 0.0
        accident = self.disability_benefit * DISABILITY_SEVERITY * at(self.monthly_rates(t), DISABILITY)
        disease = self.disease_disability_benefit * DISEASE_DISABILITY_SEVERITY
        return accident + disease * at(self.monthly_rates(t), DISEASE_DISABILITY)

    def diagnosis_cost(self, t: int) -> float:
        cost = self.cancer_benefit * at(self.first_diagnoses(t), 0)
        cost += self.minor_cancer_benefit * at(self.first_diagnoses(t), 1)
        cost += self.stroke_benefit * at(self.first_diagnoses(t), 2)
        cost += self.heart_benefit * at(self.first_diagnoses(t), 3)
        return 0.5 * cost if t < self.half_benefit_months else cost

    def surgery_cost(self, t: int) -> float:
        count = CANCER_SURGERY_SHARE * at(self.first_diagnoses(t), 0)
        count += STROKE_SURGERY_SHARE * at(self.first_diagnoses(t), 2)
        count += HEART_SURGERY_SHARE * at(self.first_diagnoses(t), 3)
        return self.surgery_benefit * count

    def hospital_cost(self, t: int) -> float:
        if not self.covered(t):
            return 0.0
        days = (at(self.yearly_rates(t), ACCIDENT_DAYS) + at(self.yearly_rates(t), ILLNESS_DAYS)) / 12.0
        return self.hospital_day_benefit * days * HOSPITAL_LIMIT_FACTOR

    def injury_cost(self, t: int) -> float:
        # Fractures and burns.
        if not self.covered(t):
            return 0.0
        fracture = self.fracture_benefit * at(self.monthly_rates(t), FRACTURE)
        return fracture + self.burn_benefit * at(self.monthly_rates(t), BURN)

    def liability_cost(self, t: int) -> float:
        if not self.covered(t):
            return 0.0
        part = 1.0 - LEAK_SHARE if t % LIABILITY_CYCLE < LEAK_MONTHS else 1.0
        return at(self.monthly_rates(t), LIABILITY) * LIABILITY_CLAIM * (self.liability_limit / LIABILITY_UNIT) * part

    @property
    def newborn_costs(self) -> Annotated[Array[float], Shape(2)]:
        # At birth (0) and over the year after it (1).
        out = return_value()
        for row in range(NEWBORN_ROWS):
            amount = self.table_lookup("newborn", row, "amount")
            amount += self.table_lookup("newborn", row, "benefit_share") * self.newborn_benefit
            count = self.table_lookup("newborn", row, "frequency") * self.table_lookup("newborn", row, "units")
            when = 0 if self.table_lookup("newborn", row, "at_birth") > 0.0 else 1
            put(out, when, at(out, when) + count * amount)
        return out

    def newborn_cost(self, t: int) -> float:
        if t < self.birth_month or t >= self.newborn_end:
            return 0.0
        at_birth = at(self.newborn_costs, 0) if t == self.birth_month else 0.0
        return at_birth + at(self.newborn_costs, 1) / 12.0

    def claim_count(self, t: int) -> float:
        # Without hospital days and newborn benefits.
        if not self.covered(t):
            return 0.0
        count = at(self.monthly_rates(t), DISABILITY) + at(self.monthly_rates(t), DISEASE_DISABILITY)
        for i in range(DIAGNOSES):
            count += at(self.first_diagnoses(t), i)
        others = at(self.monthly_rates(t), FRACTURE) + at(self.monthly_rates(t), BURN)
        return count + (others + at(self.monthly_rates(t), LIABILITY))

    # ---- Values per policy, at the start of month t ----------------------------------------------
    @property
    def refund_growth(self) -> Annotated[Array[float], Shape(GROWTH_POINTS, 2)]:
        # The refund (1) against the premiums paid, by years since issue (0).
        out = return_value()
        for point in range(GROWTH_POINTS):
            put(out, point, 0, self.table_lookup("refund_growth", point, "years"))
            put(out, point, 1, self.table_lookup("refund_growth", point, "ratio"))
        return out

    @property
    def refund_end(self) -> Annotated[Array[float], Shape(END_POINTS, 2)]:
        # A factor (1) that takes the refund to zero at the end of cover, by the share of the term that has passed (0).
        out = return_value()
        for point in range(END_POINTS):
            put(out, point, 0, self.table_lookup("refund_end", point, "elapsed"))
            put(out, point, 1, self.table_lookup("refund_end", point, "ratio"))
        return out

    def paid_premiums(self, t: int) -> float:
        # Without the premium for the newborn.
        return self.premium * min(t, self.pay_months)

    def standard_value(self, t: int) -> float:
        growth = at(self.refund_growth, 0, 1)
        for i in range(GROWTH_POINTS - 1):
            low = at(self.refund_growth, i, 0)
            if t / 12.0 > low:
                high = at(self.refund_growth, i + 1, 0)
                growth = straight_line(
                    t / 12.0, low, high, at(self.refund_growth, i, 1), at(self.refund_growth, i + 1, 1)
                )
        end = at(self.refund_end, 0, 1)
        for i in range(END_POINTS - 1):
            low = at(self.refund_end, i, 0)
            if t / self.cover_months > low:
                high = at(self.refund_end, i + 1, 0)
                end = straight_line(
                    t / self.cover_months, low, high, at(self.refund_end, i, 1), at(self.refund_end, i + 1, 1)
                )
        return growth * end * self.paid_premiums(t)

    def surrender_value(self, t: int) -> float:
        if self.surrender_form == "STANDARD":
            return self.standard_value(t)
        if t < self.pay_months:
            return 0.0
        share = self.surrender_share
        if self.surrender_form == "STEPS":
            share = min(STEP_SHARE * ((t - self.pay_months) // STEP_MONTHS + 1), share)
        return share * self.standard_value(t)

    @property
    def first_year_cost(self) -> float:
        # Of claims.
        total = 0.0
        for t in range(12):
            total += self.disability_cost(t) + self.diagnosis_cost(t) + self.surgery_cost(t) + self.hospital_cost(t)
            total += self.injury_cost(t) + self.liability_cost(t) + self.newborn_cost(t)
        return total

    @property
    def first_surrender_charge(self) -> float:
        face_amount = self.first_year_cost / self.table_lookup("mortality", "M", CHARGE_FACE_AGE, "rate")
        net_premium = 12.0 * self.premium * NET_PREMIUM_SHARE
        term = min(self.end_age - self.issue_age, CHARGE_MAX_TERM)
        charge = CHARGE_PREMIUM_RATE * net_premium * term + CHARGE_FACE_RATE * face_amount
        return min(charge, CHARGE_MAX_PREMIUMS * self.premium)

    def account_value(self, t: int) -> float:
        left = max(0.0, 1.0 - t / (12 * min(self.pay_term, CHARGE_YEARS)))
        value = self.standard_value(t) + self.first_surrender_charge * left
        return min(value, max(self.standard_value(t), NET_PREMIUM_SHARE * self.paid_premiums(t)))

    def monthly_premium(self, t: int) -> float:
        main = self.premium if t < self.pay_months else 0.0
        return main + self.newborn_premium if t < self.newborn_end else main

    # ---- Cash flows ------------------------------------------------------------------------------
    def premiums(self, t: int) -> float:
        factor = 1.0 - self.premium_discount if t < self.discount_months else 1.0
        return self.monthly_premium(t) * factor * self.paying(t)

    def disability_claims(self, t: int) -> float:
        return self.disability_cost(t) * self.in_force(t)

    def diagnosis_claims(self, t: int) -> float:
        return self.diagnosis_cost(t) * self.in_force(t)

    def surgery_claims(self, t: int) -> float:
        return self.surgery_cost(t) * self.in_force(t)

    def hospital_claims(self, t: int) -> float:
        return self.hospital_cost(t) * self.in_force(t)

    def injury_claims(self, t: int) -> float:
        return self.injury_cost(t) * self.in_force(t)

    def liability_claims(self, t: int) -> float:
        return self.liability_cost(t) * self.in_force(t)

    def newborn_claims(self, t: int) -> float:
        return self.newborn_cost(t) * self.in_force(t)

    def death_claims(self, t: int) -> float:
        # Half of the month's premium is given back, as on a surrender.
        return (self.account_value(t) + 0.5 * self.monthly_premium(t)) * self.deaths(t)

    def surrender_claims(self, t: int) -> float:
        return (self.surrender_value(t) + 0.5 * self.monthly_premium(t)) * self.surrenders(t)

    def maturity_claims(self, t: int) -> float:
        return self.account_value(t) * self.in_force(t) if t == self.cover_months else 0.0

    def returned_premiums(self, t: int) -> float:
        # After a miscarriage.
        paid = self.paid_premiums(t) + self.newborn_premium * min(t, self.newborn_end)
        return paid * self.miscarriages(t)

    def claims(self, t: int) -> float:
        benefits = self.disability_claims(t) + self.diagnosis_claims(t) + self.surgery_claims(t)
        benefits += self.hospital_claims(t) + self.injury_claims(t) + self.liability_claims(t) + self.newborn_claims(t)
        refunds = self.death_claims(t) + self.surrender_claims(t) + self.maturity_claims(t) + self.returned_premiums(t)
        return benefits + refunds

    def claim_expenses(self, t: int) -> float:
        return CLAIM_COST * (self.claim_count(t) * self.in_force(t) + self.deaths(t) + self.miscarriages(t))

    def expenses(self, t: int) -> float:
        if t >= self.cover_months:
            return 0.0
        cost = MAINTENANCE_COST * (1.0 + INFLATION) ** (t / 12.0) * self.in_force(t)
        cost += MAINTENANCE_PREMIUM_RATE * self.premiums(t)
        if t == 0:
            cost += ACQUISITION_SHARE * self.first_surrender_charge * (1.0 - FIRST_COMMISSION_SHARE) * self.in_force(t)
        return cost

    def commissions(self, t: int) -> float:
        if t == 0:
            return FIRST_COMMISSION_SHARE * (ACQUISITION_SHARE * self.first_surrender_charge) * self.in_force(t)
        return RENEWAL_COMMISSION_RATE * self.premiums(t) if 12 <= t < self.pay_months else 0.0

    def net_cash_flow(self, t: int) -> float:
        return self.premiums(t) - self.claims(t) - self.claim_expenses(t) - self.expenses(t) - self.commissions(t)
