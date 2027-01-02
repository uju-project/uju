"""US whole life policies: cash flows by month from the valuation date to age 100.

A policy is either participating or a small final expense policy. A participating policy earns a dividend on every
anniversary, from the interest, mortality and expenses that turned out better than the guarantees. The policyholder
takes it in cash, leaves it on deposit, pays premiums with it, or buys paid-up additions that earn cover and cash
value of their own. A final expense policy pays no dividend, and the graded form returns the premiums with interest
instead of the face amount on a natural death in the first two years.

`t` counts months from the valuation date. A policy can be in force for some years by then, and policy years are
counted from its issue. Premiums and expenses fall at the start of a month, claims, surrenders and dividends at its end.
Per-policy values such as `cash_value(t)` are those at the end of month `t`.

Ported from the uslib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value, round_half_away

__version__ = "0.1"

LAST_AGE = 100  # a policy still in force at this age is paid out
MAX_YEARS = 83  # from the youngest age in the mortality table, 18, to the last, 100

# The premium for each payment, as a share of the annual premium.
HALF_YEAR_FACTOR = 0.515
QUARTER_FACTOR = 0.26265
MONTH_FACTOR = 0.085833
FINAL_HALF_YEAR_FACTOR = 0.52  # final expense policies
FINAL_QUARTER_FACTOR = 0.275
FINAL_MONTH_FACTOR = 0.089

GUARANTEED_RATE = 0.04  # a year, as the two below
DIVIDEND_RATE = 0.06
LOAN_RATE = 0.06

DIVIDEND_MORTALITY = 0.7  # the deaths the dividend scale charges for, over the table's
EXPENSE_DIVIDEND = 25.0  # a year
DIVIDEND_DECIMALS = 2
ADDITION_LOAD = 0.1  # taken from the premium of the paid-up additions rider

MORTALITY_FACTOR = 0.7  # expected deaths over the table's

FINAL_POLICY_FEE = 36.0  # a year
GRADED_YEARS = 2
GRADED_REFUND = 1.1  # of the premiums paid
GRADED_ACCIDENT_SHARE = 0.03  # deaths by accident, which pay the face amount

ACQUISITION_RATE = 0.9  # of the annual premium
ACQUISITION_COST = 250.0
MAINTENANCE_COST = 60.0  # a year
INFLATION = 0.02
PREMIUM_TAX_RATE = 0.02


def monthly_rate(annual: float) -> float:
    """The monthly rate that compounds to an annual decrement in twelve months."""
    return 1.0 - (1.0 - annual) ** (1.0 / 12.0)


def within_year(first: float, last: float, t: int) -> float:
    """The value at the end of month `t`, on a line between the values at the two ends of its policy year."""
    return first + (last - first) * (t % 12 + 1) / 12.0


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=(
            "in_force",
            "premiums",
            "rider_premiums",
            "expenses",
            "premium_taxes",
            "death_claims",
            "surrender_claims",
            "maturity_claims",
            "cash_dividends",
            "loan_payments",
            "net_cash_flow",
            "cash_value",
            "dividend",
            "additions",
            "addition_value",
            "deposit",
            "loan",
            "death_benefit",
            "surrender_value",
        ),
        calc_end="months",
    )

    # ---- Policy data: one row of data/policies/*.parquet -----------------------------------------
    kind = policy_field(str, default="", doc="DIVIDEND, or final expense: FINAL_LEVEL or FINAL_GRADED")
    pay_plan = policy_field(str, default="", doc="Premiums to age 100 or 65, or for 10 or 20 years")
    issue_age = policy_field(int)
    sex = policy_field(str, default="", doc="M or F")
    face_amount = policy_field(float, doc="Death benefit")
    annual_premium = policy_field(float, doc="Of a DIVIDEND policy; the others read the premium_rates table")
    dividend_use = policy_field(str, default="", doc="ADDITIONS, CASH, DEPOSIT, PREMIUM or NONE")
    pay_mode = policy_field(str, default="", doc="A, SA, Q or M: premiums every 12, 6, 3 or 1 months")
    rider_premium = policy_field(float, doc="Yearly premium that buys paid-up additions")
    blend_target = policy_field(float, doc="Death benefit to fill up to with one-year term cover; 0 is none")
    loan_use = policy_field(float, doc="Share of the cash value that is borrowed")
    policy_count = policy_field(float)
    elapsed_years = policy_field(int, doc="Policy years before the valuation date")
    first_additions = policy_field(float, doc="Face amount of the paid-up additions on the valuation date")

    # ---- Terms -----------------------------------------------------------------------------------
    @property
    def years(self) -> int:
        # From issue.
        return LAST_AGE - self.issue_age

    @property
    def months(self) -> int:
        # From the valuation date.
        return 12 * (self.years - self.elapsed_years)

    @property
    def participating(self) -> bool:
        return self.kind == "DIVIDEND"

    @property
    def pay_years(self) -> int:
        if self.pay_plan == "TO_100":
            return self.years
        if self.pay_plan == "TO_65":
            return max(65 - self.issue_age, 1)
        return 10 if self.pay_plan == "PAY_10" else 20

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
            return HALF_YEAR_FACTOR if self.participating else FINAL_HALF_YEAR_FACTOR
        if self.pay_mode == "Q":
            return QUARTER_FACTOR if self.participating else FINAL_QUARTER_FACTOR
        return MONTH_FACTOR if self.participating else FINAL_MONTH_FACTOR

    def year(self, t: int) -> int:
        # Whole policy years before month t, counted from issue.
        return self.elapsed_years + t // 12

    # ---- Tables ----------------------------------------------------------------------------------
    @property
    def mortality(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # Annual rates of the guarantee, one for each policy year and one for age 100.
        out = return_value()
        for year in range(self.years + 1):
            put(out, year, self.table_lookup("mortality", self.sex, self.issue_age + year, "rate"))
        return out

    @property
    def addition_prices(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # The price of one unit of paid-up cover at the start of each policy year.
        out = return_value()
        for year in range(self.years + 1):
            put(out, year, self.table_lookup("addition_prices", self.sex, self.issue_age + year, "price"))
        return out

    @property
    def cash_values(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # Guaranteed, at the start of each policy year.
        out = return_value()
        for year in range(1, self.years + 1):
            value = self.table_lookup("cash_values", self.pay_plan, self.sex, self.issue_age, year, "value")
            put(out, year, self.face_amount / 1000.0 * value)
        return out

    @property
    def guarantee_premium(self) -> float:
        # The yearly net premium that the guaranteed values are built on.
        rate = self.table_lookup("guarantee_premiums", self.pay_plan, self.sex, self.issue_age, "premium")
        return self.face_amount / 1000.0 * rate

    @property
    def full_premium(self) -> float:
        # A year's premium, before a dividend pays a part of it.
        if self.participating:
            return self.annual_premium
        rate = self.table_lookup("premium_rates", self.kind, self.sex, self.issue_age, "rate")
        return self.face_amount / 1000.0 * rate + FINAL_POLICY_FEE

    # ---- Dividends, at the end of a policy year --------------------------------------------------
    @property
    def dividends(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # One for each policy year from the valuation date, and none for the first policy year.
        out = return_value()
        if not self.participating:
            return out
        for year in range(max(self.elapsed_years, 1), self.years):
            opening = within_year(at(self.cash_values, year - 1), at(self.cash_values, year), 11)
            closing = within_year(at(self.cash_values, year), at(self.cash_values, year + 1), 11)
            loan = self.loan_use * opening if year > self.elapsed_years else 0.0
            fund = opening + self.guarantee_premium
            interest = (DIVIDEND_RATE - GUARANTEED_RATE) * (fund - loan) + (LOAN_RATE - GUARANTEED_RATE) * loan
            rate = at(self.mortality, year)
            mortality = (rate - DIVIDEND_MORTALITY * rate) * (self.face_amount - closing)
            total = max(interest + mortality + EXPENSE_DIVIDEND, 0.0)
            put(out, year, round_half_away(total, DIVIDEND_DECIMALS))
        return out

    def dividend(self, t: int) -> float:
        return at(self.dividends, self.year(t)) if t % 12 == 11 else 0.0

    def last_dividend(self, t: int) -> float:
        # Of the policy year before, and 0 in the first year from the valuation date.
        return at(self.dividends, self.year(t) - 1) if t >= 12 else 0.0

    def term_cost(self, t: int) -> float:
        # The price of one unit of one-year term cover for the next policy year, before interest.
        return DIVIDEND_MORTALITY * at(self.mortality, self.year(t) + 1)

    def term_cover(self, t: int) -> float:
        # One-year term cover that fills the gap to the target, as far as this year's dividend pays for it.
        if not self.participating or self.dividend_use != "ADDITIONS" or self.blend_target <= self.face_amount:
            return 0.0
        additions = self.additions(t - t % 12 - 1) if t >= 12 else self.first_additions
        gap = max(self.blend_target - self.face_amount - additions, 0.0)
        cost = self.term_cost(t)
        if gap == 0.0 or cost <= 0.0:
            return gap
        return min(gap, at(self.dividends, self.year(t)) * (1.0 + GUARANTEED_RATE) / cost)

    # ---- Paid-up additions -----------------------------------------------------------------------
    def addition_price(self, t: int) -> float:
        # At the end of month t.
        year = self.year(t)
        return within_year(at(self.addition_prices, year), at(self.addition_prices, year + 1), t)

    def bought_with_dividend(self, t: int) -> float:
        if t % 12 != 11:
            return 0.0
        amount = 0.0
        if self.dividend_use == "ADDITIONS":
            amount = self.dividend(t) - self.term_cost(t) * self.term_cover(t) / (1.0 + GUARANTEED_RATE)
        elif self.dividend_use == "PREMIUM" and t == self.months - 1:
            amount = self.dividend(t)  # there is no later premium to pay with it
        return max(amount, 0.0) / at(self.addition_prices, self.year(t) + 1)

    def bought_with_rider(self, t: int) -> float:
        amount = self.rider_payment(t) * (1.0 - ADDITION_LOAD)
        if t % 12 == 0:
            return amount / at(self.addition_prices, self.year(t))
        return amount / self.addition_price(t - 1)

    def bought_with_excess(self, t: int) -> float:
        # The part of a dividend that is more than the premium it pays.
        if self.dividend_use != "PREMIUM" or t % 12 != 0:
            return 0.0
        return max(self.last_dividend(t) - self.premium_due(t), 0.0) / at(self.addition_prices, self.year(t))

    def additions(self, t: int) -> float:
        # Face amount of the paid-up additions.
        before = self.additions(t - 1) if t > 0 else self.first_additions
        return before + self.bought_with_dividend(t) + self.bought_with_rider(t) + self.bought_with_excess(t)

    # ---- Premiums per policy ---------------------------------------------------------------------
    def premium_due(self, t: int) -> float:
        # For the whole year.
        return self.full_premium if self.year(t) < self.pay_years else 0.0

    def premium(self, t: int) -> float:
        if t % self.pay_interval != 0:
            return 0.0
        due = self.premium_due(t)
        if self.dividend_use == "PREMIUM":
            due = max(due - self.last_dividend(t), 0.0)
        return self.pay_factor * due

    def rider_payment(self, t: int) -> float:
        if not self.participating or t % self.pay_interval != 0 or self.year(t) >= self.pay_years:
            return 0.0
        return self.pay_factor * self.rider_premium

    def premiums_paid(self, t: int) -> float:
        # Since the valuation date. Only the graded form reads it, in its first two policy years.
        if t == 0:
            return self.premium(t)
        return self.premiums_paid(t - 1) + self.premium(t)

    # ---- Values per policy -----------------------------------------------------------------------
    def cash_value(self, t: int) -> float:
        year = self.year(t)
        return within_year(at(self.cash_values, year), at(self.cash_values, year + 1), t)

    def addition_value(self, t: int) -> float:
        return self.additions(t) * self.addition_price(t)

    def deposit(self, t: int) -> float:
        # Dividends left with the insurer, with interest.
        if self.dividend_use != "DEPOSIT":
            return 0.0
        before = self.deposit(t - 1) if t > 0 else 0.0
        return before * (1.0 + DIVIDEND_RATE) ** (1.0 / 12.0) + self.dividend(t)

    def loan(self, t: int) -> float:
        return self.loan_use * self.cash_value(t)

    def loan_payment(self, t: int) -> float:
        # Lent in month t, less the interest that is paid at the end of a policy year.
        before = self.loan(t - 1) if t > 0 else 0.0
        interest = self.loan(t - 12) * LOAN_RATE if t % 12 == 11 and t >= 12 else 0.0
        return self.loan(t) - before - interest

    def death_benefit(self, t: int) -> float:
        if self.kind == "FINAL_GRADED" and self.year(t) < GRADED_YEARS:
            refund = (1.0 - GRADED_ACCIDENT_SHARE) * GRADED_REFUND * self.premiums_paid(t)
            return refund + GRADED_ACCIDENT_SHARE * self.face_amount
        if t == 0:
            return self.face_amount + self.first_additions + self.term_cover(t)
        face = self.face_amount + self.additions(t - 1) + self.term_cover(t)
        return face + self.deposit(t - 1) - self.loan(t - 1)

    def surrender_value(self, t: int) -> float:
        return self.cash_value(t) + self.addition_value(t) + self.deposit(t) - self.loan(t)

    # ---- Number of policies ----------------------------------------------------------------------
    def death_rate(self, t: int) -> float:
        return monthly_rate(min(MORTALITY_FACTOR * at(self.mortality, self.year(t)), 1.0))

    def lapse_rate(self, t: int) -> float:
        year = self.year(t)
        if year >= self.years - 1:
            return 0.0  # the policy is about to be paid out
        if self.participating:
            return monthly_rate(0.05 - 0.03 * min(year, 9) / 9.0)
        if year == 0:
            return monthly_rate(0.12)
        return monthly_rate(0.1 if year == 1 else max(0.1 - 0.04 / 3.0 * (year - 1), 0.06))

    def in_force(self, t: int) -> float:
        if t == 0:
            return self.policy_count
        return self.in_force(t - 1) * (1.0 - self.death_rate(t - 1)) * (1.0 - self.lapse_rate(t - 1))

    def deaths(self, t: int) -> float:
        return self.in_force(t) * self.death_rate(t)

    def survivors(self, t: int) -> float:
        return self.in_force(t) * (1.0 - self.death_rate(t))

    def lapses(self, t: int) -> float:
        return self.survivors(t) * self.lapse_rate(t)

    def stayers(self, t: int) -> float:
        return self.survivors(t) * (1.0 - self.lapse_rate(t))

    # ---- Cash flows ------------------------------------------------------------------------------
    def premiums(self, t: int) -> float:
        return self.premium(t) * self.in_force(t)

    def rider_premiums(self, t: int) -> float:
        return self.rider_payment(t) * self.in_force(t)

    def premium_taxes(self, t: int) -> float:
        return PREMIUM_TAX_RATE * (self.premiums(t) + self.rider_premiums(t))

    def expenses(self, t: int) -> float:
        month = 12 * self.elapsed_years + t
        acquisition = ACQUISITION_RATE * self.premium_due(t) + ACQUISITION_COST if month == 0 else 0.0
        return (acquisition + MAINTENANCE_COST / 12.0 * (1.0 + INFLATION) ** (month / 12.0)) * self.in_force(t)

    def death_claims(self, t: int) -> float:
        return self.death_benefit(t) * self.deaths(t)

    def surrender_claims(self, t: int) -> float:
        return self.surrender_value(t) * self.lapses(t)

    def maturity_claims(self, t: int) -> float:
        if t != self.months - 1:
            return 0.0
        return (self.face_amount + self.additions(t) + self.deposit(t) - self.loan(t)) * self.stayers(t)

    def cash_dividends(self, t: int) -> float:
        return self.dividend(t) * self.survivors(t) if self.dividend_use == "CASH" else 0.0

    def loan_payments(self, t: int) -> float:
        return self.loan_payment(t) * self.stayers(t)

    def net_cash_flow(self, t: int) -> float:
        claims = self.death_claims(t) + self.surrender_claims(t) + self.maturity_claims(t)
        costs = self.expenses(t) + self.premium_taxes(t)
        paid = costs + claims + self.cash_dividends(t) + self.loan_payments(t)
        return self.premiums(t) + self.rider_premiums(t) - paid
