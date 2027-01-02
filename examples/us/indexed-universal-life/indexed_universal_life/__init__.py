"""US indexed universal life: cash flows by month from issue to age 121.

What is left of the premiums after the monthly charges goes into segments of one year. A segment earns no interest
while it runs. At its end it is credited with the return of a stock index over the year, but not more than a cap and not
less than zero, and its balance is invested in a new segment. A share of the money can stay in a fixed account at a
declared rate instead. Withdrawals, loans and charges come out of the fixed account first, and then out of the
segments. For the first years the policy cannot lapse if the premiums paid keep up with a set minimum.

`t` counts policy months, and the valuation date is the issue date. Premiums, credits, withdrawals, loans, charges and
expenses fall at the start of a month, interest, claims and surrenders at its end. Per-policy values such as
`account(t)` are those at the end of month `t`.

Ported from the uslib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value

__version__ = "0.1"

END_AGE = 121  # the policy matures at this age
MAX_YEARS = 103  # from the youngest age in the mortality table, 18, to the last, 120

SEGMENT_MONTHS = 12
INDEX_RETURN = 0.064  # a year, without dividends
INDEX_CAP = 0.1
INDEX_FLOOR = 0.0
INDEX_SHARE = 1.0  # of the index return that is credited, before the cap

# Yearly interest rates.
FIXED_RATE = 0.045
GUARANTEED_RATE = 0.01
LOAN_RATE = 0.03
LOAN_CREDIT = 0.02  # on the part of the account that backs a loan, in the first ten years
LATER_LOAN_CREDIT = 0.03

INSURANCE_RATE_FACTOR = 0.65  # the charge for the cost of insurance over the guaranteed one
POLICY_FEE = 10.0  # a month
UNIT_FEE = 0.3  # a month for each 1,000 of the face amount, in the first ten years
FIRST_TERMS_YEARS = 10
WITHDRAWAL_FEE = 25.0

SURRENDER_CHARGE = 25.0  # for each 1,000 of the face amount at issue
CHARGE_YEARS = 10  # the surrender charge falls by month to nothing

PERSISTENCE = 0.98  # the premium paid in a year over that of the year before

LAST_LAPSE_YEAR = 11  # the last row of the lapse table holds for all later years
SHOCK_LAPSE_FACTOR = 2.0  # in the first year without a surrender charge
GUARANTEE_END_LAPSE = 0.25  # in the year after the no-lapse guarantee, if the policy is worth nothing by then

ACQUISITION_COST = 150.0
MAINTENANCE_COST = 75.0  # a year
PREMIUM_TAX_RATE = 0.02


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
            "withdrawals",
            "expenses",
            "premium_taxes",
            "loan_payments",
            "net_cash_flow",
            "index_credit",
            "death_benefit",
            "monthly_charge",
            "account",
            "fixed_account",
            "segment_total",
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
    yearly_premium = policy_field(float, doc="Planned for the first year")
    paid_monthly = policy_field(bool, doc="Pay the premium monthly, not yearly")
    premium_load = policy_field(float, doc="Share of a premium that does not reach the account")
    index_share = policy_field(float, doc="Share of the money that goes into index segments")
    withdrawal = policy_field(float, doc="A month")
    withdrawal_year = policy_field(int, doc="Policy year withdrawals start in")
    yearly_loan = policy_field(float, doc="Borrowed at the start of a policy year")
    loan_year = policy_field(int, doc="Policy year loans start in")
    guarantee_premium_rate = policy_field(
        float, doc="Yearly premium for each 1,000 of the face amount that keeps the no-lapse guarantee"
    )
    policy_count = policy_field(float)

    # ---- Terms -----------------------------------------------------------------------------------
    @property
    def years(self) -> int:
        return END_AGE - self.issue_age

    @property
    def months(self) -> int:
        return 12 * self.years

    @property
    def guarantee_years(self) -> int:
        if self.issue_age <= 45:
            return 20
        return max(0, 65 - self.issue_age) if self.issue_age <= 60 else 5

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
    def base_lapse(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        out = return_value()
        for year in range(self.years):
            annual = self.table_lookup("lapse", min(year + 1, LAST_LAPSE_YEAR), "rate")
            put(out, year, annual * (SHOCK_LAPSE_FACTOR if year == CHARGE_YEARS else 1.0))
        return out

    @property
    def insurance_rates(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # A month for each 1,000 at risk, guaranteed.
        out = return_value()
        for year in range(self.years):
            rate = self.table_lookup("insurance_rates", self.sex, self.rate_class, self.issue_age, year + 1, "rate")
            put(out, year, rate)
        return out

    @property
    def corridor(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # The least death benefit, as a multiple of the account value.
        out = return_value()
        for year in range(self.years):
            put(out, year, self.table_lookup("corridor", self.issue_age + year, "factor"))
        return out

    # ---- What the policyholder pays in and takes out ---------------------------------------------
    def premium(self, t: int) -> float:
        paid = PERSISTENCE ** (t // 12)
        if self.paid_monthly:
            return self.yearly_premium / 12.0 * paid
        return self.yearly_premium * paid if t % 12 == 0 else 0.0

    def taken(self, t: int) -> float:
        return self.withdrawal if t // 12 + 1 >= self.withdrawal_year else 0.0

    def new_loan(self, t: int) -> float:
        return self.yearly_loan if t % 12 == 0 and t // 12 + 1 >= self.loan_year else 0.0

    def face(self, t: int) -> float:
        # A withdrawal lowers the face amount of the LEVEL form.
        before = self.face_amount if t == 0 else self.face(t - 1)
        if self.benefit_form != "LEVEL":
            return before
        return max(0.0, before - min(self.taken(t), before))

    # ---- Index segments --------------------------------------------------------------------------
    def index_level(self, t: int) -> float:
        # At the start of month t, over its level at issue.
        return (1.0 + INDEX_RETURN) ** (t / 12.0)

    def segments(self, t: int) -> Annotated[Array[float], Shape(SEGMENT_MONTHS)]:
        # Balances by months since the segment began, after everything that month t takes out.
        out = return_value()
        out[0] = self.new_segment(t)
        active = self.active_segments(t)
        if active <= 0.0:
            return out
        for age in range(1, SEGMENT_MONTHS):
            share = self.segments(t - 1)[age - 1] / active
            put(
                out,
                age,
                self.segments(t - 1)[age - 1]
                - self.taken_from_segments(t) * share
                - self.charge_from_segments(t) * share,
            )
        return out

    def active_segments(self, t: int) -> float:
        # The segments that go on in month t.
        if t == 0:
            return 0.0
        return sum(self.segments(t - 1)[age] for age in range(SEGMENT_MONTHS - 1))

    def matured_segment(self, t: int) -> float:
        # Before its index credit.
        return self.segments(t - 1)[SEGMENT_MONTHS - 1] if t > 0 else 0.0

    def index_credit(self, t: int) -> float:
        if t < SEGMENT_MONTHS:
            return 0.0
        growth = self.index_level(t) / self.index_level(t - SEGMENT_MONTHS) - 1.0
        return max(INDEX_FLOOR, min(INDEX_CAP, INDEX_SHARE * growth)) * self.matured_segment(t)

    def segment_total(self, t: int) -> float:
        return sum(self.segments(t)[age] for age in range(SEGMENT_MONTHS))

    # ---- Fixed account ---------------------------------------------------------------------------
    def fixed_opening(self, t: int) -> float:
        # With the premium of the month and the segment that matured.
        before = self.fixed_account(t - 1) if t > 0 else 0.0
        paid = self.premium(t) * (1.0 - self.premium_load)
        return before + paid + (self.matured_segment(t) + self.index_credit(t))

    def taken_from_segments(self, t: int) -> float:
        # The part of a withdrawal or a loan that the fixed account cannot pay.
        missing = self.taken(t) + self.new_loan(t) - max(0.0, self.fixed_opening(t))
        return 0.0 if missing <= 0.0 else min(missing, max(0.0, self.active_segments(t)))

    def fixed_before_charge(self, t: int) -> float:
        return self.fixed_opening(t) - (self.taken(t) + self.new_loan(t) - self.taken_from_segments(t))

    def charge_from_segments(self, t: int) -> float:
        missing = self.monthly_charge(t) - max(0.0, self.fixed_before_charge(t))
        if missing <= 0.0:
            return 0.0
        return min(missing, max(0.0, self.active_segments(t) - self.taken_from_segments(t)))

    def fixed_after_charge(self, t: int) -> float:
        return self.fixed_before_charge(t) - (self.monthly_charge(t) - self.charge_from_segments(t))

    def new_segment(self, t: int) -> float:
        return self.index_share * max(0.0, self.fixed_after_charge(t))

    def fixed_account(self, t: int) -> float:
        return (self.fixed_after_charge(t) - self.new_segment(t)) * (1.0 + monthly_interest(FIXED_RATE))

    # ---- Loan ------------------------------------------------------------------------------------
    def loan(self, t: int) -> float:
        before = self.loan(t - 1) if t > 0 else 0.0
        return (before + self.new_loan(t)) * (1.0 + monthly_interest(LOAN_RATE))

    def loan_credit_m(self, t: int) -> float:
        return monthly_interest(LOAN_CREDIT if t < 12 * FIRST_TERMS_YEARS else LATER_LOAN_CREDIT)

    def loan_backing(self, t: int) -> float:
        # The part of the account that is set aside for the loan, at the start of the month.
        before = self.loan_backing(t - 1) * (1.0 + self.loan_credit_m(t - 1)) if t > 0 else 0.0
        return before + self.new_loan(t)

    # ---- Account value: the segments, the fixed account and what backs the loan ------------------
    def opening_account(self, t: int) -> float:
        # After all that month t brings except its charges.
        before = self.account(t - 1) if t > 0 else 0.0
        return before + self.premium(t) * (1.0 - self.premium_load) + self.index_credit(t) - self.taken(t)

    def death_benefit(self, t: int) -> float:
        benefit = self.face(t)
        if self.benefit_form == "INCREASING":
            benefit += self.opening_account(t)
        return max(benefit, at(self.corridor, t // 12) * self.opening_account(t))

    def at_risk(self, t: int) -> float:
        benefit = self.death_benefit(t) / (1.0 + monthly_interest(GUARANTEED_RATE))
        return max(0.0, benefit - self.opening_account(t))

    def insurance_cost(self, t: int) -> float:
        return INSURANCE_RATE_FACTOR * at(self.insurance_rates, t // 12) / 1000.0 * self.at_risk(t)

    def monthly_charge(self, t: int) -> float:
        fee = UNIT_FEE if t < 12 * FIRST_TERMS_YEARS else 0.0
        return POLICY_FEE + fee * (self.face(t) / 1000.0) + self.insurance_cost(t)

    def interest(self, t: int) -> float:
        fixed = (self.fixed_after_charge(t) - self.new_segment(t)) * monthly_interest(FIXED_RATE)
        return fixed + self.loan_backing(t) * self.loan_credit_m(t)

    def account(self, t: int) -> float:
        return self.opening_account(t) - self.monthly_charge(t) + self.interest(t)

    def surrender_charge(self, t: int) -> float:
        years = (t + 1) / 12.0
        return max(0.0, SURRENDER_CHARGE - SURRENDER_CHARGE / CHARGE_YEARS * years) * self.face_amount / 1000.0

    def surrender_value(self, t: int) -> float:
        # After the loan is paid back.
        return max(0.0, max(0.0, self.account(t) - self.surrender_charge(t)) - self.loan(t))

    # ---- No-lapse guarantee ----------------------------------------------------------------------
    def net_paid_in(self, t: int) -> float:
        before = self.net_paid_in(t - 1) if t > 0 else 0.0
        return before + self.premium(t) - self.taken(t) - self.new_loan(t)

    def guaranteed(self, t: int) -> bool:
        needed = self.guarantee_premium_rate * self.face_amount / 1000.0 / 12.0 * (t + 1)
        return t < 12 * self.guarantee_years and self.net_paid_in(t) >= needed

    # ---- Number of policies ----------------------------------------------------------------------
    def death_rate(self, t: int) -> float:
        return at(self.death_rates, t // 12)

    def lapse_rate(self, t: int) -> float:
        if self.surrender_value(t) <= 0.0:
            if self.guaranteed(t):
                return 0.0
            if t // 12 == self.guarantee_years:
                return monthly_rate(GUARANTEE_END_LAPSE)
        return monthly_rate(min(1.0, at(self.base_lapse, t // 12)))

    def in_force(self, t: int) -> float:
        if t == 0:
            return self.policy_count
        return self.in_force(t - 1) - self.deaths(t - 1) - self.lapses(t - 1)

    def deaths(self, t: int) -> float:
        return self.in_force(t) * self.death_rate(t)

    def lapses(self, t: int) -> float:
        return self.in_force(t) * (1.0 - self.death_rate(t)) * self.lapse_rate(t)

    # ---- Cash flows ------------------------------------------------------------------------------
    def premiums(self, t: int) -> float:
        return self.premium(t) * self.in_force(t)

    def death_claims(self, t: int) -> float:
        return max(0.0, self.death_benefit(t) - self.loan(t)) * self.deaths(t)

    def surrender_claims(self, t: int) -> float:
        return self.surrender_value(t) * self.lapses(t)

    def withdrawals(self, t: int) -> float:
        return max(0.0, self.taken(t) - WITHDRAWAL_FEE) * self.in_force(t)

    def expenses(self, t: int) -> float:
        acquisition = ACQUISITION_COST if t == 0 else 0.0
        return (acquisition + MAINTENANCE_COST / 12.0) * self.in_force(t)

    def premium_taxes(self, t: int) -> float:
        return PREMIUM_TAX_RATE * self.premiums(t)

    def loan_payments(self, t: int) -> float:
        # Lent to policyholders. Loans are paid back out of the claims.
        return self.new_loan(t) * self.in_force(t)

    def net_cash_flow(self, t: int) -> float:
        claims = self.death_claims(t) + self.surrender_claims(t)
        net = self.premiums(t) - claims - self.withdrawals(t) - self.expenses(t) - self.premium_taxes(t)
        return net - self.loan_payments(t)
