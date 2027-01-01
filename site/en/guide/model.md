# Writing a model

A model is a Python package with one class, `Model`, derived from `Uju`. This page covers what you can
write in that class. The full list of functions is in [Functions](../reference/functions.md), and the
exact forms a definition may use are in [Model grammar](../reference/grammar.md).

## The package

```text
my-model/                  the work folder (uju init makes it)
  pyproject.toml
  uju.toml                 settings: valuation date, folders, what to save
  CHANGELOG.md             release notes, read by uju publish
  data/
    tables/  scenarios/  policies/
  my_model/                the model package
    __init__.py            exposes Model and __version__
    records.py             Record classes (optional)
    enums.py               IntEnum classes (optional)
    sizes.py               array lengths and axes (optional)
```

uju finds the model by looking directly under the model folder for the one package that exposes `Model`.
There is no setting for the package name. `records.py`, `enums.py` and `sizes.py` are conventions: `uju
check` and `uju format` look at them when they exist, and the build follows whatever objects the
definitions actually use.

## Definitions

Every public `@property` and every public method with the signature `(self, t)` is a definition. Each one
needs a return type.

```python
from uju import Uju


class Model(Uju):
    @property
    def qx_m(self) -> float:
        annual = self.table_lookup("mortality", self.issue_age, "qx")
        return 1.0 - (1.0 - annual) ** (1.0 / 12.0)

    def in_force(self, t: int) -> float:
        if t == 0:
            return 1.0
        return self.in_force(t - 1) * (1.0 - self.qx_m)
```

| Return type | What it is |
| --- | --- |
| `float`, `int`, `bool` | one number |
| `str` | one text value |
| `Annotated[Array[float], Shape(n, ...)]` | a fixed-size array (`Array[int]` and `Array[bool]` too) |
| a `Record` subclass | several named fields |

A property is computed once per policy. A time method has one value per month. Calling a definition
in the model (`self.in_force(t - 1)`) reads that value; uju computes it first, in the right order.

Rules that `uju check` and the build enforce:

- A public name is defined once. If two mixins of `Model` define the same name, it is an error rather
  than a silent override. Use `@case` to split a definition by product on purpose.
- A mixin inherits `Uju`, as in `class ProductLogic(Uju):` and `class Model(ProductLogic, Uju):`. `@case`
  definitions only work in the body of a `Uju` subclass.
- A public class attribute must be a definition. Constants go into a module, such as `sizes.py`.
- Names that the framework uses (`policy_field`, `table_lookup`, `scenario_id`, ...) cannot be defined
  again in the model.

## Time

`t` counts months from the valuation date, so `t = 0` is the valuation date and `t = 11` is eleven months
later. (A model whose time axis starts at policy issue moves the valuation date with `calc_origin`; see
[The model contract](../reference/modelspec.md).)

The direction of each loop follows from what a method reads.

```python
    def in_force(self, t: int) -> float:
        # Reads its own past (t - 1): computed forward.
        if t == 0:
            return 1.0
        return self.in_force(t - 1) * (1.0 - self.qx_m)

    def reserve(self, t: int) -> float:
        # Reads its own future (t + 1): computed backward.
        if t >= self.projection_months - 1:
            return self.net_cash_flow(t)
        return self.net_cash_flow(t) + self.reserve(t + 1) * self.discount_m
```

- **Guard the edges.** `t - 1` at `t = 0` and `t + 1` in the last month are outside the time axis. A
  policy that reads outside it is recorded as failed with an `IndexError`, so start a forward recursion
  with `if t == 0:` and a backward one with `if t >= self.projection_months - 1:`.
- **One direction per method.** A method that reads both its own past and its own future is an error.
  Reading the other direction of another method is fine; uju computes that method's whole loop first.
- **Fixed times are fine.** `self.in_force(0)` or `self.discount(12)` reads one time. A property that
  reads a time method like this is computed after that method's loop.
- **The horizon.** The time axis has `[run] projection_months` months, or `calc_end_max` if the model
  sets one. Past the horizon nothing is computed, so a fixed time such as `self.discount(12)` needs a
  horizon that reaches it.

## Values every model can read

| Name | Value |
| --- | --- |
| `self.projection_months` | the horizon from the valuation date, in months |
| `self.valuation_year`, `self.valuation_month` | the valuation date |
| `self.run_id` | the run id being computed (from `[run] run_ids`) |
| `self.policy_id` | the row number of the policy in its file, from 0 |
| `self.policy_file_stem` | the policy file name without extension, in upper case |
| `self.scenario_id` | the scenario being computed, from 0 |

## Policy fields

A policy is one row of a parquet file in `[run] policy_dir`. Declare the fields the model reads at the top
of the class:

```python
from uju import Uju, policy_field


class Model(Uju):
    issue_age = policy_field(int, default=40, doc="Age at issue")
    face_amount = policy_field(float, doc="Death benefit")
    premium = policy_field(float, default=0.0)
    plan = policy_field(str, default="")
```

Each line becomes a property that reads the column of the same name (`column="..."` reads another).

| Kind | Value | If the column is missing and there is no default |
| --- | --- | --- |
| `float` | a number | the policies that read it fail, naming the field |
| `int` | an integer; a value that is not a whole number fails the policy | the same |
| `bool` | true when not zero | the same |
| `str` | text, folded to upper case | the same |

An empty value in the file (null or NaN) reads as 0, or as empty text in a text column, for every kind.
It does not fail the policy, and `default=` is not used for it: the default applies only when the file
has no such column.

When the name of the field is only known at run time, read it in a property body with
`self.policy_field(name, default=...)`. A field that the data may not have by design goes into
`ModelSpec(optional_policy_fields=(...))`, which lowers the warning to information.

## Tables

```python
    @property
    def qx(self) -> float:
        return self.table_lookup("mortality", self.issue_age, "qx")
```

A table is a parquet file whose index holds the key columns. Give the keys in the order of the key
levels and the value column last. Names, keys and columns ignore case. A lookup that finds nothing stops
the policy unless you pass `default=`. [Tables and inputs](inputs.md) covers tables, the global table,
run parameters and scenario tables.

**Read inputs in properties.** A table read or a policy field inside a time method makes that method a
host definition: it is computed before the engine, month by month, and a recorded variable cannot be one
(the build stops and says so). Read the input in a property and let the time method read the property.

## Arrays and Records

Return several values from one definition with an array or a `Record`.

```python
# records.py
from uju import Record


class Account(Record):
    value: float
    charges: float
```

```python
from typing import Annotated

from uju import Array, Shape, carry_into, put, return_value

from . import records, sizes


class Model(Uju):
    def account(self, t: int) -> records.Account:
        rec = return_value(records.Account)
        if t == 0:
            rec.value = self.premium
            return rec
        carry_into(rec, self.account(t - 1))
        rec.charges = rec.value * self.expense_rate / 12
        rec.value = (rec.value - rec.charges) * (1.0 + self.short_rate(t) / 12)
        return rec

    def fund_values(self, t: int) -> Annotated[Array[float], Shape(sizes.NUM_FUNDS)]:
        out = return_value()
        for i in range(sizes.NUM_FUNDS):
            put(out, i, self.account(t).value / sizes.NUM_FUNDS)
        return out
```

- `return_value()` gives the storage of an array return, filled with zeros; `return_value(MyRecord)`
  gives the storage of a Record return. Call it once per definition and return the value on every path.
  In the engine it is the output slot itself, so nothing is copied. A Record cannot be created with its
  constructor inside a definition.
- `carry_into(rec, self.account(t - 1))` copies last month's Record into this month's before you change
  it. This is how a Record keeps values over time.
- `put(array, i, value)` drops a write outside the array and `at(array, i)` reads 0 outside it, so
  index arithmetic past the end does not need its own guards. A negative index counts from the end, as
  in Python (`-1` is the last element), so an index that can go below 0 still needs `if i >= 0`.
- A local working array is `np.zeros(n)` or `np.zeros((n, m))`.

Arrays can also be computed whole, as in NumPy. The body of `fund_values` can be the one line
`return np.full(sizes.NUM_FUNDS, self.account(t).value / sizes.NUM_FUNDS)`.
[Math, arrays and simulation](math.md) shows more.

## Scenarios

A stochastic model reads scenario tables. A definition that reads the scenario, directly or through
another definition, is computed once per scenario; everything else once per policy.

```python
    @property
    def rate_ref(self) -> Annotated[Array[int], Shape(5)]:
        # A reference to the rows of the table short_rates for currency usd.
        out = return_value()
        self.grid_ref(out, "short_rates", "usd")
        return out

    def short_rate(self, t: int) -> float:
        month = self.valuation_year * 12 + self.valuation_month + t
        return self.grid_cell(self.rate_ref, self.scenario_id, month)
```

The number of scenarios is `[run] num_scenarios`. A model that needs arrays over all scenarios declares
the scenario axis in `sizes.py` and uses it as a shape:

```python
# sizes.py
from uju import lane_axis, run_axis

SCENARIO_LANES = lane_axis()           # the number of scenarios of this run
NUM_FUNDS = run_axis("NUM_FUNDS", 2)  # an axis width set by [run.axes], 2 by default
```

```python
    @property
    def first_rates(self) -> Annotated[Array[float], Shape(sizes.SCENARIO_LANES)]:
        out = return_value()
        out[:] = self.scenario_column("short_rates", "usd", self.valuation_year, self.valuation_month)
        return out
```

The layout of scenario tables is in [Tables and inputs](inputs.md#scenario-tables).

## Run parameters and axes

- `self.run_param("year_end_month", 12)` reads a scalar from `[run.params]`, or the default. The call is
  also the declaration, so write the name and the default as literals. Changing the value does not build
  again.
- `run_axis("NUM_FUNDS", 2)` in `sizes.py` declares an array width that a run can change with
  `[run.axes]`. The width is part of the build, so each value compiles once.

## Products

When definitions differ by product, split them with `@case` and declare the products in the model
contract.

```python
import enum

from uju import ModelSpec, Uju, case


class Product(enum.IntEnum):
    TERM = 1
    SAVINGS = 2


class Model(Uju):
    uju_spec = ModelSpec(
        products=Product,
        product_files={"term_policies": Product.TERM, "savings_policies": Product.SAVINGS},
    )

    @case(Product.TERM)
    def benefit(self, t: int) -> float:
        return self.face_amount

    @case(Product.SAVINGS)
    def benefit(self, t: int) -> float:
        return self.account(t).value

    @case.default
    def benefit(self, t: int) -> float:
        return 0.0
```

- `[build] products` (or `uju build --products`) chooses the products to build. Each product gets its
  own engine, built from only that product's definitions.
- The product of a policy comes from the name of its policy file, through `product_files`.
- `@case.default` is the definition for products without their own.

## The model contract

`uju_spec = ModelSpec(...)` is the one place where a model tells the framework about itself: the output
list, the products, where the time axis starts and ends, optional policy fields, values to carry across
policies, and the column of the global table. See [The model contract](../reference/modelspec.md).

## What a definition cannot do

Definitions are a subset of Python, because each one has to become C. Lambdas, lists and dicts as values,
functions of other packages, imports inside a definition and passing `self` to another function are refused.
The build names the definition, the line and the reason, and there is no silent fallback to Python.
[Model grammar](../reference/grammar.md) lists what is accepted.

## A workflow

1. Write definitions with return types.
2. Run `uju check`. Its errors are the list of what is still missing.
3. Look at one policy with `uju inspect policy 0 --times 0:24`, or in [ujuboard](../ujuboard.md).
4. Set `[[run.vars]]` in `uju.toml` and run `uju run`.
5. Compare against a previous result with `uju compare`.
