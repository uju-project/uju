"""US variable universal life: cash flows by month from the valuation date to age 121.

Premiums are invested in an equity fund, a bond fund and a fixed account, in shares the policyholder chose at issue.
The funds belong to a separate account and their returns go to the policyholder, less the fund expenses and a charge for
mortality and expense risk. Every month the insurer takes its fee and the cost of insurance out of all three in
proportion. The death benefit is the face amount (LEVEL) or the face amount plus the account value (INCREASING), and
never less than a multiple of the account value, so that the policy counts as life insurance for tax.

`net_cash_flow` counts all payments to and from the policyholder. `insurer_cash_flow` is the insurer's own share of
them: the charges it earns less the part of the death benefit that the account does not cover and its costs.

`t` counts months from the valuation date. A policy can be in force for some time by then, and policy years are counted
from its issue. Premiums, charges and expenses fall at the start of a month, returns, claims and surrenders at its end.
Per-policy values such as `account(t)` are those at the end of month `t`.

Ported from the uslib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value

__version__ = "0.1"

LAST_AGE = 121  # of the mortality table; no premium is due and no charge is taken at this age
MAX_YEARS = 104  # from the youngest age in the mortality table, 18, to the last

# The parts of the account, in the order of the arrays below.
EQUITY = 0
BOND = 1
FIXED = 2
PARTS = 3
RETURN_MONTHS = 2  # rows of a scenario in the returns table; the last holds for all later months

EQUITY_FUND_EXPENSE = 0.0075  # a year, as the rates below
BOND_FUND_EXPENSE = 0.0055
RISK_CHARGE = 0.0045  # mortality and expense risk, on the two funds
FIXED_RATE = 0.01
LOAN_CREDIT = 0.01  # on the part of the account that backs a loan
LOAN_RATE = 0.02
LATER_LOAN_RATE = 0.0105  # from the tenth policy year
LOAN_RATE_YEARS = 9

INSURANCE_RATE_FACTOR = 0.5  # the charge for the cost of insurance over the guaranteed one
POLICY_FEE = 10.0  # a month
UNIT_FEE = 0.2  # a month for each 1,000 of the face amount

SURRENDER_CHARGE = 18.0  # for each 1,000 of the face amount
CHARGE_YEARS = 14  # the surrender charge falls by year to nothing

LAST_LAPSE_YEAR = 11  # the last row of the lapse table holds for all later years

MAINTENANCE_COST = 75.0  # a year
PREMIUM_TAX_RATE = 0.02


def monthly_rate(annual: float) -> float:
    """The monthly rate that compounds to an annual decrement in twelve months."""
    return 1.0 - (1.0 - annual) ** (1.0 / 12.0)


def monthly_interest(annual: float) -> float:
    return (1.0 + annual) ** (1.0 / 12.0) - 1.0


def benefit_on(face: float, form: str, corridor: float, account: float) -> float:
    """The death benefit when the account is worth `account`."""
    return max(face + account if form == "INCREASING" else face, corridor * account)


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=(
            "in_force",
            "premiums",
            "death_claims",
            "surrender_claims",
            "expenses",
            "premium_taxes",
            "net_cash_flow",
            "insurer_cash_flow",
            "death_benefit",
            "insurance_cost",
            "monthly_charge",
            "risk_charge",
            "account",
            "surrender_charge",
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
    yearly_premium = policy_field(float)
    premium_load = policy_field(float, doc="Share of a premium that does not reach the account")
    equity_share = policy_field(float, doc="Of a premium; the three shares add up to 1")
    bond_share = policy_field(float)
    fixed_share = policy_field(float)
    scenario = policy_field(str, default="", doc="A scenario of the returns table")
    policy_count = policy_field(float)
    elapsed_months = policy_field(int, doc="Policy months before the valuation date")

    # Values on the valuation date.
    first_equity = policy_field(float)
    first_bond = policy_field(float)
    first_fixed = policy_field(float)
    first_loan = policy_field(float)

    # ---- Terms -----------------------------------------------------------------------------------
    @property
    def years(self) -> int:
        # From issue.
        return LAST_AGE - self.issue_age + 1

    @property
    def months(self) -> int:
        # From the valuation date.
        return 12 * self.years - self.elapsed_months

    def year(self, t: int) -> int:
        # Whole policy years before month t, counted from issue.
        return (self.elapsed_months + t) // 12

    def charged(self, t: int) -> bool:
        return self.issue_age + self.year(t) < LAST_AGE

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
    def lapse_rates(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        out = return_value()
        for year in range(self.years):
            put(out, year, monthly_rate(self.table_lookup("lapse", min(year + 1, LAST_LAPSE_YEAR), "rate")))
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

    @property
    def fund_growth(self) -> Annotated[Array[float], Shape(RETURN_MONTHS, 2)]:
        # Of each fund in a month, after the fund expenses and before the risk charge.
        out = return_value()
        for month in range(RETURN_MONTHS):
            equity = self.table_lookup("returns", self.scenario, "EQUITY", month, "rate")
            bond = self.table_lookup("returns", self.scenario, "BOND", month, "rate")
            out[month, EQUITY] = (1.0 + equity) * (1.0 - EQUITY_FUND_EXPENSE / 12.0)
            out[month, BOND] = (1.0 + bond) * (1.0 - BOND_FUND_EXPENSE / 12.0)
        return out

    @property
    def shares(self) -> Annotated[Array[float], Shape(PARTS)]:
        out = return_value()
        out[EQUITY] = self.equity_share
        out[BOND] = self.bond_share
        out[FIXED] = self.fixed_share
        return out

    # ---- Account value per policy ----------------------------------------------------------------
    def premium(self, t: int) -> float:
        return self.yearly_premium / 12.0 if self.charged(t) else 0.0

    def opening_parts(self, t: int) -> Annotated[Array[float], Shape(PARTS)]:
        # With the premium of the month.
        out = return_value()
        for i in range(PARTS):
            if t > 0:
                before = self.parts(t - 1)[i]
            elif i == EQUITY:
                before = self.first_equity
            else:
                before = self.first_bond if i == BOND else self.first_fixed
            out[i] = before + self.shares[i] * (self.premium(t) * (1.0 - self.premium_load))
        return out

    def unborrowed(self, t: int) -> float:
        return self.opening_parts(t)[EQUITY] + self.opening_parts(t)[BOND] + self.opening_parts(t)[FIXED]

    def loan_backing(self, t: int) -> float:
        # The part of the account that is set aside for the loan, at the end of the month.
        before = self.loan_backing(t - 1) if t > 0 else self.first_loan
        return before * (1.0 + monthly_interest(LOAN_CREDIT))

    def opening_account(self, t: int) -> float:
        return self.unborrowed(t) + (self.loan_backing(t - 1) if t > 0 else self.first_loan)

    def death_benefit(self, t: int) -> float:
        # Paid at the end of the month.
        return benefit_on(self.face_amount, self.benefit_form, at(self.corridor, self.year(t)), self.account(t))

    def insurance_cost(self, t: int) -> float:
        if not self.charged(t):
            return 0.0
        account = self.opening_account(t)
        benefit = benefit_on(self.face_amount, self.benefit_form, at(self.corridor, self.year(t)), account)
        at_risk = max(0.0, benefit - account)
        return INSURANCE_RATE_FACTOR * at(self.insurance_rates, self.year(t)) / 1000.0 * at_risk

    def monthly_charge(self, t: int) -> float:
        if not self.charged(t):
            return 0.0
        return POLICY_FEE + UNIT_FEE * (self.face_amount / 1000.0) + self.insurance_cost(t)

    def invested_parts(self, t: int) -> Annotated[Array[float], Shape(PARTS)]:
        # After the charges, which every part pays in proportion to its value.
        out = return_value()
        total = self.unborrowed(t)
        for i in range(PARTS):
            value = self.opening_parts(t)[i]
            out[i] = value - self.monthly_charge(t) * (value / total if total > 0.0 else self.shares[i])
        return out

    def grown_fund(self, t: int) -> Annotated[Array[float], Shape(2)]:
        # The two funds at the end of the month, before the risk charge.
        out = return_value()
        for i in range(2):
            out[i] = self.invested_parts(t)[i] * self.fund_growth[min(t, RETURN_MONTHS - 1), i]
        return out

    def risk_charge(self, t: int) -> float:
        return self.grown_fund(t)[EQUITY] * RISK_CHARGE / 12.0 + self.grown_fund(t)[BOND] * RISK_CHARGE / 12.0

    def parts(self, t: int) -> Annotated[Array[float], Shape(PARTS)]:
        out = return_value()
        out[EQUITY] = self.grown_fund(t)[EQUITY] * (1.0 - RISK_CHARGE / 12.0)
        out[BOND] = self.grown_fund(t)[BOND] * (1.0 - RISK_CHARGE / 12.0)
        out[FIXED] = self.invested_parts(t)[FIXED] * (1.0 + monthly_interest(FIXED_RATE))
        return out

    def account(self, t: int) -> float:
        # The model keeps a policy in force when its account runs out, and lets the value go below zero.
        return self.parts(t)[EQUITY] + self.parts(t)[BOND] + self.parts(t)[FIXED] + self.loan_backing(t)

    def loan(self, t: int) -> float:
        before = self.loan(t - 1) if t > 0 else self.first_loan
        return before * (1.0 + self.loan_rate_m(t))

    def loan_rate_m(self, t: int) -> float:
        return monthly_interest(LOAN_RATE if self.year(t) < LOAN_RATE_YEARS else LATER_LOAN_RATE)

    def surrender_charge(self, t: int) -> float:
        left = max(0.0, SURRENDER_CHARGE * (CHARGE_YEARS - self.year(t)) / CHARGE_YEARS)
        return left * (self.face_amount / 1000.0)

    def cash_value(self, t: int) -> float:
        return max(0.0, self.account(t) - self.surrender_charge(t))

    def surrender_value(self, t: int) -> float:
        # After the loan is paid back.
        return max(0.0, self.cash_value(t) - self.loan(t))

    # ---- Number of policies ----------------------------------------------------------------------
    def in_force(self, t: int) -> float:
        if t == 0:
            return self.policy_count
        return self.in_force(t - 1) - self.deaths(t - 1) - self.lapses(t - 1)

    def death_rate(self, t: int) -> float:
        return at(self.death_rates, self.year(t))

    def lapse_rate(self, t: int) -> float:
        return at(self.lapse_rates, self.year(t))

    def deaths(self, t: int) -> float:
        return self.in_force(t) * self.death_rate(t)

    def lapses(self, t: int) -> float:
        return self.in_force(t) * (1.0 - self.death_rate(t)) * self.lapse_rate(t)

    # ---- Cash flows with the policyholder --------------------------------------------------------
    def premiums(self, t: int) -> float:
        return self.premium(t) * self.in_force(t)

    def death_claims(self, t: int) -> float:
        return (self.death_benefit(t) - self.loan(t)) * self.deaths(t)

    def surrender_claims(self, t: int) -> float:
        return self.surrender_value(t) * self.lapses(t)

    def expenses(self, t: int) -> float:
        return MAINTENANCE_COST / 12.0 * self.in_force(t)

    def premium_taxes(self, t: int) -> float:
        return PREMIUM_TAX_RATE * self.premiums(t)

    def net_cash_flow(self, t: int) -> float:
        claims = self.death_claims(t) + self.surrender_claims(t)
        return self.premiums(t) - claims - self.expenses(t) - self.premium_taxes(t)

    # ---- The insurer's own share -----------------------------------------------------------------
    def insurer_income(self, t: int) -> float:
        # Loads, charges, the margin on loans and the surrender charges.
        income = self.premium_load * self.premium(t) * self.in_force(t) + self.monthly_charge(t) * self.in_force(t)
        income += self.risk_charge(t) * self.in_force(t)
        loan = self.loan(t - 1) if t > 0 else self.first_loan
        income += loan * (self.loan_rate_m(t) - monthly_interest(LOAN_CREDIT)) * self.in_force(t)
        return income + (self.account(t) - self.cash_value(t)) * self.lapses(t)

    def insurer_claims(self, t: int) -> float:
        # The part of the death benefit that the account does not cover.
        return max(0.0, self.death_benefit(t) - self.account(t)) * self.deaths(t)

    def insurer_cash_flow(self, t: int) -> float:
        return self.insurer_income(t) - self.insurer_claims(t) - self.expenses(t) - self.premium_taxes(t)
