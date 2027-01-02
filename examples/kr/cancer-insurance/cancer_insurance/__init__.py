"""Korean cancer insurance: cash flows by month from issue to the age cover ends.

The policy pays a lump sum when a cancer is first diagnosed. Cancers fall in tiers: general; high-cost, which pays once
more on top; minor, which pays less; and similar (thyroid, skin and early cancers), which pays a fraction and is counted
apart. Riders pay for days in hospital, surgery and the first drug or radiation treatment. Cover starts after a waiting
period, and benefits are halved for some months after issue. Most forms have no surrender value while premiums are paid.

Policies are in one of three states: healthy, after a minor cancer, and after a general cancer, when premiums are waived.
The two cancer states are split by year since diagnosis, because mortality and care depend on it. Years 1 to 5 are kept
apart, and the sixth group holds everyone later.

`t` counts policy months, and the valuation date is the issue date. Premiums, expenses and diagnoses fall at the start of a
month, and deaths and surrenders at its end. The month after the last one holds the policies that reach the end of cover.

Ported from the krlib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

import math
from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value

__version__ = "0.1"

MAX_YEARS = 86  # from the youngest age in the mortality table, 15, to the last, 100
GROUPS = 6  # years since diagnosis

MINOR_BENEFIT = 0.6  # of the face amount
HALF_BENEFIT = 0.5

# Rider benefits for a face amount of BENEFIT_UNIT. They grow with the face amount.
BENEFIT_UNIT = 30000000.0
HOSPITAL_DAY_BENEFIT = 50000.0
HOSPITAL_MAX_DAYS = 180.0  # for each admission
OPEN_SURGERY_BENEFIT = 5000000.0
CLOSED_SURGERY_BENEFIT = 1000000.0
TREATMENT_BENEFIT = 10000000.0

# Yearly lapse rates: in the first policy year, in the last premium year, and after it.
FIRST_LAPSE_RATE = 0.046
PAID_UP_LAPSE_RATE = 0.001
LATER_LAPSE_RATE = 0.008

PRICING_RATE = 0.025
PREMIUM_LOADING = 0.1 + 0.05

# The surrender charge falls to zero over seven years, or over the premium term if that is shorter.
CHARGE_YEARS = 7
PAID_UP_VALUE_SHARE = 0.5  # of the standard surrender value, on the form without one while premiums are paid

ACQUISITION_COST = 300000.0
MAINTENANCE_COST = 2500.0  # a month
DIAGNOSIS_COST = 150000.0
ADMISSION_COST = 30000.0
INFLATION = 0.02
FIRST_COMMISSION_RATE = 0.6  # of the first annual premium
RENEWAL_COMMISSION_RATE = 0.03


def monthly_rate(annual: float) -> float:
    """The monthly rate that compounds to an annual decrement in twelve months."""
    return 1.0 - (1.0 - annual) ** (1.0 / 12.0)


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=(
            "in_force",
            "healthy",
            "after_minor",
            "after_general",
            "premiums",
            "general_claims",
            "high_claims",
            "minor_claims",
            "similar_claims",
            "hospital_claims",
            "surgery_claims",
            "treatment_claims",
            "death_claims",
            "surrender_claims",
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
    pay_term = policy_field(int, doc="Years premiums are paid; 0 is to the end of cover")
    face_amount = policy_field(float, doc="Benefit on a general cancer")
    premium = policy_field(float, doc="A month")
    waiting_months = policy_field(int, doc="Months before cover starts; similar cancers are covered at once")
    half_benefit_months = policy_field(int, doc="Months from issue in which diagnosis benefits are halved")
    similar_share = policy_field(float, doc="Benefit on a similar cancer, as a share of the face amount")
    diagnosis_benefit = policy_field(bool)
    hospital_benefit = policy_field(bool)
    surgery_benefit = policy_field(bool)
    treatment_benefit = policy_field(bool)
    waives_premium = policy_field(bool, doc="No premium is due after a general cancer")
    standard_value_form = policy_field(bool, doc="Pays the standard surrender value at any time")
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
        return 12 * self.pay_term if self.pay_term > 0 else self.cover_months

    # ---- Assumptions -----------------------------------------------------------------------------
    @property
    def mortality(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # Annual rates of the table, one for each policy year.
        out = return_value()
        for year in range(self.end_age - self.issue_age + 1):
            put(out, year, self.table_lookup("mortality", self.sex, self.issue_age + year, "rate"))
        return out

    def death_rate(self, t: int) -> float:
        return monthly_rate(at(self.mortality, t // 12))

    @property
    def excess_deaths(self) -> Annotated[Array[float], Shape(GROUPS, 2)]:
        # Yearly hazard after a general (0) and a minor (1) cancer, on top of the mortality table.
        out = return_value()
        for group in range(GROUPS):
            put(out, group, 0, self.table_lookup("excess_deaths", self.sex, group + 1, "general"))
            put(out, group, 1, self.table_lookup("excess_deaths", self.sex, group + 1, "minor"))
        return out

    def general_death_rate(self, t: int) -> Annotated[Array[float], Shape(GROUPS)]:
        out = return_value()
        for group in range(GROUPS):
            put(out, group, 1.0 - (1.0 - self.death_rate(t)) * math.exp(-at(self.excess_deaths, group, 0) / 12.0))
        return out

    def minor_death_rate(self, t: int) -> Annotated[Array[float], Shape(GROUPS)]:
        out = return_value()
        for group in range(GROUPS):
            put(out, group, 1.0 - (1.0 - self.death_rate(t)) * math.exp(-at(self.excess_deaths, group, 1) / 12.0))
        return out

    def lapse_rate(self, t: int) -> float:
        # Falls on a log-linear path from the first year's rate to the rate of the last premium year.
        years = max(self.pay_months // 12, 2)
        year = t // 12
        if year >= years:
            return monthly_rate(LATER_LAPSE_RATE)
        return monthly_rate(FIRST_LAPSE_RATE * (PAID_UP_LAPSE_RATE / FIRST_LAPSE_RATE) ** (year / (years - 1)))

    def general_lapse_rate(self, t: int) -> float:
        return 0.0 if self.waives_premium else self.lapse_rate(t)

    @property
    def incidence(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # Yearly rates of any cancer but the similar ones. The table has every tenth age, with a log-linear path between.
        out = return_value()
        for year in range(self.end_age - self.issue_age + 1):
            age = self.issue_age + year
            low = age // 10 * 10
            rate = self.table_lookup("incidence", self.sex, low, "rate")
            if age > low:
                start = math.log(rate)
                end = math.log(self.table_lookup("incidence", self.sex, low + 10, "rate"))
                rate = math.exp(start + (age - low) / 10 * (end - start))
            put(out, year, rate)
        return out

    @property
    def tier_shares(self) -> Annotated[Array[float], Shape(MAX_YEARS, 3)]:
        # Minor (0), high-cost (1) and similar (2) cancers as shares of `incidence`. The table has every twentieth age from
        # 20 to 80, with a straight line between.
        out = return_value()
        for year in range(self.end_age - self.issue_age + 1):
            age = min(max(self.issue_age + year, 20), 80)
            low = age // 20 * 20
            for tier in range(3):
                name = "minor" if tier == 0 else "high" if tier == 1 else "similar"
                share = self.table_lookup("tier_shares", self.sex, low, name)
                if age > low:
                    share += (self.table_lookup("tier_shares", self.sex, low + 20, name) - share) * (age - low) / 20
                put(out, year, tier, share)
        return out

    def in_cover(self, t: int) -> float:
        return 1.0 if t < self.cover_months else 0.0

    def general_rate(self, t: int) -> float:
        # Diagnoses of a general or high-cost cancer in the month. None are covered in the waiting period.
        if t < self.waiting_months:
            return 0.0
        return at(self.incidence, t // 12) * (1.0 - at(self.tier_shares, t // 12, 0)) / 12.0 * self.in_cover(t)

    def minor_rate(self, t: int) -> float:
        if t < self.waiting_months:
            return 0.0
        return at(self.incidence, t // 12) * at(self.tier_shares, t // 12, 0) / 12.0 * self.in_cover(t)

    def high_rate(self, t: int) -> float:
        if t < self.waiting_months:
            return 0.0
        return at(self.incidence, t // 12) * at(self.tier_shares, t // 12, 1) / 12.0 * self.in_cover(t)

    def similar_rate(self, t: int) -> float:
        return at(self.incidence, t // 12) * at(self.tier_shares, t // 12, 2) / 12.0 * self.in_cover(t)

    # ---- Number of policies ----------------------------------------------------------------------
    def healthy(self, t: int) -> float:
        if t == 0:
            return self.policy_count
        stayed = self.healthy(t - 1) - (self.healthy_to_general(t - 1) + self.healthy_to_minor(t - 1))
        return stayed * ((1.0 - self.death_rate(t - 1)) * (1.0 - self.lapse_rate(t - 1)))

    def healthy_to_general(self, t: int) -> float:
        return self.healthy(t) * self.general_rate(t)

    def healthy_to_minor(self, t: int) -> float:
        return self.healthy(t) * self.minor_rate(t)

    def general_diagnoses(self, t: int) -> float:
        return self.healthy_to_general(t) + (self.after_minor(t) + self.healthy_to_minor(t)) * self.general_rate(t)

    def high_diagnoses(self, t: int) -> float:
        return (self.healthy(t) + self.after_minor(t) + self.healthy_to_minor(t)) * self.high_rate(t)

    def general_stay(self, t: int) -> Annotated[Array[float], Shape(GROUPS)]:
        # The share of policies after a general cancer that are still there a month later.
        out = return_value()
        for group in range(GROUPS):
            put(out, group, (1.0 - at(self.general_death_rate(t), group)) * (1.0 - self.general_lapse_rate(t)))
        return out

    def minor_stay(self, t: int) -> Annotated[Array[float], Shape(GROUPS)]:
        # The same after a minor cancer. A general cancer moves a policy to the other state.
        out = return_value()
        for group in range(GROUPS):
            alive = (1.0 - self.general_rate(t)) * (1.0 - at(self.minor_death_rate(t), group))
            put(out, group, alive * (1.0 - self.lapse_rate(t)))
        return out

    def general_moves(self, t: int) -> Annotated[Array[float], Shape(GROUPS)]:
        # Policies that go on to the next year since diagnosis: those that entered the group a year ago and are still there.
        # The first group also holds the month of the diagnosis.
        out = return_value()
        for group in range(GROUPS - 1):
            start = t - 13 if group == 0 else t - 12
            if start >= 0:
                entered = self.general_diagnoses(start) if group == 0 else at(self.general_moves(start), group - 1)
                share = 1.0
                for month in range(start, t):
                    share *= at(self.general_stay(month), group)
                put(out, group, entered * share)
        return out

    def minor_moves(self, t: int) -> Annotated[Array[float], Shape(GROUPS)]:
        out = return_value()
        for group in range(GROUPS - 1):
            start = t - 13 if group == 0 else t - 12
            if start >= 0:
                entered = self.healthy_to_minor(start) if group == 0 else at(self.minor_moves(start), group - 1)
                share = 1.0
                for month in range(start, t):
                    share *= at(self.minor_stay(month), group)
                put(out, group, entered * share)
        return out

    def general_groups(self, t: int) -> Annotated[Array[float], Shape(GROUPS)]:
        # Policies after a general cancer at the start of the month, before the diagnoses of the month.
        out = return_value()
        if t > 0:
            for group in range(GROUPS):
                count = at(self.general_exposed(t - 1), group) * at(self.general_stay(t - 1), group)
                if group > 0:
                    count += at(self.general_moves(t), group - 1)
                put(out, group, count - at(self.general_moves(t), group))
        return out

    def general_exposed(self, t: int) -> Annotated[Array[float], Shape(GROUPS)]:
        # The same with the diagnoses of the month.
        out = return_value()
        for group in range(GROUPS):
            put(out, group, at(self.general_groups(t), group) + (self.general_diagnoses(t) if group == 0 else 0.0))
        return out

    def minor_groups(self, t: int) -> Annotated[Array[float], Shape(GROUPS)]:
        out = return_value()
        if t > 0:
            for group in range(GROUPS):
                count = at(self.minor_exposed(t - 1), group) * at(self.minor_stay(t - 1), group)
                if group > 0:
                    count += at(self.minor_moves(t), group - 1)
                put(out, group, count - at(self.minor_moves(t), group))
        return out

    def minor_exposed(self, t: int) -> Annotated[Array[float], Shape(GROUPS)]:
        out = return_value()
        for group in range(GROUPS):
            put(out, group, at(self.minor_groups(t), group) + (self.healthy_to_minor(t) if group == 0 else 0.0))
        return out

    def after_general(self, t: int) -> float:
        return sum(at(self.general_groups(t), group) for group in range(GROUPS))

    def after_minor(self, t: int) -> float:
        return sum(at(self.minor_groups(t), group) for group in range(GROUPS))

    def in_force(self, t: int) -> float:
        return self.healthy(t) + (self.after_general(t) + self.after_minor(t))

    def deaths(self, t: int) -> float:
        if t >= self.cover_months:
            return 0.0
        count = (self.healthy(t) - (self.healthy_to_general(t) + self.healthy_to_minor(t))) * self.death_rate(t)
        for group in range(GROUPS):
            count += at(self.general_exposed(t), group) * at(self.general_death_rate(t), group)
            stayed = at(self.minor_exposed(t), group) * (1.0 - self.general_rate(t))
            count += stayed * at(self.minor_death_rate(t), group)
        return count

    def surrenders(self, t: int) -> float:
        if t >= self.cover_months:
            return 0.0
        stayed = self.healthy(t) - (self.healthy_to_general(t) + self.healthy_to_minor(t))
        count = stayed * (1.0 - self.death_rate(t)) * self.lapse_rate(t)
        for group in range(GROUPS):
            alive = at(self.general_exposed(t), group) * (1.0 - at(self.general_death_rate(t), group))
            count += alive * self.general_lapse_rate(t)
            stayed = at(self.minor_exposed(t), group) * (1.0 - self.general_rate(t))
            count += stayed * (1.0 - at(self.minor_death_rate(t), group)) * self.lapse_rate(t)
        return count

    def similar_unpaid(self, t: int) -> float:
        # The share of policies that have not had a similar cancer. It pays once.
        if t == 0 or not self.diagnosis_benefit:
            return 1.0
        return self.similar_unpaid(t - 1) * (1.0 - self.similar_rate(t - 1))

    def similar_diagnoses(self, t: int) -> float:
        if not self.diagnosis_benefit:
            return 0.0
        return self.in_force(t) * self.similar_unpaid(t) * self.similar_rate(t)

    # ---- Care after a diagnosis ------------------------------------------------------------------
    def in_care(self, t: int) -> Annotated[Array[float], Shape(GROUPS)]:
        out = return_value()
        for group in range(GROUPS):
            put(out, group, at(self.general_groups(t), group) + at(self.minor_groups(t), group))
        return out

    @property
    def admissions(self) -> Annotated[Array[float], Shape(GROUPS)]:
        # For each policy in care, in a month.
        out = return_value()
        for group in range(GROUPS):
            put(out, group, self.table_lookup("care", group + 1, "admissions") / 12.0)
        return out

    @property
    def hospital_days(self) -> Annotated[Array[float], Shape(GROUPS)]:
        out = return_value()
        for group in range(GROUPS):
            days = min(self.table_lookup("care", group + 1, "days"), HOSPITAL_MAX_DAYS)
            put(out, group, at(self.admissions, group) * days)
        return out

    @property
    def surgery_costs(self) -> Annotated[Array[float], Shape(GROUPS)]:
        out = return_value()
        open_benefit = OPEN_SURGERY_BENEFIT * self.face_amount / BENEFIT_UNIT
        closed_benefit = CLOSED_SURGERY_BENEFIT * self.face_amount / BENEFIT_UNIT
        for group in range(GROUPS):
            opened = open_benefit * self.table_lookup("care", group + 1, "open_surgery") / 12.0
            closed = closed_benefit * self.table_lookup("care", group + 1, "closed_surgery") / 12.0
            put(out, group, opened + closed)
        return out

    @property
    def first_treatments(self) -> Annotated[Array[float], Shape(GROUPS)]:
        # The benefit pays once, so the rate is scaled by the share not treated yet in the middle of the year.
        out = return_value()
        before = 0.0
        for group in range(GROUPS):
            hazard = self.table_lookup("care", group + 1, "treatment")
            put(out, group, hazard / 12.0 * math.exp(-(before + hazard * 0.5)))
            before += hazard
        return out

    # ---- Cash flows ------------------------------------------------------------------------------
    def premiums(self, t: int) -> float:
        if t >= self.pay_months:
            return 0.0
        paying = self.healthy(t) + self.after_minor(t) if self.waives_premium else self.in_force(t)
        return self.premium * paying

    def diagnosis_amount(self, t: int) -> float:
        if not self.diagnosis_benefit:
            return 0.0
        return self.face_amount * HALF_BENEFIT if t < self.half_benefit_months else self.face_amount

    def general_claims(self, t: int) -> float:
        return self.diagnosis_amount(t) * self.general_diagnoses(t)

    def high_claims(self, t: int) -> float:
        return self.diagnosis_amount(t) * self.high_diagnoses(t)

    def minor_claims(self, t: int) -> float:
        return MINOR_BENEFIT * self.diagnosis_amount(t) * self.healthy_to_minor(t)

    def similar_claims(self, t: int) -> float:
        return self.similar_share * self.diagnosis_amount(t) * self.similar_diagnoses(t)

    def hospital_claims(self, t: int) -> float:
        if not self.hospital_benefit:
            return 0.0
        days = sum(at(self.hospital_days, group) * at(self.in_care(t), group) for group in range(GROUPS))
        return HOSPITAL_DAY_BENEFIT * self.face_amount / BENEFIT_UNIT * days * self.in_cover(t)

    def surgery_claims(self, t: int) -> float:
        if not self.surgery_benefit:
            return 0.0
        return sum(
            at(self.surgery_costs, group) * at(self.in_care(t), group) for group in range(GROUPS)
        ) * self.in_cover(t)

    def treatment_claims(self, t: int) -> float:
        if not self.treatment_benefit:
            return 0.0
        treated = sum(at(self.first_treatments, group) * at(self.in_care(t), group) for group in range(GROUPS))
        return TREATMENT_BENEFIT * self.face_amount / BENEFIT_UNIT * treated * self.in_cover(t)

    def health_claims(self, t: int) -> float:
        diagnoses = self.general_claims(t) + self.high_claims(t) + self.minor_claims(t) + self.similar_claims(t)
        return diagnoses + self.hospital_claims(t) + self.surgery_claims(t) + self.treatment_claims(t)

    def death_claims(self, t: int) -> float:
        # There is no death benefit. The account is paid out.
        return self.account_value(t) * self.deaths(t)

    def surrender_claims(self, t: int) -> float:
        return self.surrender_value(t) * self.surrenders(t)

    def expenses(self, t: int) -> float:
        cost = MAINTENANCE_COST * (1.0 + INFLATION) ** (t // 12) * self.in_force(t) * self.in_cover(t)
        return cost + ACQUISITION_COST * self.policy_count if t == 0 else cost

    def claim_expenses(self, t: int) -> float:
        admitted = sum(at(self.admissions, group) * at(self.in_care(t), group) for group in range(GROUPS))
        diagnoses = self.general_diagnoses(t) + self.healthy_to_minor(t) + self.similar_diagnoses(t)
        return (DIAGNOSIS_COST * diagnoses + ADMISSION_COST * admitted) * self.in_cover(t)

    def commissions(self, t: int) -> float:
        if t == 0:
            return FIRST_COMMISSION_RATE * 12.0 * self.premium * self.policy_count
        return RENEWAL_COMMISSION_RATE * self.premiums(t) if t >= 12 else 0.0

    def net_cash_flow(self, t: int) -> float:
        claims = self.health_claims(t) + self.death_claims(t) + self.surrender_claims(t)
        return self.premiums(t) - claims - self.expenses(t) - self.claim_expenses(t) - self.commissions(t)

    # ---- Values per policy, at the start of month t ----------------------------------------------
    def account_value(self, t: int) -> float:
        # Each month adds the premium less loading and takes the cost of the month's claims.
        if t == 0:
            return 0.0
        premium = self.premium * (1.0 - PREMIUM_LOADING) if t - 1 < self.pay_months else 0.0
        cost = self.health_claims(t - 1) / self.in_force(t - 1) if self.in_force(t - 1) > 0.0 else 0.0
        return max(0.0, (self.account_value(t - 1) + premium - cost) * (1.0 + PRICING_RATE) ** (1.0 / 12.0))

    @property
    def first_surrender_charge(self) -> float:
        net_premium = 12.0 * self.premium * (1.0 - PREMIUM_LOADING)
        return min(net_premium * 0.05 * 20.0 + self.face_amount * 0.6 * 0.01, 13.0 * self.premium)

    def standard_value(self, t: int) -> float:
        charge_months = 12 * min(max(self.pay_months // 12, 1), CHARGE_YEARS)
        charge = self.first_surrender_charge * max(0.0, 1.0 - t / charge_months)
        return max(self.account_value(t) - charge, 0.0)

    def surrender_value(self, t: int) -> float:
        if self.standard_value_form:
            return self.standard_value(t)
        if self.pay_term == 0 or t < self.pay_months:
            return 0.0
        return PAID_UP_VALUE_SHARE * self.standard_value(t)
