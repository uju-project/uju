"""A US fixed indexed annuity with a lifetime income rider: cash flows by month from the valuation date to age 120.

The account value earns the return of a stock index over each policy year, up to a cap and never less than zero, and a
part of it can earn a fixed rate instead. The rider keeps a second amount, the benefit base, which grows by a set rate
and by a multiple of the interest credited, and never falls behind the account value. From an age the policyholder
chose, the rider pays a share of the benefit base every year for life. When the account value has run out through these
payments alone, the insurer goes on paying them. Taking more than that cuts the base, and can end the policy.

Interest on the index, the rider charge and withdrawals all fall at the end of a policy year. A surrender before that
pays the account value less a surrender charge and the part of the premium bonus that has not vested, with a market
value adjustment, and at least a floor that the law sets.

`t` counts months from the valuation date. A policy can be in force for some years by then, and policy years are
counted from its issue. Per-policy values such as `account(t)` are those at the end of month `t`.

Ported from the uslib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value

__version__ = "0.1"

LAST_AGE = 120
MAX_YEARS = 81  # from the youngest age in the mortality table, 40, to the last

# What a policy is doing.
SAVING = 0  # no lifetime income yet
INCOME = 1  # taking the lifetime income out of the account value
INSURED = 2  # the account value has run out and the insurer pays the income
ENDED = 3

FIXED_RATE = 0.023  # on the part that is not in the index, a year
LAST_INDEX_YEAR = 20  # of the index table; the index does not move after it

RIDER_CHARGE = 0.0095  # of the benefit base, a year
GROWTH_YEARS = 20  # the benefit base grows at most this long
MIN_INCOME_AGE = 50

FREE_SHARE = 0.1  # of the account value at the start of a year, which can be withdrawn without a charge
CHARGE_YEARS = 10  # years with a surrender charge and a market value adjustment
FLOOR_RATE = 0.01  # interest on the floor of the surrender value, a year

# Yearly lapse rates: in the years with a surrender charge, in the first year without one, and later.
LAPSE_TO_3 = 0.02
LAPSE_TO_6 = 0.03
LAPSE_TO_9 = 0.04
LAPSE_TO_10 = 0.05
LATER_LAPSE = 0.06
SHOCK_LAPSE = 0.33
SHOCK_LAPSE_SAVING = 0.1  # with a rider that pays no income yet
SHOCK_LAPSE_INCOME = 0.05
MAX_LAPSE = 0.35

# Fewer policies lapse when the benefit base is above the account value.
BASE_EFFECT = 0.6
MIN_BASE_FACTOR = 0.2

ACQUISITION_RATE = 0.06  # of the premium
MAINTENANCE_COST = 80.0  # a year
INFLATION = 0.025


def monthly_rate(annual: float) -> float:
    """The monthly rate that compounds to an annual decrement in twelve months."""
    return 1.0 - (1.0 - annual) ** (1.0 / 12.0)


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=(
            "in_force",
            "premiums",
            "withdrawals",
            "insured_income",
            "death_claims",
            "surrender_claims",
            "maturity_claims",
            "expenses",
            "net_cash_flow",
            "phase",
            "account",
            "benefit_base",
            "lifetime_income",
            "floor_value",
            "surrender_benefit",
        ),
        calc_end="months",
    )

    # ---- Policy data: one row of data/policies/*.parquet -----------------------------------------
    issue_age = policy_field(int)
    sex = policy_field(str, default="", doc="M or F")
    premium = policy_field(float)
    policy_count = policy_field(float)
    elapsed_years = policy_field(int, doc="Policy years before the valuation date")
    bonus_rate = policy_field(float, doc="Premium bonus, added to the account value at issue")
    index_share = policy_field(float, doc="Share of the account value in the index at the valuation date")
    cap_rate = policy_field(float, doc="Highest index credit, a year")
    participation = policy_field(float, doc="Share of the index return that is credited, before the cap")
    credit_share = policy_field(float, doc="Share of the index credit that goes to the account value")
    scenario = policy_field(str, default="", doc="A scenario of the index table")
    yield_at_issue = policy_field(float, doc="Reference yield of the market value adjustment at issue")
    withdrawal_year = policy_field(int, doc="Policy year with an extra withdrawal at its end; 0 is none")
    withdrawal_amount = policy_field(float)

    # The lifetime income rider.
    rider = policy_field(bool)
    joint = policy_field(bool, doc="Pay the income as long as one of two people lives")
    joint_age = policy_field(int, doc="Age of the second person at issue")
    income_age = policy_field(int, doc="Age the income starts at")
    income_use = policy_field(float, doc="What is withdrawn, as a share of the lifetime income")
    growth = policy_field(str, default="", doc="A row of the growth_rates table")
    stacking = policy_field(float, doc="Multiple of the interest credited that is added to the benefit base")

    # Values on the valuation date.
    first_account = policy_field(float)
    first_base = policy_field(float)
    first_growth_base = policy_field(float)
    first_floor = policy_field(float)

    # ---- Terms -----------------------------------------------------------------------------------
    @property
    def years(self) -> int:
        # From issue.
        return LAST_AGE - self.issue_age + 1

    @property
    def months(self) -> int:
        # From the valuation date.
        return 12 * (self.years - self.elapsed_years)

    def year(self, t: int) -> int:
        # Whole policy years before month t, counted from issue.
        return self.elapsed_years + t // 12

    def year_end(self, t: int) -> bool:
        return t % 12 == 11

    # ---- Tables: one value for each policy year --------------------------------------------------
    @property
    def credit_rates(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        out = return_value()
        for year in range(min(self.years, LAST_INDEX_YEAR)):
            start = self.table_lookup("index", self.scenario, year, "level")
            growth = self.table_lookup("index", self.scenario, year + 1, "level") / start - 1.0
            put(out, year, max(0.0, min(self.cap_rate, self.participation * growth)))
        return out

    @property
    def adjustment_growth(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # The yearly rate of the market value adjustment, from the reference yields at issue and at the end of a year.
        out = return_value()
        for year in range(self.years):
            now = self.table_lookup("index", self.scenario, min(year + 1, LAST_INDEX_YEAR), "reference_yield")
            put(out, year, (1.0 + self.yield_at_issue) / (1.0 + now))
        return out

    @property
    def charge_rates(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        out = return_value()
        for year in range(min(self.years, CHARGE_YEARS)):
            put(out, year, self.table_lookup("charges", year + 1, "charge"))
        return out

    @property
    def bonus_losses(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # The part of an amount that is a bonus not yet vested.
        out = return_value()
        for year in range(min(self.years, CHARGE_YEARS)):
            vested = self.table_lookup("charges", year + 1, "vested")
            put(out, year, (1.0 - vested) * (self.bonus_rate / (1.0 + self.bonus_rate)))
        return out

    @property
    def growth_rates(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        out = return_value()
        for year in range(min(self.years, GROWTH_YEARS)):
            put(out, year, self.table_lookup("growth_rates", self.growth, year + 1, "rate"))
        return out

    @property
    def death_rates(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # Monthly.
        out = return_value()
        for year in range(self.years):
            put(out, year, monthly_rate(self.table_lookup("mortality", self.sex, self.issue_age + year, "rate")))
        return out

    # ---- What the policy is doing ----------------------------------------------------------------
    @property
    def covered_age(self) -> int:
        # At issue, of the younger person.
        return min(self.issue_age, self.joint_age) if self.joint else self.issue_age

    @property
    def income_year(self) -> int:
        # The first year with a lifetime income, which is paid at its end.
        return max(max(MIN_INCOME_AGE, self.income_age) - self.covered_age - 1, self.elapsed_years)

    @property
    def income_rate(self) -> float:
        # The lifetime income as a share of the benefit base.
        if not self.rider:
            return 0.0
        age = self.covered_age + self.income_year + 1
        return self.table_lookup("income_rates", min(age, LAST_AGE), "joint" if self.joint else "single")

    def phase_before(self, t: int) -> int:
        # At the end of the policy year before.
        return self.phase(t - t % 12 - 1) if t >= 12 else SAVING

    def opening_phase(self, t: int) -> int:
        # In the policy year of month t, before its end.
        if self.rider and self.phase_before(t) == SAVING and self.year(t) >= self.income_year:
            return INCOME
        return self.phase_before(t)

    def active(self, t: int) -> bool:
        # The account value has not run out.
        return self.opening_phase(t) == SAVING or self.opening_phase(t) == INCOME

    def phase(self, t: int) -> int:
        if not self.year_end(t) or not self.active(t):
            return self.opening_phase(t)
        if self.rider and self.benefit_base(t) <= 0.0:
            return ENDED
        if self.account(t) > 0.0:
            return self.opening_phase(t)
        # The guarantee holds only if nothing but the lifetime income emptied the account.
        misused = self.excess(t) > 0.0 or self.charged_withdrawal(t) > 0.0
        return INSURED if self.opening_phase(t) == INCOME and not misused else ENDED

    # ---- Account value per policy ----------------------------------------------------------------
    def opening_account(self, t: int) -> float:
        return self.account(t - 1) if t > 0 else self.first_account

    def year_account(self, t: int) -> float:
        # At the start of the policy year.
        return self.account(t - t % 12 - 1) if t >= 12 else self.first_account

    def opening_fixed(self, t: int) -> float:
        return self.fixed_part(t - 1) if t > 0 else (1.0 - self.index_share) * self.first_account

    def year_fixed(self, t: int) -> float:
        return self.fixed_part(t - t % 12 - 1) if t >= 12 else (1.0 - self.index_share) * self.first_account

    def index_credit(self, t: int) -> float:
        if not self.year_end(t) or not self.active(t):
            return 0.0
        return (self.year_account(t) - self.year_fixed(t)) * at(self.credit_rates, self.year(t))

    def fixed_interest(self, t: int) -> float:
        return self.opening_fixed(t) * ((1.0 + FIXED_RATE) ** (1.0 / 12.0) - 1.0) if self.active(t) else 0.0

    def rider_charge(self, t: int) -> float:
        if not self.year_end(t) or not self.active(t):
            return 0.0
        return RIDER_CHARGE * self.opening_base(t)

    def account_before_withdrawal(self, t: int) -> float:
        credited = self.credit_share * self.index_credit(t) + self.fixed_interest(t)
        return self.opening_account(t) + credited - self.rider_charge(t)

    def account(self, t: int) -> float:
        return max(0.0, self.account_before_withdrawal(t) - self.withdrawal(t))

    def fixed_part(self, t: int) -> float:
        # Pays the rider charge first, and its share of a withdrawal.
        total = self.account_before_withdrawal(t)
        if total <= 0.0:
            return 0.0
        value = max(0.0, self.opening_fixed(t) + self.fixed_interest(t) - self.rider_charge(t))
        return max(0.0, value * (1.0 - min(1.0, max(0.0, self.withdrawal(t) / total))))

    # ---- Benefit base and lifetime income --------------------------------------------------------
    def opening_base(self, t: int) -> float:
        return self.benefit_base(t - 1) if t > 0 else self.first_base

    def grows(self, t: int) -> bool:
        # Until the year of the first income.
        return self.year_end(t) and self.rider and self.phase_before(t) == SAVING and self.year(t) < GROWTH_YEARS

    def base_before_withdrawal(self, t: int) -> float:
        value = self.opening_base(t)
        if self.grows(t):
            value += at(self.growth_rates, self.year(t)) * (
                self.growth_base(t - 1) if t > 0 else self.first_growth_base
            )
            value += self.stacking * max(0.0, self.index_credit(t) + self.year_fixed(t) * FIXED_RATE)
        if self.year_end(t) and self.active(t):
            value = max(value, self.account_before_withdrawal(t))
        return value

    def benefit_base(self, t: int) -> float:
        if not self.rider or self.opening_phase(t) == ENDED:
            return 0.0
        return self.base_before_withdrawal(t) * (1.0 - self.cut(t))

    def growth_base(self, t: int) -> float:
        # What the growth rate applies to.
        before = self.growth_base(t - 1) if t > 0 else self.first_growth_base
        return before * (1.0 - self.cut(t))

    def income_due(self, t: int) -> float:
        # The lifetime income of the policy year, which never falls unless too much is withdrawn.
        if self.opening_phase(t) == ENDED or self.opening_phase(t) == SAVING:
            return 0.0
        before = self.lifetime_income(t - 1) if t > 0 else 0.0
        if not self.year_end(t) or self.opening_phase(t) == INSURED:
            return before
        return max(before, self.income_rate * self.base_before_withdrawal(t))

    def lifetime_income(self, t: int) -> float:
        return self.income_due(t) * (1.0 - self.cut(t))

    def cut(self, t: int) -> float:
        # How far a withdrawal above the lifetime income cuts the rider's amounts.
        if not self.active(t) or self.excess(t) <= 0.0:
            return 0.0
        rest = self.account_before_withdrawal(t) - self.income_due(t)
        return 1.0 if rest <= 0.0 else min(1.0, self.excess(t) / rest)

    # ---- Withdrawals per policy ------------------------------------------------------------------
    def withdrawal(self, t: int) -> float:
        if not self.year_end(t) or self.opening_phase(t) == ENDED:
            return 0.0
        if self.opening_phase(t) == INSURED:
            return self.income_due(t)
        extra = self.withdrawal_amount if self.year(t) + 1 == self.withdrawal_year else 0.0
        return self.income_use * self.income_due(t) + extra

    def excess(self, t: int) -> float:
        return max(0.0, self.withdrawal(t) - self.income_due(t))

    def unpaid(self, t: int) -> float:
        # What is asked for beyond the account value when that ends the policy.
        if self.phase(t) != ENDED:
            return 0.0
        return self.withdrawal(t) - min(self.withdrawal(t), max(0.0, self.account_before_withdrawal(t)))

    def free_left(self, t: int) -> float:
        # What can still be withdrawn without a charge. The lifetime income uses it up first.
        free = FREE_SHARE * self.year_account(t)
        if not self.year_end(t):
            return free
        used = self.income_due(t) if self.opening_phase(t) == INCOME else self.withdrawal(t)
        return free - min(free, used)

    def charged_withdrawal(self, t: int) -> float:
        if not self.active(t):
            return 0.0
        if self.opening_phase(t) == INCOME:
            return max(0.0, self.excess(t) - self.free_left(t))
        return max(0.0, self.withdrawal(t) - FREE_SHARE * self.year_account(t))

    # ---- Charges and the market value adjustment -------------------------------------------------
    def adjustment_rate(self, t: int) -> float:
        years = max(0.0, CHARGE_YEARS - (12 * self.elapsed_years + t + 1) / 12.0)
        return at(self.adjustment_growth, self.year(t)) ** years - 1.0

    def net_of_charges(self, t: int) -> Annotated[Array[float], Shape(2)]:
        # What is paid on a surrender and on the withdrawal of month t. The adjustment cannot take more than what is
        # left above the floor, nor add more than that.
        out = return_value()
        for i in range(2):
            gross = self.account(t) if i == 0 else self.withdrawal(t)
            charged = max(0.0, self.account(t) - self.free_left(t)) if i == 0 else self.charged_withdrawal(t)
            charge = at(self.charge_rates, self.year(t)) * charged
            lost_bonus = at(self.bonus_losses, self.year(t)) * charged
            limit = max(0.0, gross - charge - lost_bonus - self.floor_value(t))
            adjustment = max(-limit, min(limit, self.adjustment_rate(t) * charged))
            out[i] = gross - charge - lost_bonus + adjustment
        return out

    def floor_value(self, t: int) -> float:
        before = self.floor_value(t - 1) if t > 0 else self.first_floor
        return max(0.0, before * (1.0 + FLOOR_RATE) ** (1.0 / 12.0) - self.withdrawal(t))

    def surrender_benefit(self, t: int) -> float:
        if self.phase(t) == INSURED:
            return 0.0
        return max(self.net_of_charges(t)[0], self.floor_value(t))

    def death_benefit(self, t: int) -> float:
        return 0.0 if self.phase(t) == INSURED else max(self.account(t), self.floor_value(t))

    # ---- Number of policies ----------------------------------------------------------------------
    def base_lapse(self, t: int) -> float:
        year = self.year(t)
        if year == CHARGE_YEARS:
            if not self.rider:
                return SHOCK_LAPSE
            return SHOCK_LAPSE_SAVING if self.opening_phase(t) == SAVING else SHOCK_LAPSE_INCOME
        if year < 3:
            return LAPSE_TO_3
        if year < 6:
            return LAPSE_TO_6
        if year < 9:
            return LAPSE_TO_9
        return LAPSE_TO_10 if year < CHARGE_YEARS else LATER_LAPSE

    def lapse_rate(self, t: int) -> float:
        # Depends on what the policy is worth at the end of its year. One that ends there lapses in its last month.
        end = t - t % 12 + 11
        if not self.active(t) or self.phase(end) == INSURED:
            return 0.0
        if self.phase(end) == ENDED:
            return 1.0 if t == end else 0.0
        ratio = self.benefit_base(end) / self.account(end)
        factor = min(1.0, max(MIN_BASE_FACTOR, 1.0 - BASE_EFFECT * max(0.0, ratio - 1.0)))
        return monthly_rate(min(MAX_LAPSE, self.base_lapse(t) * factor))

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
        return self.premium * self.policy_count if t == 0 and self.elapsed_years == 0 else 0.0

    def withdrawals(self, t: int) -> float:
        # Including the income that the insurer pays once the account value has run out.
        return (self.net_of_charges(t)[1] - self.unpaid(t)) * self.in_force(t)

    def insured_income(self, t: int) -> float:
        # The part of the withdrawals that no longer comes out of the account value.
        if not self.year_end(t) or self.opening_phase(t) != INSURED:
            return 0.0
        return self.income_due(t) * self.in_force(t)

    def death_claims(self, t: int) -> float:
        return self.death_benefit(t) * self.deaths(t)

    def surrender_claims(self, t: int) -> float:
        return self.surrender_benefit(t) * self.lapses(t)

    def maturity_claims(self, t: int) -> float:
        return self.death_benefit(t) * self.stayers(t) if t == self.months - 1 else 0.0

    def expenses(self, t: int) -> float:
        month = 12 * self.elapsed_years + t
        maintenance = MAINTENANCE_COST / 12.0 * (1.0 + INFLATION) ** (month / 12.0) * self.in_force(t)
        return ACQUISITION_RATE * self.premiums(t) + maintenance

    def net_cash_flow(self, t: int) -> float:
        claims = self.death_claims(t) + self.surrender_claims(t) + self.maturity_claims(t)
        return self.premiums(t) - self.withdrawals(t) - claims - self.expenses(t)
