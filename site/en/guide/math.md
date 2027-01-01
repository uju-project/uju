# Math, arrays and simulation

A model written from scratch needs more than table reads: distributions, curves, matrices, random numbers. This
page shows how to write such formulas. Every function is listed in [Functions](../reference/functions.md), and
every accepted form in [Model grammar](../reference/grammar.md).

## Compute whole arrays

Operators and NumPy functions work on whole arrays, so a formula needs no loop over the elements.

```python
import numpy as np


class Model(Uju):
    def fund_values(self, t: int) -> Annotated[Array[float], Shape(3)]:
        if t == 0:
            return self.premium * np.array(WEIGHTS)
        return self.fund_values(t - 1) * np.exp(self.log_returns(t)) * (1.0 - FEE)

    def account_value(self, t: int) -> float:
        return np.sum(self.fund_values(t))

    def largest_share(self, t: int) -> float:
        return np.max(self.fund_values(t)) / self.account_value(t)
```

Shapes combine by the broadcasting rules of NumPy, `x[1:]` and `x[::-1]` select parts, and
`np.where(x > 0.0, x, 0.0)` chooses element by element. The engine computes `a * np.exp(b) + c` in one loop
over the elements, without an array for each step, and computes several scenarios at once.

The engine reserves memory before a run, so the shape of an array must be known when the model is built: a
constant, a name from `sizes.py`, or `len(x)` of another array.

## Sum over months

`sum`, `min`, `max`, `any` and `all` collect a value over a range. The index can read time methods.

```python
    @property
    def premium_total(self) -> float:
        return sum(self.premium_due(t) for t in range(self.projection_months))

    def lowest_value_so_far(self, t: int) -> float:
        return min(self.account_value(k) for k in range(t + 1))
```

The second definition computes `t + 1` values for each month. Over a long projection a recursion is faster,
because each month then uses the result of the month before:

```python
    def lowest_value_so_far(self, t: int) -> float:
        if t == 0:
            return self.account_value(0)
        return min(self.lowest_value_so_far(t - 1), self.account_value(t))
```

## Write your own functions

When several definitions share a formula, write it as a function in the model package. The engine compiles it
together with the model.

```python
def tiered_fee(amount: float, limit: float, low: float, high: float) -> float:
    """Charges `high` on the part of `amount` up to `limit` and `low` on the rest."""
    return high * min(amount, limit) + low * max(amount - limit, 0.0)
```

A function reads its arguments and module constants, and cannot read `self`. That also makes it easy to test:
it is an ordinary Python function, so you can call it in a notebook or a unit test.

## Use the library

uju has functions for the calculations that most models need.

| Module | For |
| --- | --- |
| [`uju.finance`](../reference/functions.md#uju-finance) | interest conversion, annuities, present value, duration, yield curves, option prices |
| [`uju.life`](../reference/functions.md#uju-life) | monthly rates from yearly rates, competing risks, survival, life annuities and insurances |
| [`uju.stats`](../reference/functions.md#uju-stats) | the normal distribution and random numbers |
| [`uju.dates`](../reference/functions.md#uju-dates) | months and dates as integers such as `202612` |
| [`uju.linalg`](../reference/functions.md#uju-linalg) | Cholesky decomposition, linear systems, inverse |

```python
from uju.finance import discount_factor, rate_over
from uju.life import dependent_probability, probability_over


class Model(Uju):
    @property
    def monthly_rate(self) -> float:
        return rate_over(self.yearly_rate, 1 / 12)

    def monthly_deaths(self, t: int) -> float:
        death = probability_over(self.mortality_rate(t), 1 / 12)
        surrender = probability_over(self.surrender_rate(t), 1 / 12)
        return self.policies(t) * dependent_probability(death, surrender)
```

The functions are written in Python with the same grammar as a model. Open one to see what it computes, or
copy it into your model and change it.

## Simulate

A scenario does not have to come from a table. Let the scenario number select the random numbers, and each
scenario is one simulated path:

```python
from uju.linalg import cholesky
from uju.stats import random_normal


class Model(Uju):
    @property
    def loading(self) -> Annotated[Array[float], Shape(3, 3)]:
        return cholesky(np.array(CORRELATION))

    def prices(self, t: int) -> Annotated[Array[float], Shape(3)]:
        if t == 0:
            return np.ones(3)
        numbers = np.array([random_normal(SEED, self.scenario_id, t, asset) for asset in range(3)])
        volatility = np.array(VOLATILITY) / math.sqrt(12.0)
        drift = RATE / 12.0 - 0.5 * volatility**2
        return self.prices(t - 1) * np.exp(drift + volatility * (self.loading @ numbers))
```

- `random_normal(seed, i, j, k)` is fixed by its four integers. Give each random number of the model its own
  integers, here the scenario, the month and the asset. The same path then comes back in every run, on every
  machine, and in `uju inspect` (to the last bit or so: see [`uju.stats`](../reference/functions.md#uju-stats)).
- `[run] num_scenarios` is the number of paths. The average over the scenarios, which `uju run` writes for each
  policy, is the simulated value.
- A decision at `t` can depend on the whole path before it, and on the state of the policy. Write the state as a
  time method that reads `t - 1`.

`examples/worst-of-note` in the repository is a complete model of this kind. It values a note on three assets
that can be redeemed early, and checks the simulation against an option price from `uju.finance`.
