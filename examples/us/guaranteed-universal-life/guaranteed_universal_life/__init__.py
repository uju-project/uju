"""US universal life with a no-lapse guarantee: cash flows by month from the valuation date to age 121.

The policy has an account as any universal life policy, but it is sold for its guarantee. A second account, which the
policyholder never receives, is kept on better terms: lower charges and a higher interest rate. As long as that one is
above zero the policy stays in force, even when the account value has run out, and the insurer gives up the charges it
can no longer take. Once both are empty the policy ends after a grace period. On some policies the policyholder can
hand the policy back on two anniversaries and get a share of the premiums.

`t` counts months from the valuation date. A policy can be in force for some time by then, and policy years are counted
from its issue. Premiums, charges and expenses fall at the start of a month, interest, claims and surrenders at its end.
Per-policy values such as `account(t)` are those at the end of month `t`.

Ported from the uslib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value, round_half_away

__version__ = "0.1"

END_AGE = 121  # charges end at this age, and the projection with them
MAX_YEARS = 76  # from the youngest age in the mortality table, 45, to the last, 120

# Yearly interest rates.
CREDITED_RATE = 0.035
GUARANTEED_RATE = 0.02
GUARANTEE_ACCOUNT_RATE = 0.055

# The charge for the cost of insurance over the guaranteed one, in each account.
INSURANCE_RATE_FACTOR = 0.65
GUARANTEE_RATE_FACTOR = 0.55

GUARANTEE_ACCOUNT_LOAD = 0.08  # share of a premium that does not reach the guarantee account
POLICY_FEE = 5.5  # a month
UNIT_FEE = 0.2  # a month for each 1,000 of the face amount
GUARANTEE_UNIT_FEE = 0.05  # as above, in the guarantee account

GRACE_MONTHS = 2
SURRENDER_CHARGE = 18.0  # for each 1,000 of the face amount
CHARGE_YEARS = 15  # the surrender charge falls by month to nothing
REFUND_LIMIT = 0.4  # of the face amount

# Mortality improves every year after the valuation date, at a rate that falls to nothing between two ages.
IMPROVEMENT = 0.01
IMPROVEMENT_FULL_AGE = 85
IMPROVEMENT_END_AGE = 95
IMPROVEMENT_YEARS = 20

# Factors on the yearly lapse rate.
LAST_LAPSE_YEAR = 21  # the last row of the lapse table holds for all later years
LIFETIME_GUARANTEE_LAPSE = 0.55
SINGLE_PREMIUM_LAPSE = 0.6
ONLY_GUARANTEE_LAPSE = 0.6  # the account value has run out and the guarantee holds
NO_GUARANTEE_LAPSE = 2.0
MIN_LAPSE = 0.003
MAX_LAPSE = 0.5

ACQUISITION_COST = 300.0
ACQUISITION_RATE = 0.9  # of the premiums of the first year
MAINTENANCE_COST = 75.0  # a year
CLAIM_COST = 300.0
INFLATION = 0.025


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
            "refund_claims",
            "expenses",
            "net_cash_flow",
            "account",
            "guarantee_account",
            "forgone_charge",
            "ended",
        ),
        calc_end="months",
    )

    # ---- Policy data: one row of data/policies/*.parquet -----------------------------------------
    issue_age = policy_field(int)
    sex = policy_field(str, default="", doc="M or F")
    rate_class = policy_field(str, default="", doc="A class of the rate_classes table")
    face_amount = policy_field(float, doc="Death benefit")
    guarantee_age = policy_field(int, doc="Age the premium keeps the policy in force to; 121 is for life")
    single_premium = policy_field(bool, doc="Pay once at issue, not every year")
    yearly_premium = policy_field(float, doc="Or the single premium")
    persistence = policy_field(float, doc="Share of the premium that is paid")
    premium_load = policy_field(float, doc="Share of a premium that does not reach the account")
    refund_option = policy_field(bool, doc="Let the policyholder hand the policy back for a share of the premiums")
    rate_decimals = policy_field(int, doc="Decimals of the insurance rates; -1 does not round")
    policy_count = policy_field(float)
    elapsed_months = policy_field(int, doc="Policy months before the valuation date")
    first_account = policy_field(float, doc="Account value on the valuation date")
    first_guarantee_account = policy_field(float)
    first_premiums_paid = policy_field(float)

    # ---- Terms -----------------------------------------------------------------------------------
    @property
    def years(self) -> int:
        # From issue.
        return END_AGE - self.issue_age

    @property
    def months(self) -> int:
        # From the valuation date.
        return 12 * self.years - self.elapsed_months

    def year(self, t: int) -> int:
        # Whole policy years before month t, counted from issue.
        return (self.elapsed_months + t) // 12

    def anniversary(self, t: int) -> bool:
        return (self.elapsed_months + t) % 12 == 0

    # ---- Tables: one value for each policy year --------------------------------------------------
    @property
    def insurance_rates(self) -> Annotated[Array[float], Shape(MAX_YEARS, 2)]:
        # A month for each 1,000 at risk, in the account and in the guarantee account.
        out = return_value()
        for year in range(self.years):
            rate = self.table_lookup("insurance_rates", self.sex, self.rate_class, self.issue_age + year, "rate") / 12.0
            for i in range(2):
                charged = (INSURANCE_RATE_FACTOR if i == 0 else GUARANTEE_RATE_FACTOR) * rate
                out[year, i] = charged if self.rate_decimals < 0 else round_half_away(charged, self.rate_decimals)
        return out

    @property
    def corridor(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # The least death benefit, as a multiple of the account value.
        out = return_value()
        for year in range(self.years):
            put(out, year, self.table_lookup("corridor", self.issue_age + year, "factor"))
        return out

    @property
    def improvements(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # What is left of the table's mortality, by year since the valuation date.
        out = return_value()
        left = 1.0
        for year in range(MAX_YEARS):
            put(out, year, left)
            if year >= IMPROVEMENT_YEARS:
                continue
            age = self.issue_age + self.year(0) + year
            rate = IMPROVEMENT
            if age >= IMPROVEMENT_END_AGE:
                rate = 0.0
            elif age > IMPROVEMENT_FULL_AGE:
                rate *= (IMPROVEMENT_END_AGE - age) / (IMPROVEMENT_END_AGE - IMPROVEMENT_FULL_AGE)
            left *= 1.0 - rate
        return out

    @property
    def mortality(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        out = return_value()
        factor = self.table_lookup("rate_classes", self.rate_class, "factor")
        for year in range(self.years):
            put(out, year, self.table_lookup("mortality", self.issue_age + year, "rate") * factor)
        return out

    @property
    def base_lapse(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        out = return_value()
        for year in range(self.years):
            rate = self.table_lookup("lapse", min(year + 1, LAST_LAPSE_YEAR), "rate")
            if self.guarantee_age >= END_AGE:
                rate *= LIFETIME_GUARANTEE_LAPSE
            put(out, year, rate * (SINGLE_PREMIUM_LAPSE if self.single_premium else 1.0))
        return out

    @property
    def refund_shares(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # Of the premiums paid, when the policy is handed back on the anniversary of a year.
        out = return_value()
        for year in range(self.years if self.refund_option else 0):
            put(out, year, self.table_lookup("refunds", year, "share", default=0.0))
        return out

    @property
    def refund_uses(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # The share of policies handed back.
        out = return_value()
        for year in range(self.years if self.refund_option else 0):
            put(out, year, self.table_lookup("refunds", year, "use", default=0.0))
        return out

    # ---- Account value per policy ----------------------------------------------------------------
    def premium(self, t: int) -> float:
        if not self.anniversary(t) or (self.single_premium and self.year(t) > 0):
            return 0.0
        return self.yearly_premium * self.persistence

    def premiums_paid(self, t: int) -> float:
        before = self.first_premiums_paid if t == 0 else self.premiums_paid(t - 1)
        return before + self.premium(t)

    def opening_account(self, t: int) -> float:
        # With the premium of the month.
        before = self.first_account if t == 0 else self.account(t - 1)
        return before + self.premium(t) * (1.0 - self.premium_load)

    @property
    def fee(self) -> float:
        return POLICY_FEE + UNIT_FEE * (self.face_amount / 1000.0)

    def account_after_fee(self, t: int) -> float:
        # Below zero when the account cannot pay the fee.
        return self.opening_account(t) - self.fee

    def death_benefit(self, t: int) -> float:
        return max(self.face_amount, at(self.corridor, self.year(t)) * max(self.account_after_fee(t), 0.0))

    def at_risk(self, t: int) -> float:
        benefit = self.death_benefit(t) / (1.0 + monthly_interest(GUARANTEED_RATE))
        return max(0.0, benefit - max(self.account_after_fee(t), 0.0))

    def insurance_cost(self, t: int) -> float:
        return self.insurance_rates[self.year(t), 0] / 1000.0 * self.at_risk(t)

    def forgone_charge(self, t: int) -> float:
        # The part of the month's charges that the account is too small to pay.
        fee = min(self.fee, max(self.opening_account(t), 0.0))
        cost = min(self.insurance_cost(t), max(self.account_after_fee(t), 0.0))
        return self.fee + self.insurance_cost(t) - (fee + cost)

    def invested(self, t: int) -> float:
        return max(0.0, self.account_after_fee(t) - self.insurance_cost(t))

    def account(self, t: int) -> float:
        return self.invested(t) + self.invested(t) * monthly_interest(CREDITED_RATE)

    def surrender_value(self, t: int) -> float:
        years = (self.elapsed_months + t + 1) / 12.0
        charge = max(0.0, SURRENDER_CHARGE - SURRENDER_CHARGE / CHARGE_YEARS * years) * self.face_amount / 1000.0
        return max(0.0, self.account(t) - charge)

    # ---- The guarantee ---------------------------------------------------------------------------
    def guarantee_after_fee(self, t: int) -> float:
        before = self.first_guarantee_account if t == 0 else self.guarantee_account(t - 1)
        premium = self.premium(t) * (1.0 - GUARANTEE_ACCOUNT_LOAD)
        return before + premium - GUARANTEE_UNIT_FEE * (self.face_amount / 1000.0)

    def guarantee_at_risk(self, t: int) -> float:
        benefit = self.death_benefit(t) / (1.0 + monthly_interest(GUARANTEE_ACCOUNT_RATE))
        return max(0.0, benefit - max(self.guarantee_after_fee(t), 0.0))

    def guarantee_invested(self, t: int) -> float:
        cost = self.insurance_rates[self.year(t), 1] / 1000.0 * self.guarantee_at_risk(t)
        return self.guarantee_after_fee(t) - cost

    def guarantee_account(self, t: int) -> float:
        return self.guarantee_invested(t) + self.guarantee_invested(t) * monthly_interest(GUARANTEE_ACCOUNT_RATE)

    def grace(self, t: int) -> int:
        # Months in a row that neither account has paid for.
        if self.ended(t):
            return 0
        if self.account_after_fee(t) - self.insurance_cost(t) >= 0.0 or self.guarantee_invested(t) > 0.0:
            return 0
        return (self.grace(t - 1) if t > 0 else 0) + 1

    def ended(self, t: int) -> bool:
        # The policy has ended at the start of the month because the grace period ran out.
        if t == 0:
            return False
        return self.ended(t - 1) or self.grace(t - 1) >= GRACE_MONTHS

    # ---- Number of policies ----------------------------------------------------------------------
    def death_rate(self, t: int) -> float:
        return monthly_rate(min(at(self.mortality, self.year(t)) * at(self.improvements, t // 12), 1.0))

    def lapse_rate(self, t: int) -> float:
        factor = 1.0
        if self.guarantee_account(t) <= 0.0:
            factor = NO_GUARANTEE_LAPSE
        elif self.account(t) <= 0.0:
            factor = ONLY_GUARANTEE_LAPSE
        return monthly_rate(min(MAX_LAPSE, max(MIN_LAPSE, at(self.base_lapse, self.year(t)) * factor)))

    def refund_rate(self, t: int) -> float:
        return at(self.refund_uses, self.year(t)) if self.anniversary(t) else 0.0

    def in_force(self, t: int) -> float:
        if t == 0:
            return self.policy_count
        if self.ended(t):
            return 0.0
        return self.in_force(t - 1) - self.deaths(t - 1) - self.lapses(t - 1) - self.refunded(t - 1)

    def deaths(self, t: int) -> float:
        return self.in_force(t) * self.death_rate(t)

    def lapses(self, t: int) -> float:
        return self.in_force(t) * (1.0 - self.death_rate(t)) * self.lapse_rate(t)

    def refunded(self, t: int) -> float:
        return self.in_force(t) * (1.0 - self.death_rate(t)) * (1.0 - self.lapse_rate(t)) * self.refund_rate(t)

    # ---- Cash flows ------------------------------------------------------------------------------
    def premiums(self, t: int) -> float:
        return self.premium(t) * self.in_force(t)

    def death_claims(self, t: int) -> float:
        return self.death_benefit(t) * self.deaths(t)

    def surrender_claims(self, t: int) -> float:
        return self.surrender_value(t) * self.lapses(t)

    def refund_claims(self, t: int) -> float:
        share = at(self.refund_shares, self.year(t)) if self.anniversary(t) else 0.0
        return max(0.0, min(share * self.premiums_paid(t), REFUND_LIMIT * self.face_amount)) * self.refunded(t)

    def expenses(self, t: int) -> float:
        acquisition = ACQUISITION_COST if self.elapsed_months + t == 0 else 0.0
        if self.year(t) == 0:
            acquisition += ACQUISITION_RATE * self.premium(t)
        maintenance = MAINTENANCE_COST / 12.0 * (1.0 + INFLATION) ** self.year(t)
        return (acquisition + maintenance) * self.in_force(t) + CLAIM_COST * self.deaths(t)

    def net_cash_flow(self, t: int) -> float:
        claims = self.death_claims(t) + self.surrender_claims(t) + self.refund_claims(t)
        return self.premiums(t) - claims - self.expenses(t)
