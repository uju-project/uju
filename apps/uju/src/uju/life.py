"""Life contingency functions for model definitions.

The functions are compiled together with the model when a definition calls them. Outside a model they are ordinary
Python functions. `mortality_rates[k]` is the probability of dying in year `k + 1` for a person alive at its start.
"""

from __future__ import annotations

import math

import numpy as np

from .schema import Array


def probability_over(probability: float, years: float) -> float:
    """The probability that an event with yearly `probability` happens within `years` years: `1 - (1 - p) ** years`.

    `probability_over(q, 1 / 12)` turns a yearly death rate into a monthly one. Small rates keep their relative accuracy.
    """
    if probability >= 1.0:
        return 1.0
    return -math.expm1(years * math.log1p(-probability))


def combined_probability(first: float, second: float) -> float:
    """The probability that at least one of two independent events happens."""
    return first + second - first * second


def dependent_probability(probability: float, other: float) -> float:
    """The probability that an event happens before a competing one within the period.

    Both arguments are probabilities on their own, and both events are spread evenly over the period.
    """
    return probability * (1.0 - 0.5 * other)


def survival_curve(mortality_rates: Array) -> Array:
    """The probabilities of being alive after 0, 1, 2, ... years. The array has one element more than `mortality_rates`."""
    alive = np.ones(len(mortality_rates) + 1)
    for k in range(len(mortality_rates)):
        alive[k + 1] = alive[k] * (1.0 - mortality_rates[k])
    return alive


def life_expectancy(mortality_rates: Array) -> float:
    """The expected number of full years that a person lives, up to `len(mortality_rates)`."""
    alive = 1.0
    total = 0.0
    for k in range(len(mortality_rates)):
        alive *= 1.0 - mortality_rates[k]
        total += alive
    return total


def life_annuity_value(mortality_rates: Array, rate: float) -> float:
    """The value now of 1 paid at the start of each year while the person is alive, for `len(mortality_rates)` years."""
    factor = 1.0
    total = 0.0
    for k in range(len(mortality_rates)):
        total += factor
        factor *= (1.0 - mortality_rates[k]) / (1.0 + rate)
    return total


def life_insurance_value(mortality_rates: Array, rate: float) -> float:
    """The value now of 1 paid at the end of the year of death, if the person dies within `len(mortality_rates)` years."""
    factor = 1.0
    total = 0.0
    for k in range(len(mortality_rates)):
        factor /= 1.0 + rate
        total += factor * mortality_rates[k]
        factor *= 1.0 - mortality_rates[k]
    return total
