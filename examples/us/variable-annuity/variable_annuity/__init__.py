"""A US variable annuity with two riders, a lifetime income and a death benefit: cash flows by month to age 120.

The premium is invested in a stock fund and a bond fund, and the policyholder carries the investment risk. The riders
guarantee a minimum all the same, and each has a base of its own, an amount that exists only to calculate the guarantee.

- The lifetime income rider lets the policyholder withdraw a share of the income base every year for life. The base gets
  a bonus in years without a withdrawal and steps up to the account value when that is higher. When the account value
  has run out, the insurer goes on paying the income. Taking more in a year cuts the base and the income.
- The death benefit rider pays at least the death base: the premiums less withdrawals, the highest account value of a
  policy anniversary, or the premiums grown at a yearly rate.

`t` counts months from the valuation date. A policy can be in force for some months by then, and policy years are
counted from its issue. In a month, a premium comes first, then a withdrawal, the return of the funds and the fees.
Per-policy values such as `account(t)` are those at the end of month `t`.

Ported from the uslib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

import math
from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value

__version__ = "0.1"

LAST_AGE = 120
MAX_YEARS = 80  # from the youngest age in the mortality table, 40, to the last
LAST_MARKET_MONTH = 27  # of the market table; its last values hold from there on

STOCKS = 0
BONDS = 1
STOCK_SHARE = 0.6  # of every premium
STOCK_FUND_EXPENSE = 0.0095  # a year
BOND_FUND_EXPENSE = 0.0065
INSURANCE_CHARGE = 0.013  # of the funds, a year

# Fees, a year. The rider fees are taken at the end of each quarter of a policy year.
INCOME_FEE = 0.0125  # of the income base
MAX_INCOME_FEE = 0.03
FEE_STEP = 0.0025  # every five years, for the STEPPED rule
DEATH_BENEFIT_FEE = 0.009  # of the death base
POLICY_FEE = 35.0  # while the account value is below the next amount
POLICY_FEE_LIMIT = 50000.0

# The VOLATILITY rule sets the income fee every quarter from the squared volatility index.
VOLATILITY_FACTOR = 0.0005
VOLATILITY_DIVISOR = 33.0
VOLATILITY_OFFSET = 10.0
MAX_FEE_MOVE = 0.004  # from one quarter to the next
LOWEST_LINKED_FEE = 0.006
HIGHEST_LINKED_FEE = 0.025

# The income base.
BONUS_RATE = 0.06  # of the bonus base
BONUS_YEARS = 10  # after issue, and after a step-up
BONUS_RESTART_AGE = 81  # a step-up starts the bonus years again up to this age

# The death base.
GROWTH_RATE = 0.06  # a year
MAX_GROWTH_AGE = 80
YIELD_SPREAD = 0.015  # over the Treasury yield, for a growth rate linked to it
YIELD_SPREAD_WITHDRAWN = 0.01  # the same, once there has been a withdrawal
GROWTH_RATE_STEP = 0.001  # the linked rate is rounded to this
LOWEST_GROWTH_RATE = 0.04
HIGHEST_GROWTH_RATE = 0.08

FREE_SHARE = 0.1  # of the premiums still in the policy, which can be withdrawn without a charge in a year
CHARGE_YEARS = 7
EMPTY_ACCOUNT = 0.005  # an account value up to this has run out

# Yearly lapse rates: in the years with a surrender charge, in the first year without one, and later.
LAPSE_RATE = 0.04
SHOCK_LAPSE = 0.25
LATER_LAPSE = 0.15
WITHDRAWAL_YEAR_FACTOR = 0.6
# Fewer policies lapse when a base is above the account value.
GUARANTEE_EFFECT = 1.25
GUARANTEE_START = 1.1
MIN_GUARANTEE_FACTOR = 0.5

MAINTENANCE_COST = 100.0  # a year, in money of 11 years before the valuation date
COST_YEARS = 11
ACCOUNT_COST = 0.0007  # of the account value, a year
INFLATION = 0.025


def monthly_rate(annual: float) -> float:
    """The monthly rate that compounds to an annual decrement in twelve months."""
    return 1.0 - (1.0 - annual) ** (1.0 / 12.0)


def guarantee_factor(ratio: float) -> float:
    """What lapses are multiplied by when a base is `ratio` times the account value."""
    return min(1.0, max(MIN_GUARANTEE_FACTOR, 1.0 - GUARANTEE_EFFECT * (ratio - GUARANTEE_START)))


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=(
            "in_force",
            "premiums",
            "charge_income",
            "withdrawals",
            "insured_income",
            "death_claims",
            "surrender_claims",
            "maturity_claims",
            "expenses",
            "net_cash_flow",
            "account",
            "income_base",
            "lifetime_income",
            "death_base",
            "death_benefit",
        ),
        calc_end="months",
    )

    # ---- Policy data: one row of data/policies/*.parquet -----------------------------------------
    issue_age = policy_field(int, doc="60 or older; below that the income would not be for life")
    sex = policy_field(str, default="", doc="M or F")
    premium = policy_field(float, doc="Paid at the valuation date, for a new policy")
    policy_count = policy_field(float)
    elapsed_months = policy_field(int, doc="Months from issue to the valuation date")
    surrender_charge = policy_field(bool)
    scenario = policy_field(str, default="", doc="A scenario of the market table")

    # The riders.
    income_age = policy_field(int, doc="Age from which the lifetime income is withdrawn; 0 is never")
    quarterly_step_up = policy_field(bool, doc="Step up to the highest quarter-end account value of the year")
    fee_rule = policy_field(str, default="", doc="LEVEL, STEPPED or VOLATILITY")
    death_option = policy_field(str, default="", doc="PREMIUM, HIGHEST or GROWTH")
    linked_growth = policy_field(bool, doc="Link the growth of the death base to the Treasury yield")

    # One more withdrawal and premium, in months from issue; 0 is none.
    withdrawal_month = policy_field(int)
    withdrawal_amount = policy_field(float)
    premium_month = policy_field(int)
    premium_amount = policy_field(float)

    # Values on the valuation date, 0 for a new policy.
    first_account = policy_field(float)
    first_premiums = policy_field(float, doc="Premiums paid")
    first_unwithdrawn = policy_field(float, doc="Premiums not withdrawn yet")
    first_income_base = policy_field(float)
    first_bonus_base = policy_field(float)
    first_bonus_end = policy_field(int, doc="Last policy year with a bonus")
    first_death_base = policy_field(float)

    # ---- Terms -----------------------------------------------------------------------------------
    @property
    def years(self) -> int:
        # From issue.
        return LAST_AGE - self.issue_age

    @property
    def months(self) -> int:
        # From the valuation date.
        return 12 * self.years - self.elapsed_months

    def month(self, t: int) -> int:
        # Whole months from issue to the start of month t.
        return self.elapsed_months + t

    def year(self, t: int) -> int:
        return self.month(t) // 12

    def year_start(self, t: int) -> bool:
        return self.month(t) % 12 == 0

    def quarter_end(self, t: int) -> bool:
        return (self.month(t) + 1) % 3 == 0

    def year_end(self, t: int) -> bool:
        return (self.month(t) + 1) % 12 == 0

    def active(self, t: int) -> bool:
        # The account value had not run out by the start of month t.
        return t == 0 or not self.run_out(t - 1)

    def run_out(self, t: int) -> bool:
        # At the end of month t. It never comes back.
        return not self.active(t) or self.account(t) <= EMPTY_ACCOUNT

    # ---- Tables ----------------------------------------------------------------------------------
    @property
    def fund_growth(self) -> Annotated[Array[float], Shape(LAST_MARKET_MONTH + 1, 2)]:
        # What 1 in a fund becomes in a month, after the fund's own expenses.
        out = return_value()
        for month in range(LAST_MARKET_MONTH + 1):
            stocks = self.table_lookup("market", self.scenario, month, "stock_return")
            bonds = self.table_lookup("market", self.scenario, month, "bond_return")
            out[month, STOCKS] = (1.0 + stocks) * (1.0 - STOCK_FUND_EXPENSE / 12.0)
            out[month, BONDS] = (1.0 + bonds) * (1.0 - BOND_FUND_EXPENSE / 12.0)
        return out

    @property
    def treasury_yields(self) -> Annotated[Array[float], Shape(LAST_MARKET_MONTH + 1)]:
        out = return_value()
        for month in range(LAST_MARKET_MONTH + 1):
            put(out, month, self.table_lookup("market", self.scenario, month, "treasury_yield"))
        return out

    @property
    def income_fees(self) -> Annotated[Array[float], Shape(4 * MAX_YEARS)]:
        # Yearly rates, one for each quarter from issue.
        out = return_value()
        fee = INCOME_FEE
        for quarter in range(4 * self.years):
            if self.fee_rule == "STEPPED":
                fee = min(MAX_INCOME_FEE, INCOME_FEE + FEE_STEP * (quarter // 20))
            if self.fee_rule == "VOLATILITY" and quarter > 0:
                month = min(3 * quarter + 2, LAST_MARKET_MONTH)
                level = self.table_lookup("market", self.scenario, month, "squared_volatility")
                target = INCOME_FEE + VOLATILITY_FACTOR * (level / VOLATILITY_DIVISOR - VOLATILITY_OFFSET)
                lowest = max(LOWEST_LINKED_FEE, fee - MAX_FEE_MOVE)
                highest = min(HIGHEST_LINKED_FEE, fee + MAX_FEE_MOVE)
                fee = min(highest, max(lowest, target))
            put(out, quarter, fee)
        return out

    @property
    def charge_rates(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        out = return_value()
        if self.surrender_charge:
            for year in range(CHARGE_YEARS):
                put(out, year, self.table_lookup("charges", year, "rate"))
        return out

    @property
    def income_rates(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # The lifetime income as a share of the income base, by the year of the first withdrawal.
        out = return_value()
        for year in range(self.years):
            put(out, year, self.table_lookup("income_rates", self.issue_age + year, "rate"))
        return out

    @property
    def death_rates(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # Monthly.
        out = return_value()
        for year in range(self.years):
            put(out, year, monthly_rate(self.table_lookup("mortality", self.sex, self.issue_age + year, "rate")))
        return out

    # ---- Account value per policy ----------------------------------------------------------------
    def premium_paid(self, t: int) -> float:
        if not self.active(t):
            return 0.0
        first = self.premium if t == 0 else 0.0
        return first + (self.premium_amount if self.month(t) == self.premium_month else 0.0)

    def opening_account(self, t: int) -> float:
        # After the premium. What little is left of an account that has run out is dropped.
        if not self.active(t):
            return 0.0
        return (self.account(t - 1) if t > 0 else self.first_account) + self.premium_paid(t)

    def grown(self, t: int) -> Annotated[Array[float], Shape(2)]:
        # The two funds after the withdrawal and the return, before any charge.
        out = return_value()
        if not self.active(t) or self.opening_account(t) <= 0.0:
            return out
        kept = 1.0 - self.withdrawal(t) / self.opening_account(t)
        month = min(self.month(t), LAST_MARKET_MONTH)
        for i in range(2):
            share = STOCK_SHARE if i == STOCKS else 1.0 - STOCK_SHARE
            before = self.funds(t - 1)[i] if t > 0 else share * self.first_account
            out[i] = (before + share * self.premium_paid(t)) * kept * self.fund_growth[month, i]
        return out

    def insurance_charge(self, t: int) -> float:
        return (self.grown(t)[STOCKS] + self.grown(t)[BONDS]) * (INSURANCE_CHARGE / 12.0)

    def account_before_fees(self, t: int) -> float:
        return (self.grown(t)[STOCKS] + self.grown(t)[BONDS]) * (1.0 - INSURANCE_CHARGE / 12.0)

    def funds(self, t: int) -> Annotated[Array[float], Shape(2)]:
        out = return_value()
        before = self.account_before_fees(t)
        if before <= 0.0:
            return out
        for i in range(2):
            out[i] = self.grown(t)[i] * (1.0 - INSURANCE_CHARGE / 12.0) * (1.0 - self.fees(t) / before)
        return out

    def account(self, t: int) -> float:
        return self.funds(t)[STOCKS] + self.funds(t)[BONDS]

    def rider_fees(self, t: int) -> float:
        if not self.active(t) or not self.quarter_end(t):
            return 0.0
        income = at(self.income_fees, self.month(t) // 3) / 4.0 * self.income_base_after_withdrawal(t)
        death = 0.0 if self.death_option == "PREMIUM" else DEATH_BENEFIT_FEE / 4.0
        return income + death * self.death_base_after_withdrawal(t)

    def fees(self, t: int) -> float:
        due = self.rider_fees(t)
        if self.active(t) and self.year_end(t) and self.account_before_fees(t) - due < POLICY_FEE_LIMIT:
            due += POLICY_FEE
        return min(due, self.account_before_fees(t))

    # ---- Withdrawals per policy ------------------------------------------------------------------
    def income_month(self, t: int) -> bool:
        # The lifetime income is withdrawn at the start of a policy year.
        if not self.active(t) or not self.year_start(t):
            return False
        return self.income_age > 0 and self.issue_age + self.year(t) >= self.income_age

    def extra_withdrawal(self, t: int) -> float:
        return self.withdrawal_amount if self.active(t) and self.month(t) == self.withdrawal_month else 0.0

    def withdraws(self, t: int) -> bool:
        return self.income_month(t) or self.extra_withdrawal(t) > 0.0

    def withdrew_before(self, t: int) -> bool:
        return t > 0 and (self.withdrew_before(t - 1) or self.withdraws(t - 1))

    def first_withdrawal(self, t: int) -> bool:
        # Sets the lifetime income.
        return self.withdraws(t) and not self.withdrew_before(t)

    def income_limit(self, t: int) -> float:
        # What can be withdrawn in the policy year without cutting the income base.
        if self.first_withdrawal(t):
            return at(self.income_rates, self.year(t)) * self.opening_income_base(t)
        return self.opening_income(t)

    def withdrawal(self, t: int) -> float:
        income = self.income_limit(t) if self.income_month(t) else 0.0
        return min(income + self.extra_withdrawal(t), self.opening_account(t))

    def year_withdrawals(self, t: int) -> float:
        before = 0.0 if t == 0 or self.year_start(t) else self.year_withdrawals(t - 1)
        return before + self.withdrawal(t)

    def withdrawal_year(self, t: int) -> bool:
        # There has been a withdrawal in the policy year.
        return self.withdraws(t) or (t > 0 and not self.year_start(t) and self.withdrawal_year(t - 1))

    def excess(self, t: int) -> float:
        return min(self.withdrawal(t), max(0.0, self.year_withdrawals(t) - self.income_limit(t)))

    def excess_cut(self, t: int) -> float:
        # The share of the income base and the income that an excess withdrawal leaves.
        left = self.opening_account(t) - (self.withdrawal(t) - self.excess(t))
        return max(0.0, 1.0 - self.excess(t) / left) if left > 0.0 else 0.0

    # ---- Surrender charge per policy -------------------------------------------------------------
    def opening_unwithdrawn(self, t: int) -> float:
        before = self.unwithdrawn(t - 1) if t > 0 else self.first_unwithdrawn
        return before + self.premium_paid(t)

    def unwithdrawn(self, t: int) -> float:
        # Premiums still in the policy. Earnings are withdrawn first.
        before = self.opening_unwithdrawn(t)
        earnings = max(0.0, self.opening_account(t) - before)
        return max(0.0, before - max(0.0, self.withdrawal(t) - earnings))

    def free_used(self, t: int) -> float:
        # In the policy year.
        before = 0.0 if t == 0 or self.year_start(t) else self.free_used(t - 1)
        return before + min(self.free_amount(t), self.excess(t))

    def free_amount(self, t: int) -> float:
        # What can be withdrawn above the lifetime income without a charge: the earnings, or a share of the premiums.
        premiums = self.opening_unwithdrawn(t)
        used = 0.0 if t == 0 or self.year_start(t) else self.free_used(t - 1)
        return max(0.0, max(self.opening_account(t) - premiums, FREE_SHARE * premiums) - used)

    def withdrawal_charge(self, t: int) -> float:
        return at(self.charge_rates, self.year(t)) * max(0.0, self.excess(t) - self.free_amount(t))

    def surrender_value(self, t: int) -> float:
        premiums = self.unwithdrawn(t)
        free = max(0.0, max(self.account(t) - premiums, FREE_SHARE * premiums) - self.free_used(t))
        charged = min(premiums, max(0.0, self.account(t) - free))
        return self.account(t) - at(self.charge_rates, self.year(t)) * charged

    # ---- Lifetime income rider -------------------------------------------------------------------
    def opening_income_base(self, t: int) -> float:
        # After the premium.
        return (self.income_base(t - 1) if t > 0 else self.first_income_base) + self.premium_paid(t)

    def income_base_after_withdrawal(self, t: int) -> float:
        base = self.opening_income_base(t)
        if self.excess(t) > 0.0:
            return max(0.0, (base - (self.withdrawal(t) - self.excess(t))) * self.excess_cut(t))
        return max(0.0, base - self.withdrawal(t))

    def bonus_base_before_step_up(self, t: int) -> float:
        base = (self.bonus_base(t - 1) if t > 0 else self.first_bonus_base) + self.premium_paid(t)
        return min(self.income_base_after_withdrawal(t), base) if self.excess(t) > 0.0 else base

    def bonus(self, t: int) -> float:
        if not self.active(t) or not self.year_end(t) or self.withdrawal_year(t):
            return 0.0
        last = self.bonus_end(t - 1) if t > 0 else self.first_bonus_end
        return BONUS_RATE * self.bonus_base_before_step_up(t) if self.year(t) < last else 0.0

    def quarter_high(self, t: int) -> float:
        # The highest account value at a quarter end, so far in the policy year.
        before = 0.0 if t == 0 or self.year_start(t) else self.quarter_high(t - 1)
        return max(before, self.account(t)) if self.quarter_end(t) else before

    def steps_up(self, t: int) -> bool:
        if not self.active(t) or not self.year_end(t):
            return False
        target = self.quarter_high(t) if self.quarterly_step_up else self.account(t)
        return target > self.income_base_after_withdrawal(t) + self.bonus(t)

    def income_base(self, t: int) -> float:
        if self.steps_up(t):
            return self.quarter_high(t) if self.quarterly_step_up else self.account(t)
        return self.income_base_after_withdrawal(t) + self.bonus(t)

    def bonus_base(self, t: int) -> float:
        base = self.bonus_base_before_step_up(t)
        return max(self.income_base(t), base) if self.steps_up(t) else base

    def bonus_end(self, t: int) -> int:
        # The last policy year with a bonus.
        young = self.issue_age + self.year(t) + 1 <= BONUS_RESTART_AGE
        if young and self.steps_up(t) and self.income_base(t) > self.bonus_base_before_step_up(t):
            return self.year(t) + 1 + BONUS_YEARS
        return self.bonus_end(t - 1) if t > 0 else self.first_bonus_end

    def income_rate(self, t: int) -> float:
        # Set by the first withdrawal, or when the account value runs out.
        before = self.income_rate(t - 1) if t > 0 else 0.0
        if before > 0.0:
            return before
        return at(self.income_rates, self.year(t)) if self.first_withdrawal(t) or self.run_out(t) else 0.0

    def opening_income(self, t: int) -> float:
        # A premium after the first withdrawal raises the income.
        if t == 0:
            return 0.0
        raised = self.income_rate(t - 1) * self.premium_paid(t) if self.withdrew_before(t) else 0.0
        return self.lifetime_income(t - 1) + raised

    def lifetime_income(self, t: int) -> float:
        # A year.
        income = self.income_limit(t)
        if self.excess(t) > 0.0:
            income = min(income * self.excess_cut(t), self.income_base_after_withdrawal(t))
        if not self.active(t):
            return income
        if self.bonus(t) > 0.0 or self.steps_up(t):
            income = max(income, self.income_rate(t) * self.income_base(t))
        if income <= 0.0 and self.run_out(t):
            income = self.income_rate(t) * self.income_base(t)
        return income

    # ---- Death benefit rider ---------------------------------------------------------------------
    def growth_rate(self, t: int) -> float:
        if not self.linked_growth:
            return GROWTH_RATE
        withdrawn = self.withdrew_before(t) or self.withdraws(t)
        linked = at(self.treasury_yields, min(self.month(t), LAST_MARKET_MONTH))
        linked += YIELD_SPREAD_WITHDRAWN if withdrawn else YIELD_SPREAD
        rounded = math.floor(linked / GROWTH_RATE_STEP + 0.5) * GROWTH_RATE_STEP
        return max(LOWEST_GROWTH_RATE, min(HIGHEST_GROWTH_RATE, rounded))

    def opening_death_base(self, t: int) -> float:
        # After the premium.
        return (self.death_base(t - 1) if t > 0 else self.first_death_base) + self.premium_paid(t)

    def year_death_base(self, t: int) -> float:
        # At the start of the policy year.
        if t == 0:
            return self.opening_death_base(t)
        return self.death_base(t - 1) if self.year_start(t) else self.year_death_base(t - 1)

    def deducted(self, t: int) -> float:
        # For GROWTH: withdrawals up to a year's growth come off the death base one for one, at the end of the year.
        used = 0.0 if t == 0 or self.year_start(t) else self.year_deducted(t - 1)
        return min(self.withdrawal(t), max(0.0, self.growth_rate(t) * self.year_death_base(t) - used))

    def year_deducted(self, t: int) -> float:
        before = 0.0 if t == 0 or self.year_start(t) else self.year_deducted(t - 1)
        return before + self.deducted(t)

    def year_cut(self, t: int) -> float:
        # For GROWTH: the share of the death base that larger withdrawals leave, so far in the policy year.
        before = 1.0 if t == 0 or self.year_start(t) else self.year_cut(t - 1)
        more = self.withdrawal(t) - self.deducted(t)
        if more <= 0.0:
            return before
        left = self.opening_account(t) - self.deducted(t)
        return before * max(0.0, 1.0 - more / left) if left > 0.0 else 0.0

    def death_base_after_withdrawal(self, t: int) -> float:
        base = self.opening_death_base(t)
        if self.death_option == "GROWTH" or self.withdrawal(t) <= 0.0:
            return base
        return base * max(0.0, 1.0 - self.withdrawal(t) / self.opening_account(t))

    def death_base(self, t: int) -> float:
        base = self.death_base_after_withdrawal(t)
        if not self.active(t) or not self.year_end(t):
            return base
        young = self.issue_age + self.year(t) + 1 <= MAX_GROWTH_AGE
        if self.death_option == "GROWTH":
            base = max(0.0, (base - self.year_deducted(t)) * self.year_cut(t))
            return base * (1.0 + self.growth_rate(t)) if young else base
        return max(base, self.account(t)) if self.death_option == "HIGHEST" and young else base

    def premiums_paid(self, t: int) -> float:
        before = self.premiums_paid(t - 1) if t > 0 else self.first_premiums
        return before + self.premium_paid(t)

    def death_guarantee(self, t: int) -> float:
        if self.death_option == "PREMIUM":
            return self.death_base(t)
        return max(self.premiums_paid(t), self.death_base(t))

    def death_benefit(self, t: int) -> float:
        # The rider ends when the account value has run out.
        return 0.0 if self.run_out(t) else max(self.account(t), self.death_guarantee(t))

    # ---- Number of policies ----------------------------------------------------------------------
    def lapse_rate(self, t: int) -> float:
        # Monthly.
        value = self.account(t)
        if value <= 0.0:
            return 0.0
        annual = LATER_LAPSE
        if self.year(t) <= CHARGE_YEARS:
            annual = SHOCK_LAPSE if self.year(t) == CHARGE_YEARS else LAPSE_RATE
        income = guarantee_factor(self.income_base(t) / value)
        factor = min(income, guarantee_factor(self.death_guarantee(t) / value))
        return monthly_rate(annual * factor * (WITHDRAWAL_YEAR_FACTOR if self.withdrawal_year(t) else 1.0))

    def death_rate(self, t: int) -> float:
        return at(self.death_rates, self.year(t))

    def in_force(self, t: int) -> float:
        return self.policy_count if t == 0 else self.stayers(t - 1)

    def deaths(self, t: int) -> float:
        return self.in_force(t) * self.death_rate(t)

    def lapses(self, t: int) -> float:
        return self.in_force(t) * (1.0 - self.death_rate(t)) * self.lapse_rate(t)

    def stayers(self, t: int) -> float:
        return self.in_force(t) * (1.0 - self.death_rate(t)) * (1.0 - self.lapse_rate(t))

    # ---- Cash flows ------------------------------------------------------------------------------
    def premiums(self, t: int) -> float:
        return self.premium_paid(t) * self.in_force(t)

    def charge_income(self, t: int) -> float:
        return (self.insurance_charge(t) + self.fees(t)) * self.in_force(t)

    def withdrawals(self, t: int) -> float:
        return (self.withdrawal(t) - self.withdrawal_charge(t)) * self.in_force(t)

    def insured_income(self, t: int) -> float:
        # The lifetime income once the account value has run out.
        if self.active(t) or not self.year_start(t):
            return 0.0
        return self.opening_income(t) * self.in_force(t)

    def death_claims(self, t: int) -> float:
        return self.death_benefit(t) * self.deaths(t)

    def surrender_claims(self, t: int) -> float:
        return self.surrender_value(t) * self.lapses(t)

    def maturity_claims(self, t: int) -> float:
        return self.surrender_value(t) * self.stayers(t) if t == self.months - 1 else 0.0

    def expenses(self, t: int) -> float:
        maintenance = MAINTENANCE_COST / 12.0 * (1.0 + INFLATION) ** (COST_YEARS + self.year(t))
        return (maintenance + ACCOUNT_COST / 12.0 * self.account(t)) * self.in_force(t)

    def net_cash_flow(self, t: int) -> float:
        claims = self.death_claims(t) + self.surrender_claims(t) + self.maturity_claims(t)
        income = self.premiums(t) + self.charge_income(t)
        return income - self.withdrawals(t) - self.insured_income(t) - claims - self.expenses(t)
