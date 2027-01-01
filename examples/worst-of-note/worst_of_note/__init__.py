"""A step-down note on the worst of three assets, valued by simulation.

Every scenario is one path of the three asset prices. The note pays early when the worst asset is above a barrier that
steps down every six months. If it never does and the worst asset has been below the knock-in level, the holder takes the
loss of that asset at maturity.

The functions above the class are the modeler's own. uju compiles them together with the model.
"""

import math
from typing import Annotated

import numpy as np

from uju import Array, Shape, Uju
from uju.finance import call_price
from uju.linalg import cholesky
from uju.stats import random_normal

__version__ = "0.1"

SEED = 2026
RATE = 0.03  # a year, continuously compounded
VOLATILITY = (0.22, 0.28, 0.25)
CORRELATION = ((1.0, 0.6, 0.5), (0.6, 1.0, 0.4), (0.5, 0.4, 1.0))
KNOCK_IN = 0.5


def barrier(month: int) -> float:
    """The barrier at an early redemption date: 95 % after six months, five points lower at each later date."""
    return 0.95 - 0.05 * (month // 6 - 1)


def redemption(face: float, coupon: float, month: int) -> float:
    """What the note pays when it ends without a loss."""
    return face * (1.0 + coupon * month / 12.0)


class Model(Uju):
    # ---- The note: one row of data/policies/*.parquet --------------------------------------------
    @property
    def face(self) -> float:
        return float(self.policy_field("face", default=0.0))

    @property
    def coupon(self) -> float:
        return float(self.policy_field("coupon", default=0.0))

    @property
    def maturity(self) -> int:
        return int(self.policy_field("maturity", default=0))

    # ---- Asset prices ----------------------------------------------------------------------------
    @property
    def monthly_volatility(self) -> Annotated[Array[np.float64], Shape(3)]:
        return np.array(VOLATILITY) / math.sqrt(12.0)

    @property
    def loading(self) -> Annotated[Array[np.float64], Shape(3, 3)]:
        # Turns independent random numbers into correlated ones.
        return cholesky(np.array(CORRELATION))

    def prices(self, t: int) -> Annotated[Array[np.float64], Shape(3)]:
        # Relative to the prices at the valuation date. A random number is fixed by its seed, scenario, month and asset,
        # so the same path comes back on every machine and in every run.
        if t == 0:
            return np.ones(3)
        numbers = np.array([random_normal(SEED, self.scenario_id, t, asset) for asset in range(3)])
        volatility = self.monthly_volatility
        drift = RATE / 12.0 - 0.5 * volatility**2
        return self.prices(t - 1) * np.exp(drift + volatility * (self.loading @ numbers))

    def worst(self, t: int) -> float:
        return np.min(self.prices(t))

    # ---- The note --------------------------------------------------------------------------------
    def knocked_in(self, t: int) -> bool:
        return self.worst(t) < KNOCK_IN or (t > 0 and self.knocked_in(t - 1))

    def redeems_early(self, t: int) -> bool:
        return 0 < t < self.maturity and t % 6 == 0 and self.worst(t) >= barrier(t)

    def outstanding(self, t: int) -> bool:
        return t == 0 or (self.outstanding(t - 1) and not self.redeems_early(t - 1))

    def payment(self, t: int) -> float:
        if not self.outstanding(t) or t > self.maturity:
            return 0.0
        if self.redeems_early(t):
            return redemption(self.face, self.coupon, t)
        if t < self.maturity:
            return 0.0
        if self.knocked_in(t) and self.worst(t) < barrier(t):
            return self.face * self.worst(t)
        return redemption(self.face, self.coupon, t)

    def note_value(self, t: int) -> float:
        # The average over the scenarios is the value of the note.
        if t >= self.projection_months - 1:
            return self.payment(t)
        return self.payment(t) + self.note_value(t + 1) * math.exp(-RATE / 12.0)

    # ---- A check: a call on the first asset, by simulation and by formula --------------------------
    def call_payment(self, t: int) -> float:
        return max(self.prices(t)[0] - 1.0, 0.0) * math.exp(-RATE * t / 12.0)

    def call_formula(self, t: int) -> float:
        return call_price(1.0, 1.0, t / 12.0, RATE, VOLATILITY[0])
