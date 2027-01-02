"""Korean pension savings: cash flows by month from issue to the last annuity payment.

Premiums are paid for a number of years into an account that earns a declared rate with a guaranteed minimum. At the start
age the account buys an annuity, either for life with a guaranteed number of years or for a fixed number of years. The
law gives a tax credit on the premiums and taxes what is paid out.

`t` counts policy months, and the valuation date is the issue date. Premiums, expenses and annuity payments fall at the
start of a month, and deaths and surrenders at its end. `account_value(t)` is at the start of month `t`; values that end
in `_end` are at its end.

Ported from the krlib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value

__version__ = "0.1"

LAST_AGE = 120  # in the mortality table
MAX_YEARS = 121

MORTALITY_FACTOR = 1.15  # expected deaths over the table's

# Charges. The first two are shares of the premium.
ACQUISITION_CHARGE = 0.015
ACQUISITION_CHARGE_MONTHS = 84
ADMINISTRATION_CHARGE = 0.03
PAID_UP_CHARGE = 0.0067  # taken from the account once premiums end
EXTRA_PREMIUM_CHARGE = 0.02
ANNUITY_CHARGE = 0.005  # of each payment

MINIMUM_FUND_RATIO = 1.001  # of the premiums paid, when the annuity starts

# The surrender charge falls to zero over five years, and the law caps it.
CHARGE_YEARS = 5
CAP_RATE = 0.03
PARTICIPATING_CAP_RATE = 0.04
CAP_MAX_TERM = 12
CAP_LEVEL_YEARS = 10
CAP_INTEREST_RATE = 0.025

HOLIDAY_START = 96  # the month a premium holiday starts

LOAN_MONTH = 180
LOAN_SHARE = 0.5  # of the surrender value
LOAN_RATE = 0.04
DIVIDEND_INTEREST_RATE = 0.0215

ACQUISITION_COST = 200000.0
SAVING_COST = 30000.0  # a year
PAYOUT_COST = 20000.0  # a year
CLAIM_COST = 30000.0
INFLATION = 0.02

# Income tax, with the local tax on top of it.
TAX_CREDIT_RATE = 0.165
TAX_CREDIT_LIMIT = 6000000.0  # of premiums a year
SURRENDER_TAX_RATE = 0.165
FIRST_ANNUITY_AGE = 55  # of the yearly limit on payments taxed as a pension
FIRST_ANNUITY_YEARS = 5
LIMIT_YEARS = 11
LIMIT_FACTOR = 1.2


def monthly_rate(annual: float) -> float:
    """The monthly rate that compounds to an annual decrement in twelve months."""
    return 1.0 - (1.0 - annual) ** (1.0 / 12.0)


def monthly_mortality(annual: float, t: int) -> float:
    """As `monthly_rate`, but a certain death is spread evenly over the twelve months of its year."""
    if annual >= 1.0:
        return 1.0 / (12 - t % 12)
    return monthly_rate(annual)


def monthly_interest(annual: float) -> float:
    return (1.0 + annual) ** (1.0 / 12.0) - 1.0


def guaranteed_rate(year: int) -> float:
    """The lowest crediting rate, by policy year."""
    if year < 5:
        return 0.0125
    return 0.01 if year < 10 else 0.005


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=(
            "in_force",
            "premiums",
            "annuity_payments",
            "death_claims",
            "surrender_claims",
            "expenses",
            "claim_expenses",
            "loans_paid",
            "net_cash_flow",
            "account_value",
            "surrender_value_end",
            "payment",
            "tax_credit",
            "surrender_tax_end",
            "annuity_tax",
            "payment_limit",
        ),
        calc_end="months",
    )

    # ---- Policy data: one row of data/policies/*.parquet -----------------------------------------
    sex = policy_field(str, doc="M or F")
    issue_age = policy_field(int)
    pay_term = policy_field(int, doc="Years premiums are paid")
    start_age = policy_field(int, doc="Age the annuity starts at, before a premium holiday moves it")
    annual_premium = policy_field(float)
    extra_premium = policy_field(float, doc="A year, on top of annual_premium")
    payout = policy_field(str, doc="LIFE or CERTAIN")
    payout_years = policy_field(int, doc="Years the annuity is paid; on LIFE the guaranteed years")
    mortality_basis = policy_field(
        str, doc="Table that prices the annuity: ISSUE, REVISED, or BETTER for the one that pays more"
    )
    minimum_fund = policy_field(bool, doc="Guarantee the premiums paid when the annuity starts")
    surrender_charge_rate = policy_field(float, doc="Of the annual premium, in the first year")
    holiday_years = policy_field(int, doc="Years without premiums; they come later instead")
    takes_loan = policy_field(bool)
    participating = policy_field(bool)
    dividend_rate = policy_field(float, doc="A year, of the account value")
    lapse_basis = policy_field(str, doc="A row of the lapse table")
    first_declared_rate = policy_field(float, doc="Crediting rate of the first five years, before the guaranteed rate")
    declared_rate = policy_field(float, doc="The same for later years")
    policy_count = policy_field(float)

    # ---- Terms -----------------------------------------------------------------------------------
    @property
    def premium_end(self) -> int:
        return 12 * (self.pay_term + self.holiday_years)

    @property
    def annuity_start(self) -> int:
        return 12 * (self.start_age - self.issue_age + self.holiday_years)

    @property
    def years(self) -> int:
        if self.payout == "CERTAIN":
            return self.annuity_start // 12 + self.payout_years
        return LAST_AGE - self.issue_age + 1

    @property
    def months(self) -> int:
        return 12 * self.years

    def on_holiday(self, t: int) -> bool:
        return HOLIDAY_START <= t < HOLIDAY_START + 12 * self.holiday_years

    def pays_premium(self, t: int) -> bool:
        return t < self.premium_end and not self.on_holiday(t)

    # ---- Assumptions -----------------------------------------------------------------------------
    def credited_rate(self, t: int) -> float:
        # A year.
        declared = self.first_declared_rate if t < 60 else self.declared_rate
        return max(declared, guaranteed_rate(t // 12))

    @property
    def mortality_table(self) -> str:
        if self.mortality_basis != "BETTER":
            return self.mortality_basis
        if self.payout == "CERTAIN" or at(self.life_factors, 0) <= at(self.life_factors, 1):
            return "ISSUE"
        return "REVISED"

    @property
    def mortality(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # Annual rates of the table, one for each policy year.
        out = return_value()
        for year in range(self.years):
            put(
                out, year, self.table_lookup("mortality", self.mortality_table, self.sex, self.issue_age + year, "rate")
            )
        return out

    def death_rate(self, t: int) -> float:
        return monthly_mortality(min(MORTALITY_FACTOR * at(self.mortality, t // 12), 1.0), t)

    @property
    def lapse_rates(self) -> Annotated[Array[float], Shape(12)]:
        # By policy year from 1 to 11, which stands for all later ones. Number 0 is the rate once premiums end.
        out = return_value()
        for year in range(12):
            put(out, year, self.table_lookup("lapse", self.lapse_basis, year, "rate"))
        return out

    def surrender_rate(self, t: int) -> float:
        # An annuity in payment cannot be surrendered.
        if t >= self.annuity_start:
            return 0.0
        return monthly_rate(at(self.lapse_rates, 0 if t >= self.premium_end else min(t // 12, 10) + 1))

    # ---- Account per policy ----------------------------------------------------------------------
    @property
    def premium(self) -> float:
        # A month.
        return self.annual_premium / 12.0

    @property
    def total_premium(self) -> float:
        return self.premium + self.extra_premium / 12.0

    def premium_invested(self, t: int) -> float:
        if not self.pays_premium(t):
            return 0.0
        acquisition = ACQUISITION_CHARGE if t < ACQUISITION_CHARGE_MONTHS else 0.0
        extra = self.extra_premium / 12.0 * (1.0 - EXTRA_PREMIUM_CHARGE)
        return self.premium * (1.0 - acquisition - ADMINISTRATION_CHARGE) + extra

    def account_charge(self, t: int) -> float:
        # Charges that are not taken from a premium.
        if self.on_holiday(t):
            acquisition = ACQUISITION_CHARGE if t < ACQUISITION_CHARGE_MONTHS else 0.0
            return self.premium * (acquisition + ADMINISTRATION_CHARGE)
        return self.premium * PAID_UP_CHARGE if t >= self.premium_end else 0.0

    def account_value(self, t: int) -> float:
        return 0.0 if t == 0 else self.account_value_end(t - 1)

    def account_value_end(self, t: int) -> float:
        if t >= self.annuity_start:
            return 0.0
        value = self.account_value(t) + self.premium_invested(t) - self.account_charge(t)
        return value * (1.0 + monthly_interest(self.credited_rate(t)))

    @property
    def surrender_charge_cap(self) -> float:
        loading = 0.0
        for month in range(12 * self.pay_term):
            acquisition = ACQUISITION_CHARGE if month < ACQUISITION_CHARGE_MONTHS else 0.0
            loading += self.premium * (
                acquisition + (ADMINISTRATION_CHARGE if month < self.premium_end else PAID_UP_CHARGE)
            )
        net = self.annual_premium - loading / min(self.pay_term, CAP_LEVEL_YEARS)
        rate = PARTICIPATING_CAP_RATE if self.participating else CAP_RATE
        taken = 0.0
        for year in range(min(self.pay_term, ACQUISITION_CHARGE_MONTHS // 12)):
            taken += self.annual_premium * ACQUISITION_CHARGE / (1.0 + CAP_INTEREST_RATE) ** year
        return max(0.0, rate * net * min(self.pay_term, CAP_MAX_TERM) - taken)

    def surrender_charge_end(self, t: int) -> float:
        years = max((t + 1) / 12.0, 1.0)
        charge = (
            self.surrender_charge_rate * self.annual_premium * max(0.0, (CHARGE_YEARS - years) / (CHARGE_YEARS - 1.0))
        )
        return min(charge, self.surrender_charge_cap)

    def surrender_value_end(self, t: int) -> float:
        return max(0.0, self.account_value_end(t) - self.surrender_charge_end(t))

    def loan_end(self, t: int) -> float:
        # The loan is never more than the surrender value.
        if not self.takes_loan or t < LOAN_MONTH - 1:
            return 0.0
        if t == LOAN_MONTH - 1:
            return LOAN_SHARE * self.surrender_value_end(t)
        return min(self.loan_end(t - 1) * (1.0 + monthly_interest(LOAN_RATE)), self.surrender_value_end(t))

    def dividends_end(self, t: int) -> float:
        # Dividends are kept apart from the account until the annuity starts.
        before = self.dividends_end(t - 1) if t > 0 else 0.0
        return (before + self.dividend_rate / 12.0 * self.account_value(t)) * (
            1.0 + monthly_interest(DIVIDEND_INTEREST_RATE)
        )

    # ---- Annuity per policy ----------------------------------------------------------------------
    @property
    def premiums_paid(self) -> float:
        # Up to the start of the annuity.
        total = 0.0
        for month in range(self.annuity_start):
            if month < self.premium_end and not HOLIDAY_START <= month < HOLIDAY_START + 12 * self.holiday_years:
                total += self.total_premium
        return total

    @property
    def fund(self) -> float:
        # What buys the annuity.
        last = self.annuity_start - 1
        value = self.account_value_end(last)
        if self.minimum_fund:
            value = max(value, MINIMUM_FUND_RATIO * self.premiums_paid)
        return max(0.0, value + self.dividends_end(last) - self.loan_end(last))

    @property
    def start_rate(self) -> float:
        # The crediting rate when the annuity starts.
        return max(
            self.first_declared_rate if self.annuity_start < 60 else self.declared_rate,
            guaranteed_rate(self.annuity_start // 12),
        )

    @property
    def life_factors(self) -> Annotated[Array[float], Shape(2)]:
        # The value of 1 a year for life, paid monthly, on the ISSUE and the REVISED table.
        out = return_value()
        age = self.issue_age + self.annuity_start // 12
        for number in range(2):
            basis = "ISSUE" if number == 0 else "REVISED"
            total = 0.0
            alive = 1.0
            for year in range(LAST_AGE - age + 1):
                total += max(1.0 if year < self.payout_years else 0.0, alive) / (1.0 + self.start_rate) ** year
                alive *= 1.0 - self.table_lookup("mortality", basis, self.sex, age + year, "rate")
            put(out, number, total - 11.0 / 24.0)
        return out

    @property
    def annuity_factor(self) -> float:
        if self.payout == "LIFE":
            return at(self.life_factors, 0 if self.mortality_table == "ISSUE" else 1)
        rate = self.start_rate
        discount = rate / (1.0 + rate)
        return (1.0 - (1.0 + rate) ** (-self.payout_years)) / (12.0 * (1.0 - (1.0 - discount) ** (1.0 / 12.0)))

    def payment(self, t: int) -> float:
        if t < self.annuity_start:
            return 0.0
        return self.fund / self.annuity_factor * (1.0 - ANNUITY_CHARGE) / 12.0

    # ---- Number of policies ----------------------------------------------------------------------
    def saving(self, t: int) -> float:
        # Policies before the annuity starts. The number stays from then on.
        if t == 0:
            return self.policy_count
        if t > self.annuity_start:
            return self.saving(t - 1)
        return (self.saving(t - 1) - self.saving(t - 1) * self.death_rate(t - 1)) * (1.0 - self.surrender_rate(t - 1))

    def living(self, t: int) -> float:
        # The chance that the insured person is alive.
        return 1.0 if t == 0 else self.living_end(t - 1)

    def living_end(self, t: int) -> float:
        return self.living(t) * (1.0 - self.death_rate(t))

    @property
    def starters(self) -> float:
        return self.saving(self.annuity_start)

    @property
    def living_at_start(self) -> float:
        return self.living(self.annuity_start)

    def in_force(self, t: int) -> float:
        if t <= self.annuity_start:
            return self.saving(t)
        if self.payout == "CERTAIN":
            return self.starters
        guaranteed = 1.0 if t - self.annuity_start < 12 * self.payout_years else 0.0
        return self.starters * max(guaranteed, self.living(t) / self.living_at_start)

    def deaths(self, t: int) -> float:
        # Once the annuity is paid, policies that end.
        if t < self.annuity_start:
            return self.in_force(t) * self.death_rate(t)
        if self.payout == "CERTAIN" or t - self.annuity_start < 12 * self.payout_years - 1:
            return 0.0
        left = self.starters * (self.living_end(t) / self.living_at_start) if t < self.months - 1 else 0.0
        return max(0.0, self.in_force(t) - left)

    def surrenders(self, t: int) -> float:
        return (self.in_force(t) - self.deaths(t)) * self.surrender_rate(t)

    # ---- Cash flows ------------------------------------------------------------------------------
    def premiums(self, t: int) -> float:
        return self.total_premium * self.in_force(t) if self.pays_premium(t) else 0.0

    def annuity_payments(self, t: int) -> float:
        return self.payment(t) * self.in_force(t)

    def death_claims(self, t: int) -> float:
        return max(0.0, self.account_value_end(t) - self.loan_end(t)) * self.deaths(t)

    def surrender_claims(self, t: int) -> float:
        return max(0.0, self.surrender_value_end(t) - self.loan_end(t)) * self.surrenders(t)

    def expenses(self, t: int) -> float:
        acquisition = ACQUISITION_COST * self.in_force(t) if t == 0 else 0.0
        yearly = SAVING_COST if t < self.annuity_start else PAYOUT_COST
        return acquisition + yearly / 12.0 * (1.0 + INFLATION) ** (t // 12) * self.in_force(t)

    def claim_expenses(self, t: int) -> float:
        return CLAIM_COST * self.deaths(t) if t < self.annuity_start else 0.0

    def loans_paid(self, t: int) -> float:
        return self.loan_end(t - 1) * self.in_force(t) if t == LOAN_MONTH else 0.0

    def net_cash_flow(self, t: int) -> float:
        claims = self.annuity_payments(t) + self.death_claims(t) + self.surrender_claims(t)
        return self.premiums(t) - claims - self.expenses(t) - self.claim_expenses(t) - self.loans_paid(t)

    # ---- Tax per policy --------------------------------------------------------------------------
    def tax_credit(self, t: int) -> float:
        if not self.pays_premium(t):
            return 0.0
        return min(self.annual_premium + self.extra_premium, TAX_CREDIT_LIMIT) * TAX_CREDIT_RATE / 12.0

    def surrender_tax_end(self, t: int) -> float:
        return SURRENDER_TAX_RATE * self.surrender_value_end(t)

    def annuity_tax_rate(self, t: int) -> float:
        if t < self.annuity_start:
            return 0.0
        age = self.issue_age + t // 12
        if self.payout == "LIFE" or age >= 80:
            return 0.033
        return 0.044 if age >= 70 else 0.055

    def annuity_tax(self, t: int) -> float:
        return self.payment(t) * self.annuity_tax_rate(t)

    def payment_limit(self, t: int) -> float:
        # Payments in a year above this are taxed as other income. There is no limit from the eleventh year on.
        if t < self.annuity_start:
            return 0.0
        first_age = max(FIRST_ANNUITY_AGE, self.issue_age + FIRST_ANNUITY_YEARS)
        year = max(1, self.issue_age + t // 12 - first_age + 1)
        if year >= LIMIT_YEARS:
            return self.fund
        return self.fund / (LIMIT_YEARS - year) * LIMIT_FACTOR
