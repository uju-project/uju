"""A small term life model: premiums in, death claims out, and the reserve that balances them.

Values that do not depend on time are properties. Values that do are methods of `t`, the number of
months since the valuation date. uju reads this source to find which definitions an output needs and
in which order to compute them, then compiles them.
"""

from uju import Uju

__version__ = "0.1"


class Model(Uju):
    # ---- Policy data: one row of data/policies/*.parquet -----------------------------------------
    @property
    def age(self) -> int:
        return int(self.policy_field("age", default=0))

    @property
    def term_months(self) -> int:
        return int(self.policy_field("term_months", default=0))

    @property
    def face_amount(self) -> float:
        return float(self.policy_field("face_amount", default=0.0))

    @property
    def premium(self) -> float:
        return float(self.policy_field("premium", default=0.0))

    # ---- Assumptions -----------------------------------------------------------------------------
    @property
    def qx_m(self) -> float:
        # Annual mortality at the entry age from data/tables/mortality.parquet, as a monthly rate.
        annual = self.table_lookup("mortality", self.age, "qx")
        return 1.0 - (1.0 - annual) ** (1.0 / 12.0)

    @property
    def discount_m(self) -> float:
        # 3% a year, as a monthly discount factor.
        return 1.03 ** (-1.0 / 12.0)

    # ---- Projection ------------------------------------------------------------------------------
    def in_force(self, t: int) -> float:
        # Reads its own past (t - 1), so uju computes it forward in time.
        if t == 0:
            return 1.0
        if t >= self.term_months:
            return 0.0
        return self.in_force(t - 1) * (1.0 - self.qx_m)

    def premiums(self, t: int) -> float:
        return self.in_force(t) * self.premium

    def claims(self, t: int) -> float:
        return self.in_force(t) * self.qx_m * self.face_amount

    def net_cash_flow(self, t: int) -> float:
        return self.claims(t) - self.premiums(t)

    def reserve(self, t: int) -> float:
        # Present value of future claims less future premiums.
        # Reads its own future (t + 1), so uju computes it backward in time.
        if t >= self.projection_months - 1:
            return self.net_cash_flow(t)
        return self.net_cash_flow(t) + self.reserve(t + 1) * self.discount_m
