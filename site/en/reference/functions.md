# Functions

Everything a definition can call. A definition is compiled to C, so it can call only the functions on
this page and the functions you write with `def` in the model package; anything else is refused by the build
with the line and the reason. The forms a definition can use (statements, operators, loops) are in
[Model grammar](grammar.md), and [Math, arrays and simulation](../guide/math.md) shows how they work together.

The functions fall into these groups:

- [Reading inputs](#reading-inputs): methods of `self` that read policies, tables and run settings.
- [Run values](#run-values): `self.scenario_id`, `self.valuation_year` and the other values of the run.
- [uju helpers](#uju-helpers): functions imported from `uju`, for arrays, rounding and text.
- [Python built-ins and modules](#python-built-ins-and-modules): `int`, `sum`, `math.exp` and others.
- [NumPy](#numpy): arithmetic on whole arrays, `np.sum`, `np.where`, `np.interp` and others.
- [The uju library](#the-uju-library): interest, life contingencies, probability, random numbers, dates and
  matrices.
- [Errors](#errors): catching a failed lookup and stopping a policy.
- [Declarations](#declarations): what a model writes at class or module level (`policy_field`,
  `lane_axis`, `run_axis`, `case`, `ModelSpec`, `Record`).

Where a function runs matters for speed. Input reads, text functions and `calendar.monthrange` run once
per policy before the engine; everything else runs inside the engine. See [Why it is fast](../performance.md).

## Reading inputs

All of these are called on `self`. A read that finds nothing stops the policy with an error that names
what was missing, unless you pass `default=`.

### Policy fields

| Method | Returns |
| --- | --- |
| `self.policy_field(name, default=...)` | one field of the current policy |

Numbers come back as floats, text in upper case. `default=float("nan")` counts as no default. Usually you
declare fields with [`policy_field`](#policy_field) at class level instead.

```python
    @property
    def rider_rate(self) -> float:
        return self.policy_field("rider_rate", default=0.0)
```

### Tables

| Method | Returns |
| --- | --- |
| `self.table_lookup(table, *keys, default=...)` | the number at those keys; one extra argument names the value column |
| `self.table_lookup_text(table, *keys, default=...)` | the same, as text |
| `self.table_cell(table, row, column, default=...)` | the number in a row, counting from 1; 0 is the last row, negative counts back from it |
| `self.table_cell_text(table, row, column, default=...)` | the same, as text |
| `self.table_row_count(table)` | the number of rows |
| `self.table_column_count(table)` | the number of value columns (keys not counted) |

```python
qx = self.table_lookup("mortality", self.issue_age, "qx")
first = self.table_lookup("rates", self.plan)                      # the first value column
label = self.table_lookup_text("plans", self.plan, "label", default="")
last = self.table_cell("curve", self.table_row_count("curve"), "rate")
```

Names, keys and columns ignore case. A blank cell reads as 0. With duplicate keys the first row wins. Text
comes back in upper case, like the text of a policy field.
Table layout: [Tables and inputs](../guide/inputs.md#tables).

### Run settings

| Method | Returns |
| --- | --- |
| `self.global_value(name, default=...)` | one setting of this run from the global table |
| `self.run_param(name, default)` | the value of `name` in `[run.params]`, or `default` |

```python
expense_rate = self.global_value("expense_rate", default=0.0)
year_end_month = self.run_param("year_end_month", 12)
```

- `global_value` reads the table `run_settings` (or `[run] global_table_name`): one row per setting, one
  column per run, `run_{id}` by default. The type of the default decides the type of the value.
- `run_param` is also the declaration of the parameter, so write the name and the default as literals.
  The default decides the type: an integer parameter refuses `6.5`.

### Scenario tables

| Method | Returns |
| --- | --- |
| `self.grid_ref(out, table, *keys)` | fills `out` (five integers) with a reference to the monthly rows of `table` at `keys`, and returns it |
| `self.grid_cell(ref, scenario, month, default=...)` | the value in the referenced rows for that scenario and month |
| `self.scenario_column(table, *keys, year, month)` | the values of all scenarios at one month, as an array over scenarios |
| `self.scenario_column_date(table, *keys, yyyymm)` | the same, with the month as one `YYYYMM` number |

`month` in `grid_cell` is `year * 12 + month`. `scenario` is a number counted from 0, as `self.scenario_id`
is, not a value of the scenario level of the table. A number outside the scenarios of the table stops the
policy (`IndexError`), whatever the default. Keep the reference in a property with the return type
`Annotated[Array[int], Shape(5)]`, so it is made once per policy. Only `grid_ref` fills a reference: its
integers are places in the tables of the run, so a reference written by hand reads other cells.

```python
    @property
    def rate_ref(self) -> Annotated[Array[int], Shape(5)]:
        out = return_value()
        self.grid_ref(out, "short_rates", "usd")
        return out

    def short_rate(self, t: int) -> float:
        month = self.valuation_year * 12 + self.valuation_month + t
        return self.grid_cell(self.rate_ref, self.scenario_id, month)
```

`grid_ref` itself never fails: a missing table or row makes a reference that fails when it is read. A
month outside the table is a missing value (`default=` applies). `scenario_column` returns NaN outside the
table. Table layout: [Scenario tables](../guide/inputs.md#scenario-tables).

## Run values

Read as attributes of `self`. They are the only `Uju` attributes a definition may read besides the
methods above.

| Attribute | Value |
| --- | --- |
| `self.projection_months` | the projection horizon from the valuation date, in months |
| `self.valuation_year` | the year of the valuation date |
| `self.valuation_month` | the month of the valuation date, 1 to 12 |
| `self.run_id` | the run id being computed |
| `self.policy_id` | the row number of the policy in its file, from 0 |
| `self.policy_file_stem` | the name of the policy file without extension, in upper case |
| `self.scenario_id` | the scenario being computed, from 0 |

Reading `self.scenario_id`, directly or through another definition, makes a definition
scenario-dependent.

## uju helpers

Imported from `uju` and called without `self`:

```python
from uju import at, put, round_half_away, text_left
```

Their result depends only on their arguments. The Python path calls the Python function; the engine
runs C code with the same meaning.

### Arrays

| Function | What it does |
| --- | --- |
| `at(array, i, ...)` | reads an element; outside the array on any axis it gives 0 (or `""` for text) |
| `put(array, i, ..., value)` | writes an element; a write outside the array is dropped |
| `text_array(*shape)` | a local text array filled with empty strings |
| `text_at(array, i, ...)` | reads a text element; outside the array it gives `""` |
| `lane_at(array, i, ...)` | `array[:, i, ...]` of an array whose first axis is the scenario axis, as a vector over scenarios; outside it gives zeros |
| `lane_put(array, i, ..., value)` | `array[:, i, ...] = value`; a write outside is dropped, a scalar goes to every scenario |
| `carry_into(record, previous)` | copies the fields of last step's Record into this step's Record |

`at` and `put` are a pair: index arithmetic past the end of an array (`at(rates, k + 1)`) needs no
guards of its own, and a write that would land outside simply does not happen.

A negative index counts from the end, as in Python. For an axis of length `n`, the indices `-1` to `-n`
are inside the array, and only `n` and above or below `-n` are outside. So `at(rates, k - 1)` reads the
last element when `k` is 0. Where the element before the first one should count as 0, write the guard:
`at(rates, k - 1) if k > 0 else 0.0`. `text_at`, `lane_at` and `lane_put` follow the same rule.

```python
    def account(self, t: int) -> records.Account:
        rec = return_value(records.Account)
        if t > 0:
            carry_into(rec, self.account(t - 1))
        rec.value = rec.value * (1.0 + self.monthly_rate(t)) + self.premium
        return rec
```

### Return storage

| Function | What it does |
| --- | --- |
| `return_value()` | the storage of an array return, filled with zeros |
| `return_value(MyRecord)` | the storage of a Record return, filled with zeros |

Call it once per definition, in the form that matches the return type. In the engine it is the output
slot itself, so nothing is copied.

### Rounding and integers

| Function | What it does | Example |
| --- | --- | --- |
| `round_half_away(x, d)` | rounds to `d` decimals, halves away from zero | `round_half_away(2.5, 0)` is `3.0` |
| `round_away(x, d)` | rounds away from zero | `round_away(31.0, -1)` is `40.0` |
| `round_toward_zero(x, d)` | rounds toward zero | `round_toward_zero(39.0, -1)` is `30.0` |
| `exact_int(x)` | converts to `int`; a fraction, NaN or infinity fails the policy | `exact_int(88.0)` is `88` |

Python's `round()` rounds halves to even and is not accepted; use `round_half_away`. A negative `d`
rounds above the decimal point. `int(88.5)` silently gives 88; `exact_int` treats a fraction in a term or
a count as the data error it usually is.

### Text

| Function | What it does |
| --- | --- |
| `text_left(s, n)` | the first `n` characters |
| `text_right(s, n)` | the last `n` characters (`""` when `n` is 0) |
| `text_mid(s, offset, length)` | `length` characters from `offset`, counting from 0 |
| `text_length(s)` | the number of characters |
| `num_to_text(x, d)` | the number as text with `d` decimals, as Python's `f"{x:.2f}"` writes it: `num_to_text(2.5, 0)` is `"2"` |
| `text_to_num(s)` | the text as a number; fails if it is not one |

```python
    @property
    def region(self) -> str:
        return text_left(self.plan, 2)

    @property
    def is_domestic(self) -> bool:
        return self.region == "KR"
```

In the engine, text is an integer code and can only be compared with `==` and `!=`. The text functions
and concatenation with `+` run once per policy before the engine, and their results are handed over as
codes. Ordering comparisons, indexing and string methods are not accepted.

## Python built-ins and modules

| Name | Notes |
| --- | --- |
| `int(x)`, `float(x)` | conversion; `int` of NaN or infinity stops the policy |
| `min(a, b, ...)`, `max(a, b, ...)` | the result has the wider type of the arguments |
| `abs(x)` | |
| `len(array)` | the length of the first axis |
| `range(...)` | one to three arguments, in a `for` loop or in one of the forms below |
| `sum(value for i in range(...))` | also `min`, `max`, `any`, `all`, and with `if condition` at the end |
| `calendar.monthrange(year, month)[0]`, `[1]` | the weekday of the first day (`[0]`) and the number of days (`[1]`) of the month. Write the constant index right after the call. It is computed before the engine, like an input read, so call it in a property or in a time method that is not recorded. [`days_in_month`](#uju-dates) gives the number of days inside the engine |

```python
    @property
    def total_premium(self) -> float:
        return sum(self.premium_due(t) for t in range(self.projection_months))

    @property
    def last_rider_month(self) -> int:
        return max(t for t in range(self.projection_months) if self.rider_payment(t) > 0.0)
```

`min` and `max` over an empty range stop the policy unless you pass `default=`:
`max((x for ...), default=0)`. `any` and `all` stop at the first element that decides the result.

### `math`

| Functions | |
| --- | --- |
| `sqrt`, `exp`, `expm1`, `log`, `log1p`, `log2`, `log10`, `pow` | roots, exponentials and logarithms |
| `sin`, `cos`, `tan`, `asin`, `acos`, `atan`, `atan2`, `sinh`, `cosh`, `tanh` | angles in radians |
| `erf`, `erfc` | error function; the normal distribution is in [`uju.stats`](#uju-stats) |
| `floor`, `ceil`, `trunc` | to `int` |
| `fabs`, `fmod`, `copysign` | |
| `isnan`, `isinf`, `isfinite` | to `bool` |
| `math.pi`, `math.e`, `math.tau`, `math.inf`, `math.nan` | constants |

The engine has its own implementation of these functions for the calculation over time. A property that reads a
table or a policy field uses the math library of the operating system, so its last bit can differ between
Windows and Linux. An
argument outside the domain, or a result that is too large, gives NaN or an infinity in the engine, while
Python's `math` raises an error, so `uju inspect` stops there. The NumPy functions below give NaN or an
infinity in both.

Modules are imported at the top of the model module (`import math`, `import calendar`,
`import numpy as np`). Powers are the operator `**`, so they need no import.

## NumPy

Arrays can be computed as in NumPy: operators and functions work on whole arrays, and shapes combine by the
same broadcasting rules.

```python
    def fund_values(self, t: int) -> Annotated[Array[float], Shape(3)]:
        if t == 0:
            return self.premium * np.array(WEIGHTS)
        return self.fund_values(t - 1) * np.exp(self.log_returns(t)) * (1.0 - FEE)

    def account_value(self, t: int) -> float:
        return np.sum(self.fund_values(t))
```

| Purpose | Functions |
| --- | --- |
| Make an array | `zeros`, `ones`, `full`, `zeros_like`, `ones_like`, `full_like`, `array`, `arange`, `linspace`, `copy` |
| Change the shape | `reshape`, `transpose`, `concatenate`, `outer` |
| Element by element | `sqrt`, `exp`, `expm1`, `log`, `log1p`, `log2`, `log10`, `power`, `square`, `sin`, `cos`, `tan`, `arcsin`, `arccos`, `arctan`, `arctan2`, `sinh`, `cosh`, `tanh`, `abs`, `sign`, `floor`, `ceil`, `trunc`, `rint`, `round`, `minimum`, `maximum`, `clip`, `where` |
| Conditions | `isnan`, `isinf`, `isfinite`, `logical_and`, `logical_or`, `logical_xor`, `logical_not` |
| Reduce | `sum`, `prod`, `mean`, `var`, `std`, `min`, `max`, `argmin`, `argmax`, `any`, `all`, `count_nonzero` |
| Along an axis | `cumsum`, `cumprod`, `diff` |
| Products and lookups | `dot`, `matmul` (or `@`), `polyval`, `interp`, `searchsorted` |

- `sum`, `prod`, `mean`, `var`, `std`, `min`, `max`, `any`, `all`, `argmin`, `argmax`, `cumsum`, `cumprod`,
  `clip`, `round`, `copy` and `dot` are also methods: `x.sum()`. Arrays have `shape`, `size`, `ndim` and `T`.
- Reductions take `axis=`, and `var` and `std` take `ddof=`. `np.zeros` and the other functions that make an
  array take `dtype=`.
- `np.array([...])` takes numbers, arrays and the form `np.array([value for i in range(3)])`.
- The shape of an array must be known when the model is built: a constant, a name from `sizes.py`, or a name
  that is assigned once with one of these. The bounds of a slice may change while the model runs, so
  `np.sum(x[: t + 1])` is accepted.
- An array is not a list of positions: select with `np.where(x > 1.0, x, 0.0)` instead of `x[x > 1.0]`.
- An array of conditions such as `x > 1.0` is combined with `&`, `|`, `^` and `~`, counted with `np.sum` or
  `np.count_nonzero`, and tested with `np.any` and `np.all`. Next to a number it counts as 0 and 1, as in
  `(x > 1.0) + 1` or `(x > 1.0) * 0.5`. Two arrays of conditions, or one and a single bool, are not added or
  subtracted, because NumPy takes `+` between them as `|` while two single bools add up to 2. `np.maximum`,
  `np.minimum`, `np.clip`, `np.outer`, `np.round`, `np.sign`, `np.diff`, `np.dot` and `@` do not take arrays
  of conditions alone either. Write `|`, `&` or `!=`, or turn one into numbers first with
  `np.where(x > 1.0, 1, 0)`.
- `np.rint` gives real numbers for integers too, as in NumPy, so write `int(np.rint(x))` for an index.
- `with np.errstate(...):` is accepted, and turns off NumPy warnings when the model runs in Python.

### Arrays over scenarios

A time method is computed for one scenario at a time, so in it a value that depends on the scenario is a
number, and an array holds the elements of one scenario. An array over all scenarios (`scenario_column`,
`lane_at`) belongs in a property that returns `Shape(sizes.SCENARIO_LANES)`, and a time method reads one
element with `at(array, self.scenario_id)`:

```python
    @property
    def floored_rates(self) -> Annotated[Array[float], Shape(sizes.SCENARIO_LANES)]:
        out = return_value()
        out[:] = np.where(self.first_rates > 0.03, self.first_rates, 0.03)
        return out

    def credited_rate(self, t: int) -> float:
        return at(self.floored_rates, self.scenario_id)
```

## The uju library

Functions for common calculations. They are written in Python inside uju, and a definition that calls them
is compiled together with them. Outside a model they are ordinary Python functions, so you can try them in a
notebook. Import a module or a function:

```python
from uju import finance
from uju.stats import random_normal
```

### `uju.finance` {#uju-finance}

A rate is an effective rate per period, and `cash_flows` is a one-dimensional array. The option functions
are the exception: their `rate` and `dividend` are continuously compounded yearly rates.

| Function | Result |
| --- | --- |
| `rate_over(rate, periods)` | the rate earned over `periods` periods; `rate_over(0.03, 1 / 12)` is the monthly rate of 3 % a year |
| `discount_factor(rate, periods)` | the value now of 1 paid after `periods` periods |
| `discount_factors(spot_rates)`, `forward_rates(spot_rates)` | discount factors and one-period forward rates of a spot curve |
| `spot_rates(par_rates)` | the spot curve of a par curve |
| `annuity_value(rate, periods, due=False)` | the value now of 1 per period |
| `level_payment(amount, rate, periods, due=False)` | the level payment that repays `amount` |
| `present_value(cash_flows, rate, first=0.0)` | the value now of cash flows; the first is paid after `first` periods |
| `duration`, `modified_duration`, `convexity` | the same arguments as `present_value` |
| `internal_rate(cash_flows, low=-0.5, high=1.0)` | the rate at which the present value is 0 |
| `call_price(spot, strike, years, rate, volatility, dividend=0.0)`, `put_price` | Black-Scholes prices |
| `call_delta`, `put_delta`, `option_gamma`, `option_vega` | sensitivities, with the same arguments |

### `uju.life` {#uju-life}

`mortality_rates[k]` is the probability of dying in year `k + 1` for a person alive at its start.

| Function | Result |
| --- | --- |
| `probability_over(probability, years)` | the probability of the event within `years`; `probability_over(q, 1 / 12)` is the monthly rate |
| `combined_probability(first, second)` | the probability of at least one of two independent events |
| `dependent_probability(probability, other)` | the probability that an event happens before a competing one |
| `survival_curve(mortality_rates)` | the probabilities of being alive after 0, 1, 2, ... years |
| `life_expectancy(mortality_rates)` | the expected number of full years |
| `life_annuity_value(mortality_rates, rate)` | the value now of 1 at the start of each year while alive |
| `life_insurance_value(mortality_rates, rate)` | the value now of 1 at the end of the year of death |

### `uju.stats` {#uju-stats}

| Function | Result |
| --- | --- |
| `normal_pdf(x)`, `normal_cdf(x)`, `normal_inverse(probability)` | the standard normal distribution |
| `random_uniform(seed, i, j=0, k=0)` | a random number between 0 and 1 |
| `random_normal(seed, i, j=0, k=0)` | a standard normal random number |

A random number is fixed by its four integers. There is no generator to carry along: the same integers give
the same number in any order. Use the integers to say what the number belongs to, such as the scenario, the
month and the asset.

`random_uniform` is the same number, bit for bit, on every machine, in the engine and in Python.
`random_normal` is that number passed through `normal_inverse`, which takes a logarithm in the tails. So
between the engine and the Python path, and where the [math functions](#python-built-ins-and-modules) differ between operating
systems, its last bit can differ like that of any other math function.

```python
    def shock(self, t: int) -> float:
        return random_normal(SEED, self.scenario_id, t)
```

### `uju.dates` {#uju-dates}

A month is the integer `YYYYMM` and a date is the integer `YYYYMMDD`.

| Function | Result |
| --- | --- |
| `add_months(month, count)`, `months_between(first, last)` | months |
| `days_in_month(month)` | the number of days in a month |
| `add_days(date, count)`, `days_between(first, last)` | days |
| `full_years_between(first, last)` | full years between two dates, such as an age at the last birthday |
| `day_number(date)`, `date_of_day(day)` | days from 1970-01-01, and back |

### `uju.linalg` {#uju-linalg}

| Function | Result |
| --- | --- |
| `cholesky(matrix)` | the lower triangular `L` with `L @ L.T` equal to `matrix`; `L @ z` correlates independent numbers `z` |
| `solve(matrix, values)` | the `x` with `matrix @ x` equal to `values` |
| `inverse(matrix)` | the inverse |

`internal_rate`, `normal_inverse`, `cholesky`, `solve` and `inverse` stop the policy with a message when there
is no answer.

## Errors

Two statements handle failures:

- `try: ... except (ValueError, KeyError, IndexError, FileNotFoundError): ...` catches a failed lookup.
- `raise RuntimeError("...")` or `raise NotImplementedError("...")` stops the policy with your message.
  The engine does not fill in the expressions of an f-string: the failure record of a run reads
  `no value for age {…}`. `uju inspect policy` computes in Python and prints the message with the values.

## Declarations

Written at class or module level, not inside a definition.

### `policy_field`

```python
issue_age = policy_field(int, default=40, doc="Age at issue")
face_amount = policy_field(float, doc="Death benefit")
plan = policy_field(str, column="plan_code", default="")
```

`policy_field(kind, *, column=None, default=..., doc="")` declares a property that reads one policy
field. The kind is `float`, `int`, `bool` or `str`. Without a default, a policy that reads a missing field
fails.

### `lane_axis` and `run_axis`

```python
# sizes.py
from uju import lane_axis, run_axis

SCENARIO_LANES = lane_axis()
NUM_FUNDS = run_axis("NUM_FUNDS", 2)
```

- `lane_axis()` is the number of scenarios of the run (`[run] num_scenarios`), for shapes over scenarios.
- `run_axis(name, default)` is an array width that `[run.axes]` can set. Each value builds once.

### `case`

`@case(Product.X)` marks a definition that applies to one product; `@case.default`, without parentheses,
the one for products without their own. See [Products](../guide/model.md#products).

### `Array`, `Shape`, `Record`

```python
from typing import Annotated
from uju import Array, Record, Shape


class Benefit(Record):
    amount: float
    months: int
    plan: str            # text fields have a fixed width of 64 characters


def cash_flows(self, t: int) -> Annotated[Array[float], Shape(12)]: ...
def benefit(self, t: int) -> Benefit: ...
```

Use `Array[float]`, `Array[int]` or `Array[bool]`. `Shape(...)` takes the integer length of each axis,
usually constants from `sizes.py`.

### `ModelSpec`

The model contract, assigned to `uju_spec` in the class. See [The model contract](modelspec.md).
