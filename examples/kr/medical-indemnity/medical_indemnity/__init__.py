"""Korean medical indemnity insurance: cash flows by month over the ten years after issue.

The policy repays medical costs that the patient pays. The main contract repays the patient's share of care that national
health insurance covers, and a rider repays care that it does not cover. A second part of the rider repays three
services with limits of their own: physical therapy, injections and MRI scans. Every claim leaves a part to the patient.
Claims are yearly averages, found from rates of use and a few sizes of cost for each service.

The policy renews every year at a new premium, and after five years the policyholder can enrol again. The premium of the
rider depends on last year's claims on it: policies are in five bands from no claims to the largest, and a discount for
the first band is paid by the surcharges on the last three.

`t` counts policy months, and the valuation date is the issue date. Within a month come deaths, surrenders, suspensions
and, at the end of a policy year, refusals to renew. Arrays by policy year start at 0 for the first year.

Ported from the krlib library of lifelib, which is under the MIT license. See README.md and LICENSE-lifelib.txt.
"""

from typing import Annotated

from uju import Array, ModelSpec, Shape, Uju, at, policy_field, put, return_value

__version__ = "0.1"

MAX_YEARS = 10
COVER_END_AGE = 100
REFUSAL_RATE = 0.01  # at each renewal

# The services in the costs table, and the rates of use in the care table.
SERVICES = 8
COVERED_STAY = 0
COVERED_VISIT = 1
UNCOVERED_STAY = 2
ROOM = 3  # the extra cost of a better room
UNCOVERED_VISIT = 4
THERAPY = 5  # followed by injections and scans
USES = 6
ADMISSIONS = 0
COVERED_VISITS = 1
UNCOVERED_VISITS = 2
THERAPIES = 3
INJECTIONS = 4
SCANS = 5
LAST_CARE_AGE = 85

POINTS = 5  # sizes of cost for a service, at most
SIZES = 10  # claim sizes in the claim_sizes table
BANDS = 5

# The patient's part of a claim: a share of the cost, and for a visit at least a fixed amount.
COVERED_SHARE = 0.2
UNCOVERED_SHARE = 0.3
UNINSURED_SHARE = 0.6  # of both, for a patient outside national health insurance
CLINIC_DEDUCTIBLE = 10000.0
HOSPITAL_DEDUCTIBLE = 20000.0
UNCOVERED_DEDUCTIBLE = 30000.0
STAY_RETENTION_LIMIT = 2000000.0  # a year, of the patient's part for covered stays

ROOM_SHARE = 0.5  # repaid of the extra cost of a better room
ROOM_DAY_LIMIT = 100000.0
VISIT_COUNT_LIMIT = 100.0  # a year

# The three special services, by the year.
SPECIAL_COUNT_LIMIT = 50.0
THERAPY_FREE_COUNT = 10.0  # after these, the treatment goes on only if it helps
THERAPY_GOES_ON = 0.6
THERAPY_LIMIT = 3500000.0
INJECTION_LIMIT = 2500000.0
SCAN_LIMIT = 3000000.0
INJECTION_MAIN_SHARE = 0.25  # medicines that the main part of the rider repays instead

INJURY_SHARE = 0.15  # of claims; injury and illness each have the yearly limit

COVERED_TREND = 0.01
UNCOVERED_TREND = 0.081
AGE_LOADING = 0.04  # a year
MAX_PREMIUM_CHANGE = 0.25  # a year, before the loading for age

# Bands by last year's claims on the rider. The first band is no claims.
BAND_3_FROM = 1000000.0
BAND_4_FROM = 1500000.0
BAND_5_FROM = 3000000.0
MAX_BAND_DISCOUNT = 0.05
FIRST_BAND_YEAR = 3  # the fourth policy year
UNRATED_SHARE = 0.15  # claims that do not count towards the band
NO_CLAIM_DISCOUNT = 0.1  # after two years without a claim

COMMISSION_RATE = 0.06
EXPENSE_RATE = 0.07
CLAIM_EXPENSE_RATE = 0.03


def monthly_rate(annual: float) -> float:
    """The monthly rate that compounds to an annual decrement in twelve months."""
    return 1.0 - (1.0 - annual) ** (1.0 / 12.0)


def service_name(service: int) -> str:
    if service == COVERED_STAY:
        return "covered_stay"
    if service == COVERED_VISIT:
        return "covered_visit"
    if service == UNCOVERED_STAY:
        return "uncovered_stay"
    if service == ROOM:
        return "room"
    if service == UNCOVERED_VISIT:
        return "uncovered_visit"
    if service == THERAPY:
        return "therapy"
    return "injection" if service == THERAPY + 1 else "scan"


def use_name(use: int) -> str:
    if use == ADMISSIONS:
        return "admissions"
    if use == COVERED_VISITS:
        return "covered_visits"
    if use == UNCOVERED_VISITS:
        return "uncovered_visits"
    if use == THERAPIES:
        return "therapy"
    return "injections" if use == INJECTIONS else "scans"


def repaid(cost: float, deductible: float, share: float) -> float:
    """What is paid for one visit: the cost less the larger of the deductible and the patient's share."""
    return max(0.0, cost - max(deductible, share * cost))


def limit_factor(claims: float, limit: float) -> float:
    """The share of a year's claims that is left after the limits on injury and on illness."""
    if claims <= 0.0:
        return 1.0
    return (min(INJURY_SHARE * claims, limit) + min((1.0 - INJURY_SHARE) * claims, limit)) / claims


def claim_band(amount: float) -> int:
    """The band of a year's claims, from 0 for none to 4."""
    if amount <= 0.0:
        return 0
    if amount < BAND_3_FROM:
        return 1
    if amount < BAND_4_FROM:
        return 2
    return 3 if amount < BAND_5_FROM else 4


class Model(Uju):
    uju_spec = ModelSpec(
        outputs=(
            "in_force",
            "premiums",
            "covered_stay_claims",
            "covered_visit_claims",
            "uncovered_stay_claims",
            "uncovered_visit_claims",
            "special_claims",
            "expenses",
            "claim_expenses",
            "commissions",
            "net_cash_flow",
            "monthly_premium",
            "relativity",
        ),
        calc_end="months",
    )

    # ---- Policy data: one row of data/policies/*.parquet -----------------------------------------
    sex = policy_field(str, doc="M or F")
    issue_age = policy_field(int)
    premium = policy_field(float, doc="A month, in the first year")
    uncovered_share = policy_field(float, doc="Share of the premium that is for the rider")
    uncovered_rider = policy_field(bool, doc="Repays care that national health insurance does not cover")
    special_rider = policy_field(bool, doc="Repays physical therapy, injections and MRI scans too")
    yearly_limit = policy_field(float, doc="For injury and for illness, on covered and on uncovered care")
    visit_limit = policy_field(float, doc="For each visit")
    income_decile = policy_field(int, doc="1 to 10; sets the yearly ceiling on the patient's share of covered care")
    clinic_share = policy_field(float, doc="Share of covered visits that are to a clinic and not to a hospital")
    insured = policy_field(bool, doc="Has national health insurance")
    trend_factor = policy_field(float, doc="Multiplies the growth of medical costs")
    use_factor = policy_field(float, doc="Multiplies the rates of use")
    has_relativity = policy_field(bool, doc="The premium of the rider depends on last year's claims")
    has_discount = policy_field(bool, doc="There is a discount after two years without a claim")
    suspend_rate = policy_field(float, doc="A year; a policy is suspended when a group policy covers the same care")
    policy_count = policy_field(float)

    # ---- Terms -----------------------------------------------------------------------------------
    @property
    def years(self) -> int:
        return min(MAX_YEARS, COVER_END_AGE - self.issue_age)

    @property
    def months(self) -> int:
        return 12 * self.years

    # ---- Number of policies ----------------------------------------------------------------------
    def death_rate(self, t: int) -> float:
        return monthly_rate(self.table_lookup("mortality", self.sex, self.issue_age + t // 12, "rate"))

    def lapse_rate(self, t: int) -> float:
        return monthly_rate(self.table_lookup("lapse", t // 12 + 1, "rate"))

    def refusal_rate(self, t: int) -> float:
        return REFUSAL_RATE if (t + 1) % 12 == 0 else 0.0

    def in_force(self, t: int) -> float:
        if t == 0:
            return self.policy_count
        return self.renewed(t - 1)

    def after_deaths(self, t: int) -> float:
        return self.in_force(t) * (1.0 - self.death_rate(t))

    def after_surrenders(self, t: int) -> float:
        return self.after_deaths(t) * (1.0 - self.lapse_rate(t))

    def after_suspensions(self, t: int) -> float:
        return self.after_surrenders(t) * (1.0 - monthly_rate(self.suspend_rate))

    def renewed(self, t: int) -> float:
        # Policies at the end of the month. In the last month they reach the end of the ten years.
        return self.after_suspensions(t) * (1.0 - self.refusal_rate(t))

    def deaths(self, t: int) -> float:
        return self.in_force(t) * self.death_rate(t)

    def surrenders(self, t: int) -> float:
        return self.after_deaths(t) * self.lapse_rate(t)

    def suspensions(self, t: int) -> float:
        return self.after_surrenders(t) * monthly_rate(self.suspend_rate)

    def refusals(self, t: int) -> float:
        return self.after_suspensions(t) * self.refusal_rate(t)

    # ---- Use and cost of care, by policy year ----------------------------------------------------
    @property
    def use(self) -> Annotated[Array[float], Shape(MAX_YEARS, USES)]:
        # How often a policy uses each service in a year. The care table has every fifth age up to 85.
        out = return_value()
        for year in range(self.years):
            age = min((self.issue_age + year) // 5 * 5, LAST_CARE_AGE)
            for use in range(USES):
                put(out, year, use, self.table_lookup("care", self.sex, age, use_name(use)) * self.use_factor)
        return out

    @property
    def stay_days(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # The length of a hospital stay.
        out = return_value()
        for year in range(self.years):
            age = min((self.issue_age + year) // 5 * 5, LAST_CARE_AGE)
            put(out, year, self.table_lookup("care", self.sex, age, "days"))
        return out

    @property
    def costs(self) -> Annotated[Array[float], Shape(SERVICES, POINTS)]:
        # The costs a use of the service can have, today. Services with fewer sizes have zeros at the end.
        out = return_value()
        for service in range(SERVICES):
            for point in range(POINTS):
                put(
                    out,
                    service,
                    point,
                    self.table_lookup("costs", service_name(service), point + 1, "cost", default=0.0),
                )
        return out

    @property
    def cost_shares(self) -> Annotated[Array[float], Shape(SERVICES, POINTS)]:
        # How likely each of `costs` is.
        out = return_value()
        for service in range(SERVICES):
            for point in range(POINTS):
                put(
                    out,
                    service,
                    point,
                    self.table_lookup("costs", service_name(service), point + 1, "share", default=0.0),
                )
        return out

    @property
    def mean_costs(self) -> Annotated[Array[float], Shape(SERVICES)]:
        out = return_value()
        for service in range(SERVICES):
            put(out, service, sum(at(self.costs, service, i) * at(self.cost_shares, service, i) for i in range(POINTS)))
        return out

    @property
    def covered_growth(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # Costs of covered care against today's. A patient pays no more in a year than the ceiling for the income decile,
        # so the growth is cut back when the average patient is over it.
        out = return_value()
        for year in range(self.years):
            growth = (1.0 + COVERED_TREND * self.trend_factor) ** year
            stays = at(self.use, year, ADMISSIONS) * at(self.mean_costs, COVERED_STAY)
            paid = (stays + at(self.use, year, COVERED_VISITS) * at(self.mean_costs, COVERED_VISIT)) * growth
            ceiling = self.table_lookup("copay_ceiling", self.income_decile, "ceiling")
            put(out, year, growth * (ceiling / paid) if self.insured and paid > ceiling else growth)
        return out

    @property
    def uncovered_growth(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        out = return_value()
        for year in range(self.years):
            put(out, year, (1.0 + UNCOVERED_TREND * self.trend_factor) ** year)
        return out

    # ---- Claims of a policy in a year ------------------------------------------------------------
    @property
    def covered_share(self) -> float:
        return COVERED_SHARE if self.insured else UNINSURED_SHARE

    @property
    def uncovered_patient_share(self) -> float:
        return UNCOVERED_SHARE if self.insured else UNINSURED_SHARE

    @property
    def covered_claims(self) -> Annotated[Array[float], Shape(MAX_YEARS, 2)]:
        # Stays (0) and visits (1).
        out = return_value()
        share = self.covered_share
        for year in range(self.years):
            growth = at(self.covered_growth, year)
            cost = at(self.use, year, ADMISSIONS) * at(self.mean_costs, COVERED_STAY) * growth
            stays = cost * (1.0 - share) + max(0.0, cost * share - STAY_RETENTION_LIMIT)
            clinic = 0.0
            hospital = 0.0
            for i in range(POINTS):
                cost = at(self.costs, COVERED_VISIT, i) * growth
                weight = at(self.cost_shares, COVERED_VISIT, i)
                clinic += weight * min(repaid(cost, CLINIC_DEDUCTIBLE, share), self.visit_limit)
                hospital += weight * min(repaid(cost, HOSPITAL_DEDUCTIBLE, share), self.visit_limit)
            visit = self.clinic_share * clinic + (1.0 - self.clinic_share) * hospital
            visits = at(self.use, year, COVERED_VISITS) * visit
            factor = limit_factor(stays + visits, self.yearly_limit)
            put(out, year, 0, stays * factor)
            put(out, year, 1, visits * factor)
        return out

    @property
    def special_repaid(self) -> Annotated[Array[float], Shape(MAX_YEARS, 3)]:
        # Paid on average for one therapy (0), injection (1) and scan (2).
        out = return_value()
        for year in range(self.years):
            for kind in range(3):
                total = 0.0
                for i in range(POINTS):
                    cost = at(self.costs, THERAPY + kind, i) * at(self.uncovered_growth, year)
                    paid = repaid(cost, UNCOVERED_DEDUCTIBLE, self.uncovered_patient_share)
                    total += at(self.cost_shares, THERAPY + kind, i) * paid
                put(out, year, kind, total)
        return out

    @property
    def uncovered_claims(self) -> Annotated[Array[float], Shape(MAX_YEARS, 2)]:
        # The main part of the rider: stays (0) and visits (1).
        out = return_value()
        if self.uncovered_rider:
            share = self.uncovered_patient_share
            for year in range(self.years):
                growth = at(self.uncovered_growth, year)
                stay = at(self.mean_costs, UNCOVERED_STAY) * growth * (1.0 - share)
                room = 0.0
                visit = 0.0
                for i in range(POINTS):
                    room_cost = ROOM_SHARE * at(self.costs, ROOM, i) * growth
                    room += at(self.cost_shares, ROOM, i) * min(room_cost, ROOM_DAY_LIMIT * at(self.stay_days, year))
                    cost = at(self.costs, UNCOVERED_VISIT, i) * growth
                    paid = min(repaid(cost, UNCOVERED_DEDUCTIBLE, share), self.visit_limit)
                    visit += at(self.cost_shares, UNCOVERED_VISIT, i) * paid
                stays = at(self.use, year, ADMISSIONS) * (stay + room)
                visits = min(at(self.use, year, UNCOVERED_VISITS), VISIT_COUNT_LIMIT) * visit
                if self.special_rider:
                    count = min(at(self.use, year, INJECTIONS), SPECIAL_COUNT_LIMIT)
                    visits += count * INJECTION_MAIN_SHARE * at(self.special_repaid, year, 1)
                factor = limit_factor(stays + visits, self.yearly_limit)
                put(out, year, 0, stays * factor)
                put(out, year, 1, visits * factor)
        return out

    @property
    def special_yearly_claims(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        out = return_value()
        if self.uncovered_rider and self.special_rider:
            for year in range(self.years):
                count = min(at(self.use, year, THERAPIES), SPECIAL_COUNT_LIMIT)
                count = min(count, THERAPY_FREE_COUNT) + max(0.0, count - THERAPY_FREE_COUNT) * THERAPY_GOES_ON
                therapy = min(count * at(self.special_repaid, year, 0), THERAPY_LIMIT)
                count = min(at(self.use, year, INJECTIONS), SPECIAL_COUNT_LIMIT) * (1.0 - INJECTION_MAIN_SHARE)
                injection = min(count * at(self.special_repaid, year, 1), INJECTION_LIMIT)
                scan = min(at(self.use, year, SCANS) * at(self.special_repaid, year, 2), SCAN_LIMIT)
                put(out, year, therapy + injection + scan)
        return out

    @property
    def rated_claims(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # The rider's claims that count towards the band of the next year.
        out = return_value()
        for year in range(self.years):
            claims = at(self.uncovered_claims, year, 0) + at(self.uncovered_claims, year, 1)
            put(out, year, (1.0 - UNRATED_SHARE) * (claims + at(self.special_yearly_claims, year)))
        return out

    # ---- Premium, by policy year -----------------------------------------------------------------
    @property
    def band_shares(self) -> Annotated[Array[float], Shape(MAX_YEARS, BANDS)]:
        # Policies in each band. The claim_sizes table says how a year's claims are spread, and its amounts are scaled to
        # the mean of `rated_claims`.
        out = return_value()
        put(out, 0, 1, 1.0)
        mean = 0.0
        for size in range(SIZES):
            mean += self.table_lookup("claim_sizes", size, "share") * self.table_lookup("claim_sizes", size, "amount")
        for year in range(1, self.years):
            for size in range(SIZES):
                amount = self.table_lookup("claim_sizes", size, "amount") / mean * at(self.rated_claims, year - 1)
                band = claim_band(amount)
                put(out, year, band, at(out, year, band) + self.table_lookup("claim_sizes", size, "share"))
        return out

    @property
    def relativities(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # The average factor on the rider's premium. Bands 2 to 5 pay 1, 2, 3 and 4 times the base premium, and the first
        # pays what keeps the average at 1, if the discount that takes is within its limit.
        out = return_value()
        for year in range(self.years):
            factor = 1.0
            if self.has_relativity and self.uncovered_rider and year >= FIRST_BAND_YEAR:
                first = at(self.band_shares, year, 0)
                others = sum(at(self.band_shares, year, band) * band for band in range(1, BANDS))
                solved = (1.0 - others) / first if first > 0.0 else 1.0
                factor = first * max(solved, 1.0 - MAX_BAND_DISCOUNT) + others
            put(out, year, factor)
        return out

    @property
    def no_claim_shares(self) -> Annotated[Array[float], Shape(MAX_YEARS)]:
        # Policies with no claim on the rider in the last two years.
        out = return_value()
        if self.has_discount:
            for year in range(2, self.years):
                put(out, year, at(self.band_shares, year - 1, 0) * at(self.band_shares, year, 0))
        return out

    @property
    def base_premiums(self) -> Annotated[Array[float], Shape(MAX_YEARS, 2)]:
        # The main contract (0) and the rider (1). Both grow with the policyholder's age and with medical costs.
        out = return_value()
        main = self.premium * (1.0 - self.uncovered_share)
        rider = self.premium * self.uncovered_share if self.uncovered_rider else 0.0
        main_change = max(-MAX_PREMIUM_CHANGE, min(MAX_PREMIUM_CHANGE, COVERED_TREND * self.trend_factor))
        rider_change = max(-MAX_PREMIUM_CHANGE, min(MAX_PREMIUM_CHANGE, UNCOVERED_TREND * self.trend_factor))
        for year in range(self.years):
            if year > 0:
                main = main * (1.0 + AGE_LOADING) * (1.0 + main_change)
                rider = rider * (1.0 + AGE_LOADING) * (1.0 + rider_change)
            put(out, year, 0, main)
            put(out, year, 1, rider)
        return out

    def relativity(self, t: int) -> float:
        return at(self.relativities, t // 12)

    def monthly_premium(self, t: int) -> float:
        year = t // 12
        premium = at(self.base_premiums, year, 0) + at(self.base_premiums, year, 1) * self.relativity(t)
        return premium * (1.0 - NO_CLAIM_DISCOUNT * at(self.no_claim_shares, year))

    # ---- Cash flows ------------------------------------------------------------------------------
    def premiums(self, t: int) -> float:
        return self.monthly_premium(t) * self.in_force(t)

    def covered_stay_claims(self, t: int) -> float:
        return self.in_force(t) * at(self.covered_claims, t // 12, 0) / 12.0

    def covered_visit_claims(self, t: int) -> float:
        return self.in_force(t) * at(self.covered_claims, t // 12, 1) / 12.0

    def uncovered_stay_claims(self, t: int) -> float:
        return self.in_force(t) * at(self.uncovered_claims, t // 12, 0) / 12.0

    def uncovered_visit_claims(self, t: int) -> float:
        return self.in_force(t) * at(self.uncovered_claims, t // 12, 1) / 12.0

    def special_claims(self, t: int) -> float:
        return self.in_force(t) * at(self.special_yearly_claims, t // 12) / 12.0

    def claims(self, t: int) -> float:
        covered = self.covered_stay_claims(t) + self.covered_visit_claims(t)
        return covered + self.uncovered_stay_claims(t) + self.uncovered_visit_claims(t) + self.special_claims(t)

    def expenses(self, t: int) -> float:
        return EXPENSE_RATE * self.premiums(t)

    def claim_expenses(self, t: int) -> float:
        return CLAIM_EXPENSE_RATE * self.claims(t)

    def commissions(self, t: int) -> float:
        return COMMISSION_RATE * self.premiums(t)

    def net_cash_flow(self, t: int) -> float:
        return self.premiums(t) - self.claims(t) - self.expenses(t) - self.claim_expenses(t) - self.commissions(t)
