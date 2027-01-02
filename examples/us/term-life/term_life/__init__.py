"""A US level term life policy: cash flows by month from issue to age 95.

The premium is level for the first 10, 15, 20 or 30 years. After that the policy can be kept without new underwriting,
at a premium that jumps and then rises every year. Most policyholders lapse at the jump, and those who stay are in
poorer health than average, so both the lapse rate and the mortality after the level term depend on its size.

`t` counts policy months, and the valuation date is the issue date. Premiums and expenses fall at the start of a month,
claims at its end.

Ported from the uslib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value

__version__ = "0.1"

LAST_AGE = 95  # cover ends at this age
MAX_YEARS = 60  # from the youngest age in the mortality table, 35, to the end of cover

# The death benefits from which the next band of the premium table applies.
BAND_2 = 250000.0
BAND_3 = 500000.0
BAND_4 = 1000000.0

# The premium for each payment, as a share of the annual premium.
HALF_YEAR_FACTOR = 0.52
QUARTER_FACTOR = 0.27
MONTH_FACTOR = 0.08333

# Mortality after the level term: a factor that grows with the jump in premium and wears off by year.
JUMP_MORTALITY_SLOPE = 0.55
JUMP_MORTALITY_MAX = 8.0
JUMP_MORTALITY_MIN = 2.0
JUMP_MORTALITY_STEP = 0.15
JUMP_CLASSES = 5  # rows of the shock_lapse table

PREMIUM_TAX_RATE = 0.02
ACQUISITION_COST = 300.0
MAINTENANCE_COST = 30.0  # a year
INFLATION = 0.02
FIRST_COMMISSION_RATE = 0.8
LEVEL_COMMISSION_RATE = 0.05
LATER_COMMISSION_RATE = 0.02


def monthly_rate(annual: float) -> float:
    """The monthly rate that compounds to an annual decrement in twelve months."""
    return 1.0 - (1.0 - annual) ** (1.0 / 12.0)


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=(
            "in_force",
            "premiums",
            "death_claims",
            "commissions",
            "expenses",
            "premium_taxes",
            "net_cash_flow",
            "deaths",
            "lapses",
        ),
        calc_end="months",
    )

    # ---- Policy data: one row of data/policies/*.parquet -----------------------------------------
    sex = policy_field(str, default="", doc="M or F")
    issue_age = policy_field(int)
    rate_class = policy_field(str, default="", doc="A class of the rate_classes table")
    term = policy_field(int, doc="Years the premium is level")
    face_amount = policy_field(float, doc="Death benefit")
    pay_mode = policy_field(str, default="", doc="A, SA, Q or M: premiums every 12, 6, 3 or 1 months")
    policy_count = policy_field(float)
    jump_mortality = policy_field(float, doc="Mortality factor in the first year after the level term; 0 derives it")

    # ---- Terms -----------------------------------------------------------------------------------
    @property
    def years(self) -> int:
        return LAST_AGE - self.issue_age

    @property
    def months(self) -> int:
        return 12 * self.years

    @property
    def band(self) -> int:
        if self.face_amount < BAND_2:
            return 1
        if self.face_amount < BAND_3:
            return 2
        return 3 if self.face_amount < BAND_4 else 4

    @property
    def pay_interval(self) -> int:
        # Months between two premiums.
        if self.pay_mode == "A":
            return 12
        if self.pay_mode == "SA":
            return 6
        return 3 if self.pay_mode == "Q" else 1

    @property
    def pay_factor(self) -> float:
        if self.pay_mode == "A":
            return 1.0
        if self.pay_mode == "SA":
            return HALF_YEAR_FACTOR
        return QUARTER_FACTOR if self.pay_mode == "Q" else MONTH_FACTOR

    # ---- Premium ---------------------------------------------------------------------------------
    @property
    def annual_premiums(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        out = return_value()
        for year in range(self.years):
            put(
                out,
                year,
                self.table_lookup("premiums", self.term, self.sex, self.rate_class, self.band, year + 1, "premium"),
            )
        return out

    def premium(self, t: int) -> float:
        if t % self.pay_interval != 0:
            return 0.0
        return self.pay_factor * at(self.annual_premiums, t // 12)

    @property
    def jump(self) -> float:
        # The first premium after the level term over the last one in it.
        return at(self.annual_premiums, self.term) / at(self.annual_premiums, self.term - 1)

    # ---- Assumptions -----------------------------------------------------------------------------
    @property
    def first_jump_mortality(self) -> float:
        if self.jump_mortality > 0.0:
            return self.jump_mortality
        return min(JUMP_MORTALITY_MAX, 1.0 + JUMP_MORTALITY_SLOPE * (self.jump - 1.0))

    @property
    def death_rates(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # Monthly, one for each policy year.
        out = return_value()
        class_factor = self.table_lookup("rate_classes", self.rate_class, "factor")
        for year in range(self.years):
            annual = self.table_lookup("mortality", self.issue_age + year, "rate") * class_factor
            if year >= self.term:
                annual *= max(JUMP_MORTALITY_MIN, self.first_jump_mortality - JUMP_MORTALITY_STEP * (year - self.term))
            put(out, year, monthly_rate(min(annual, 1.0)))
        return out

    def death_rate(self, t: int) -> float:
        return at(self.death_rates, t // 12)

    @property
    def shock_lapse_rate(self) -> float:
        # The share that lapses when the level term ends, by the size of the jump.
        for step in range(1, JUMP_CLASSES + 1):
            if self.jump <= self.table_lookup("shock_lapse", step, "jump_to"):
                return self.table_lookup("shock_lapse", step, "rate")
        return self.table_lookup("shock_lapse", JUMP_CLASSES, "rate")

    def lapse_rate(self, t: int) -> float:
        year = t // 12
        if year == self.term - 1:
            # Those who would leave in the last level year wait for its end.
            return self.shock_lapse_rate if t == 12 * self.term - 1 else 0.0
        if year < self.term:
            if year == 0 or year == self.term - 2:
                return monthly_rate(0.06)
            return monthly_rate(0.05 if year == 1 else 0.04)
        if year == self.term:
            return monthly_rate(0.3)
        return monthly_rate(0.15 if year == self.term + 1 else 0.1)

    # ---- Number of policies ----------------------------------------------------------------------
    def in_force(self, t: int) -> float:
        if t == 0:
            return self.policy_count
        return self.in_force(t - 1) * (1.0 - self.death_rate(t - 1)) * (1.0 - self.lapse_rate(t - 1))

    def deaths(self, t: int) -> float:
        return self.in_force(t) * self.death_rate(t)

    def lapses(self, t: int) -> float:
        return self.in_force(t) * (1.0 - self.death_rate(t)) * self.lapse_rate(t)

    # ---- Cash flows ------------------------------------------------------------------------------
    def premiums(self, t: int) -> float:
        return self.premium(t) * self.in_force(t)

    def death_claims(self, t: int) -> float:
        return self.face_amount * self.deaths(t)

    def commissions(self, t: int) -> float:
        if t < 12:
            return FIRST_COMMISSION_RATE * self.premiums(t)
        return (LEVEL_COMMISSION_RATE if t < 12 * self.term else LATER_COMMISSION_RATE) * self.premiums(t)

    def premium_taxes(self, t: int) -> float:
        return PREMIUM_TAX_RATE * self.premiums(t)

    def expenses(self, t: int) -> float:
        acquisition = ACQUISITION_COST * self.policy_count if t == 0 else 0.0
        return acquisition + MAINTENANCE_COST / 12.0 * (1.0 + INFLATION) ** (t / 12.0) * self.in_force(t)

    def net_cash_flow(self, t: int) -> float:
        costs = self.commissions(t) + self.premium_taxes(t) + self.expenses(t)
        return self.premiums(t) - costs - self.death_claims(t)
