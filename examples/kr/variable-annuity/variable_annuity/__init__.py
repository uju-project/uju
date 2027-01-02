"""Korean variable annuity: cash flows by month from issue to the last age of the mortality table.

Premiums go into a bond fund and an equity fund, less loadings. Each month charges for insurance, administration and the
guarantees are taken from the funds. A death before the annuity starts pays the account, and at least the premiums paid.
In the last three years before the annuity starts, money moves into the bond fund. Then the account, and at least the
premiums paid on policies that have that guarantee, buys a yearly annuity for life with ten guaranteed years.

Both funds earn a constant rate, from a low, base or high path.

`t` counts policy months, and the valuation date is the issue date. Premiums, charges, withdrawals and annuity payments
fall at the start of a month, and deaths and surrenders at its end. Methods whose names end in `_end` give values at the
end of month `t`.

Ported from the krlib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value

__version__ = "0.1"

LAST_AGE = 120
MAX_YEARS = 105  # from the youngest age in the mortality table, 15, to the last

BOND = 0
EQUITY = 1
BOND_FEE = 0.004  # a year
EQUITY_FEE = 0.006

# Loadings, as shares of the premium.
ACQUISITION_CHARGE = 0.0517
ACQUISITION_CHARGE_YEARS = 10
ADMINISTRATION_CHARGE = 0.035

# Monthly charges on the funds.
PAID_UP_CHARGE = 0.0133  # of the premium, once premiums end
DEATH_GUARANTEE_CHARGE = 0.0007  # a year, of the account
FUND_GUARANTEE_CHARGE = 0.0025  # a year, of the account
FUND_GUARANTEE_PREMIUM_CHARGE = 0.003  # a year, of the premiums of the whole term
FUND_GUARANTEE_PREMIUM_YEARS = 7

MAX_EXTRA_PREMIUM = 2.0  # against the premiums of the whole term

# The surrender charge falls to zero over seven years.
SURRENDER_CHARGE = 0.2305555556  # of the annual premium
SURRENDER_CHARGE_CAP = 0.05  # of the annual premium less loadings, for each year of the premium term up to twelve
SURRENDER_CHARGE_CAP_YEARS = 12
SURRENDER_CHARGE_YEARS = 7

# Partial withdrawals, once a year.
MAX_WITHDRAWAL = 0.5  # of the surrender value
MIN_ACCOUNT_LEFT = 5000000.0
WITHDRAWAL_CAP_YEARS = 10  # years in which no more than the premiums paid can be withdrawn

BOND_MOVE_YEARS = 3  # before the annuity starts
BOND_TARGET = 0.8

GUARANTEED_YEARS = 10
ANNUITY_CHARGE = 0.005  # of each payment

LAPSE_TABLE_YEARS = 8
ACQUISITION_COST = 300000.0
MAINTENANCE_COST = 3000.0  # a month


def monthly_rate(annual: float) -> float:
    """The monthly rate that compounds to an annual decrement in twelve months."""
    return 1.0 - (1.0 - annual) ** (1.0 / 12.0)


def insurance_charge_rate(age: int) -> float:
    """The monthly charge for the death benefit, as a share of the premium."""
    if age < 30:
        return 0.00004
    if age < 40:
        return 0.000055
    if age < 50:
        return 0.00008
    return 0.000095 if age < 60 else 0.00011


def commission_rate(year: int) -> float:
    """A share of the premiums of the whole term, by policy year from 0."""
    if year == 0:
        return 0.0134
    if year == 1:
        return 0.0041
    if year == 2:
        return 0.0028
    if year == 3:
        return 0.0025
    return 0.0011 if year == 4 else 0.0


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=(
            "in_force",
            "premiums",
            "death_claims",
            "surrender_claims",
            "annuity_payments",
            "withdrawals",
            "expenses",
            "commissions",
            "net_cash_flow",
            "account_value_end",
            "surrender_value_end",
            "guaranteed_premiums_end",
            "charge",
        ),
        calc_end="months",
    )

    # ---- Policy data: one row of data/policies/*.parquet -----------------------------------------
    sex = policy_field(str, doc="M or F")
    issue_age = policy_field(int)
    premium = policy_field(float, doc="A month")
    pay_term = policy_field(int, doc="Years premiums are paid")
    start_age = policy_field(int, doc="Age the annuity starts at")
    minimum_fund = policy_field(bool, doc="Guarantee the premiums paid when the annuity starts")
    bond_share = policy_field(float, doc="Share of each premium that goes into the bond fund")
    returns = policy_field(str, doc="A row of the returns table: BASE, LOW or HIGH")
    annuity_rate = policy_field(float, doc="Interest rate that prices the annuity")
    extra_premium_ratio = policy_field(float, doc="Extra premium on top of each premium")
    withdrawal_ratio = policy_field(float, doc="Share of the surrender value withdrawn each year")
    withdrawal_start = policy_field(int, doc="Policy years before the first withdrawal")
    policy_count = policy_field(float)

    # ---- Terms -----------------------------------------------------------------------------------
    @property
    def annuity_start(self) -> int:
        return 12 * (self.start_age - self.issue_age)

    @property
    def months(self) -> int:
        return 12 * (LAST_AGE - self.issue_age)

    @property
    def pay_months(self) -> int:
        return min(12 * self.pay_term, self.annuity_start)

    @property
    def term_premiums(self) -> float:
        # Of the whole premium term.
        return 12.0 * self.premium * self.pay_term

    # ---- Number of policies ----------------------------------------------------------------------
    @property
    def mortality(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # Annual rates by policy year: the table for savings, then the one for annuities.
        out = return_value()
        for year in range(LAST_AGE - self.issue_age):
            table = "saving" if self.issue_age + year < self.start_age else "annuity"
            put(out, year, self.table_lookup("mortality", self.sex, self.issue_age + year, table))
        return out

    def death_rate(self, t: int) -> float:
        return monthly_rate(at(self.mortality, t // 12))

    def lapse_rate(self, t: int) -> float:
        if t >= self.annuity_start:
            return 0.0
        return monthly_rate(self.table_lookup("lapse", min(t // 12 + 1, LAPSE_TABLE_YEARS), "rate"))

    def in_force(self, t: int) -> float:
        if t == 0:
            return self.policy_count
        return self.in_force(t - 1) - self.deaths(t - 1) - self.surrenders(t - 1)

    def deaths(self, t: int) -> float:
        return self.in_force(t) * self.death_rate(t)

    def surrenders(self, t: int) -> float:
        return (self.in_force(t) - self.deaths(t)) * self.lapse_rate(t)

    # ---- Premiums and charges, per policy --------------------------------------------------------
    def extra_premium(self, t: int) -> float:
        if t >= self.pay_months:
            return 0.0
        amount = self.extra_premium_ratio * self.premium
        return max(0.0, min(amount, MAX_EXTRA_PREMIUM * self.term_premiums - amount * t))

    def paid_premium(self, t: int) -> float:
        return self.premium + self.extra_premium(t) if t < self.pay_months else 0.0

    def invested_premium(self, t: int) -> float:
        if t >= self.pay_months:
            return 0.0
        acquisition = ACQUISITION_CHARGE * self.premium if t < 12 * ACQUISITION_CHARGE_YEARS else 0.0
        return self.premium - (acquisition + ADMINISTRATION_CHARGE * self.premium) + self.extra_premium(t)

    def fund_guarantee_charge(self, t: int) -> float:
        if not self.minimum_fund or t >= self.annuity_start:
            return 0.0
        charge = FUND_GUARANTEE_CHARGE / 12.0 * self.account_before(t)
        if t < min(self.pay_months, 12 * FUND_GUARANTEE_PREMIUM_YEARS):
            premiums = self.term_premiums + self.extra_premium_ratio * self.premium * t
            charge += FUND_GUARANTEE_PREMIUM_CHARGE / 12.0 * premiums
        return charge

    def charge(self, t: int) -> float:
        # Taken from the funds at the start of the month.
        if t >= self.annuity_start:
            return 0.0
        charge = insurance_charge_rate(self.issue_age + t // 12) * self.premium
        if t >= self.pay_months:
            charge += PAID_UP_CHARGE * self.premium
        charge += DEATH_GUARANTEE_CHARGE / 12.0 * self.account_before(t) + self.fund_guarantee_charge(t)
        return min(charge, max(0.0, self.account_before(t)))

    # ---- Funds, per policy -----------------------------------------------------------------------
    @property
    def fund_growth(self) -> Annotated[Array[float], Shape(2)]:
        # What 1 in the fund grows to in a month, after the management fee.
        out = return_value()
        bond = (1.0 + self.table_lookup("returns", self.returns, "bond")) ** (1.0 / 12.0)
        equity = (1.0 + self.table_lookup("returns", self.returns, "equity")) ** (1.0 / 12.0)
        put(out, BOND, bond * (1.0 - BOND_FEE / 12.0))
        put(out, EQUITY, equity * (1.0 - EQUITY_FEE / 12.0))
        return out

    def funds_before(self, t: int) -> Annotated[Array[float], Shape(2)]:
        # After the premium, before charges.
        out = return_value()
        if t < self.annuity_start:
            put(out, BOND, self.invested_premium(t) * self.bond_share)
            put(out, EQUITY, self.invested_premium(t) * (1.0 - self.bond_share))
            if t > 0:
                put(out, BOND, at(self.funds_end(t - 1), BOND) + at(out, BOND))
                put(out, EQUITY, at(self.funds_end(t - 1), EQUITY) + at(out, EQUITY))
        return out

    def account_before(self, t: int) -> float:
        return at(self.funds_before(t), BOND) + at(self.funds_before(t), EQUITY)

    def funds_invested(self, t: int) -> Annotated[Array[float], Shape(2)]:
        # After charges, the withdrawal and the yearly move into bonds.
        out = return_value()
        bond = at(self.funds_before(t), BOND)
        equity = at(self.funds_before(t), EQUITY)
        total = self.account_before(t)
        if total > 0.0:
            taken = self.charge(t) + self.withdrawal(t)
            bond = bond - taken * (bond / total)
            equity = equity - taken * (equity / total)
        if t > 0 and t % 12 == 0 and 0 < self.annuity_start - t <= 12 * BOND_MOVE_YEARS and equity > 0.0:
            total = bond + equity
            moved = max(0.0, BOND_TARGET * total - bond)
            equity = equity * (1.0 - moved / (total - bond))
            bond = bond + moved
        put(out, BOND, bond)
        put(out, EQUITY, equity)
        return out

    def funds_end(self, t: int) -> Annotated[Array[float], Shape(2)]:
        out = return_value()
        put(out, BOND, at(self.funds_invested(t), BOND) * at(self.fund_growth, BOND))
        put(out, EQUITY, at(self.funds_invested(t), EQUITY) * at(self.fund_growth, EQUITY))
        return out

    def account_value_end(self, t: int) -> float:
        return at(self.funds_end(t), BOND) + at(self.funds_end(t), EQUITY)

    # ---- Withdrawals and values, per policy ------------------------------------------------------
    def total_premiums(self, t: int) -> float:
        # Paid so far, with the premium of the month.
        return (self.total_premiums(t - 1) if t > 0 else 0.0) + self.paid_premium(t)

    def withdrawal(self, t: int) -> float:
        if t == 0 or t % 12 != 0 or t < 12 * self.withdrawal_start or t >= self.annuity_start:
            return 0.0
        left = self.account_before(t) - self.charge(t)
        value = max(0.0, left - self.surrender_charge(t))
        amount = min(self.withdrawal_ratio * value, MAX_WITHDRAWAL * value, max(0.0, left - MIN_ACCOUNT_LEFT))
        if t < 12 * WITHDRAWAL_CAP_YEARS:
            amount = min(amount, max(0.0, self.total_premiums(t) - self.total_withdrawn(t - 1)))
        return amount

    def total_withdrawn(self, t: int) -> float:
        return (self.total_withdrawn(t - 1) if t > 0 else 0.0) + self.withdrawal(t)

    def surrender_charge(self, t: int) -> float:
        years = min(self.pay_term, SURRENDER_CHARGE_YEARS)
        year = (t + 1) // 12
        if year >= years or t >= self.annuity_start:
            return 0.0
        net_premium = 12.0 * self.premium * (1.0 - (ACQUISITION_CHARGE + ADMINISTRATION_CHARGE))
        cap = SURRENDER_CHARGE_CAP * net_premium * min(self.pay_term, SURRENDER_CHARGE_CAP_YEARS)
        return min(SURRENDER_CHARGE * (12.0 * self.premium), cap) * (years - year) / years

    def surrender_value_end(self, t: int) -> float:
        return max(0.0, self.account_value_end(t) - self.surrender_charge(t))

    def guaranteed_premiums_end(self, t: int) -> float:
        # The premiums paid. A withdrawal lowers them in proportion to the account.
        paid = (self.guaranteed_premiums_end(t - 1) if t > 0 else 0.0) + self.paid_premium(t)
        left = self.account_before(t) - self.charge(t)
        if self.withdrawal(t) <= 0.0 or left <= 0.0:
            return paid
        return paid * (left - self.withdrawal(t)) / left

    # ---- Annuity ---------------------------------------------------------------------------------
    @property
    def annuity_fund(self) -> float:
        account = self.account_value_end(self.annuity_start - 1)
        if not self.minimum_fund:
            return account
        return account + max(0.0, self.guaranteed_premiums_end(self.annuity_start - 1) - account)

    @property
    def annuity_factor(self) -> float:
        # The value of 1 a year, paid at the start of each year.
        discount = 1.0 / (1.0 + self.annuity_rate)
        total = 0.0
        alive = 1.0
        for year in range(LAST_AGE - self.start_age):
            total += discount**year * (1.0 if year < GUARANTEED_YEARS else alive)
            alive *= 1.0 - self.table_lookup("mortality", self.sex, self.start_age + year, "annuity")
        return total

    @property
    def annuity(self) -> float:
        # A year, less the charge.
        amount = self.annuity_fund / self.annuity_factor
        return amount - ANNUITY_CHARGE * amount

    @property
    def annuity_starters(self) -> float:
        return self.in_force(self.annuity_start)

    def annuities_paid(self, t: int) -> float:
        # Policies that get a payment this month. It does not depend on survival in the guaranteed years.
        since = t - self.annuity_start
        if since < 0 or since % 12 != 0:
            return 0.0
        return self.annuity_starters if since < 12 * GUARANTEED_YEARS else self.in_force(t)

    # ---- Cash flows ------------------------------------------------------------------------------
    def premiums(self, t: int) -> float:
        return self.paid_premium(t) * self.in_force(t)

    def death_claims(self, t: int) -> float:
        if t >= self.annuity_start:
            return 0.0
        return max(self.account_value_end(t), self.guaranteed_premiums_end(t)) * self.deaths(t)

    def surrender_claims(self, t: int) -> float:
        return self.surrender_value_end(t) * self.surrenders(t)

    def annuity_payments(self, t: int) -> float:
        return self.annuity * self.annuities_paid(t)

    def withdrawals(self, t: int) -> float:
        return self.withdrawal(t) * self.in_force(t)

    def expenses(self, t: int) -> float:
        cost = MAINTENANCE_COST + ACQUISITION_COST if t == 0 else MAINTENANCE_COST
        return cost * self.in_force(t)

    def commissions(self, t: int) -> float:
        return commission_rate(t // 12) / 12.0 * self.term_premiums * self.in_force(t)

    def net_cash_flow(self, t: int) -> float:
        claims = self.death_claims(t) + self.surrender_claims(t) + self.annuity_payments(t)
        return self.premiums(t) - claims - self.withdrawals(t) - self.expenses(t) - self.commissions(t)
