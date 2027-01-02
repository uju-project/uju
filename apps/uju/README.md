# uju

`uju` is an actuarial modeling framework. You write an actuarial model as **Python properties and
time-dependent methods**. The framework analyzes that source statically, picks only the computations an
output needs, and either runs them or compiles them into a C engine artifact. The modeler expresses
formulas and types in Python. The framework takes care of caching, the variable dependency graph, the
computation order, the time direction, the memory layout for execution, and the generated code.

This one document covers everything needed to use the `uju` package and its CLI: the rules for writing a
model, how dependencies are analyzed, configuration, building and running, and the order in which to
diagnose performance.

```powershell
uv add uju          # the framework and the uju CLI
uv add ujuboard     # the dashboard: a separate executable that reads the same uju.toml (no config of its own)
```

The two are separate executables and do not import each other, so list each one you need.

## What the framework does

From model source to run results, the flow is as follows.

1. When the model class is created, `UjuMeta` adds caching and return type handling to each `@property`
   and each `(self, t)` method.
2. `ModelAnalyzer` reads the AST of each definition, collects references such as `self.x`, `self.x(t)`,
   and `self.x(t + 1)`, and builds the variable dependency graph.
3. It follows the graph upstream from the output variables and selects only the variables that are
   actually needed.
4. From the dependencies, the time references, and the scenario dependence, it decides the order of the
   properties and of the forward and backward time loops.
5. The IR (`uju.ir`) reads the selected definitions into a typed intermediate representation, and the
   compiler (`uju.compiler`) compiles them into a C engine artifact per product.
6. The generated `main.py` uses the engine runner (`uju.run.runner`) to iterate over policies, scenarios,
   and run ids, and saves the results as parquet files and logs.

The Python model class is the **definition of the computation**, easy for a person to read and verify.
The result of `uju build` is the **program** made from that definition for particular outputs and a
particular run layout.

The main parts are these.

- `Uju`: the model base class. It provides the input state, the table pool and table reads
  (`table_lookup` and others), cache invalidation, and the Python computation path.
- Formula helpers (`at`, `put`, `round_half_away`, and others), text helpers (`num_to_text`, `text_left`,
  `text_mid`, and others), and the carry-over `carry_into`: their result depends only on their arguments,
  so you call them without `self.`. In the engine, the C version in the runtime runs.
- `UjuMeta`: the metaclass that applies automatic caching and return type handling to static and
  time-dependent variables.
- `Array`, `Record`, `Shape`: schema declarations that set the dtype and shape of the generated code.
- `ModelAnalyzer`: the static analyzer for variable definitions, dependencies, time direction, policy
  and scenario dependence, and duplicates.
- The IR (`uju.ir`) and the compiler (`uju.compiler`): they read the definitions into an intermediate
  representation, interpret it (`Model.compute`), and compile it into the C engine.
- The `uju` CLI: the entry point for configuration, checks, sorting, building, running, and diagnosis.
  The dashboard is the separate executable `ujuboard`.

## Writing a model

The contract with the CLI is that the top level of the package exposes a `Model` that inherits from
`Uju`. A value that does not depend on time is a `@property`. A value that depends on time is a method
with exactly the signature `(self, t)`.

```python
# mymodel/__init__.py
from uju import Uju


class Model(Uju):
    @property
    def premium(self) -> float:
        # Finds the row with key (plan, sex) in the rates table and reads the column premium.
        return self.table_lookup("rates", self.plan, self.sex, "premium")

    def account_value(self, t: int) -> float:
        if t == 0:
            return self.premium
        return self.account_value(t - 1) * (1 + self.credit_rate(t))

    def benefit(self, t: int) -> float:
        # Pays the account value in the last month of the projection. It reads the run scalar
        # projection_months as it is.
        return self.account_value(t) if t == self.projection_months - 1 else 0.0

    def reserve(self, t: int) -> float:
        # Retrospective reserve: last month's reserve with interest, less this month's benefit. It reads
        # only its own past (t - 1), so it is forward, and the guard for the first month keeps t - 1 from
        # reading before the start of the array.
        if t == 0:
            return self.premium
        return self.reserve(t - 1) * (1 + self.rate(t)) - self.benefit(t)
```

Tables are read with the `Uju` method `self.table_lookup(table, keys…, column)`. `rates.parquet` must be a
parquet file that declares `plan` and `sex` as its keys. The rules are in "Reading tables" below.

Write the index with which a time method reads another time in **a form that is visibly inside the
array**, such as `t`, `t - k`, or a constant (the backward form that reads `t + k` is described in "Time
direction and computation layers" below). A model reads the six run scalars, `self.projection_months`,
`self.valuation_year`, `self.valuation_month`, `self.run_id`, `self.policy_id`, and
`self.policy_file_stem` (the name of the policy file), and `self.scenario_id` as they are. The
`if t == self.projection_months - 1` of `benefit` goes into the engine as written. A definition that reads
any other `Uju` property (`global_table_name` and so on) is refused by the build.

When the class is created, `UjuMeta` applies the following.

- `@property`: it becomes a `functools.cached_property`, computed once per model instance.
- `(self, t)` method: it is wrapped in a per-time cache, so the value for the same `t` is not computed
  again.
- Return type: it is resolved once at class definition, and a `None` or scalar return value is broadcast
  to fit a scalar, an `Array`, or a `Record`. A returned array of numbers or bools is converted to the
  declared element type, as the engine stores it.

This cache is how the model behaves when you explore it directly as a Python object. A built engine keeps
values in its own storage, so there are no Python descriptor calls or cache lookups.

You may split a model into mixins, but **the same public attribute name must not be defined again in two
or more classes or within one class.** `ModelAnalyzer` reports it as an error instead of letting the
Python MRO silently override it. Use `@case(Product.X)` only to split a definition by product on purpose,
and name the products when you build. The definition for the products that have no definition of their
own is `@case.default`, written without parentheses. A `@case()` that names no product is a `TypeError`.
A mixin inherits `Uju` like `Model`: the class body of a `Uju` subclass is what collects several `@case`
definitions under one name, so in a plain class the build refuses them as class attributes.

```python
from uju import Uju, case


class ProductLogic(Uju):
    @case(Product.TERM)
    def benefit(self, t: int) -> float:
        return self.face_amount

    @case(Product.UL)
    def benefit(self, t: int) -> float:
        return self.account_value(t)

    @case.default
    def benefit(self, t: int) -> float:
        return 0.0


class Model(ProductLogic, Uju):
    ...
```

## Math, arrays and functions

A definition is Python, but only the part of it that has the same meaning in C. The accepted forms are listed in
the [model grammar](https://uju-project.github.io/uju/reference/grammar/) and the functions in the
[function reference](https://uju-project.github.io/uju/reference/functions/). The build refuses anything else
and names the definition, the line and the reason. This model values a call option on three funds by simulation and uses most of
what there is:

```python
import math
from typing import Annotated

import numpy as np

from uju import Array, Shape, Uju
from uju.finance import discount_factor
from uju.linalg import cholesky
from uju.stats import random_normal

WEIGHTS = (0.5, 0.3, 0.2)
VOLATILITY = (0.15, 0.20, 0.25)
CORRELATION = ((1.0, 0.6, 0.5), (0.6, 1.0, 0.4), (0.5, 0.4, 1.0))


def payment(price: float, strike: float) -> float:
    return max(price - strike, 0.0)


class Model(Uju):
    @property
    def loading(self) -> Annotated[Array[float], Shape(3, 3)]:
        return cholesky(np.array(CORRELATION)) / math.sqrt(12.0)

    def prices(self, t: int) -> Annotated[Array[float], Shape(3)]:
        if t == 0:
            return np.ones(3)
        numbers = np.array([random_normal(2026, self.scenario_id, t, k) for k in range(3)])
        volatility = np.array(VOLATILITY)
        return self.prices(t - 1) * np.exp(volatility * (self.loading @ numbers) - volatility**2 / 24.0)

    def average_price(self, t: int) -> float:
        return sum(np.dot(WEIGHTS, self.prices(k)) for k in range(t + 1)) / (t + 1)

    def option_value(self, t: int) -> float:
        return payment(self.average_price(t), 1.0) * discount_factor(0.03, t / 12)
```

- **Numbers.** `int`, `float`, `min`, `max`, `abs`, and the functions of `math`: roots, exponentials, logarithms,
  trigonometric and hyperbolic functions, `erf`, `floor`, `isnan` and others. The engine has its own implementation
  for the calculation over time; a property that reads a table or a policy field uses the math library of the
  operating system, so its last bit can differ between operating systems. Outside the domain of a function the engine gives NaN or an infinity,
  where Python's `math` raises.
- **Arrays.** Operators, comparisons, slices and about 70 NumPy functions work on whole arrays with NumPy's
  broadcasting rules, and `x.sum()` is the same as `np.sum(x)`. The shape of an array must be known when the model is
  built. Selecting elements with an array of conditions (`x[x > 0]`) is not accepted; use `np.where`.
- **Ranges.** `sum`, `min`, `max`, `any` and `all` take `value for i in range(…) if condition`.
- **Functions of the model.** A function written with `def` in the model package can be called from definitions and
  is compiled with them. It reads its arguments and module constants, not `self`, and it cannot change an array it was
  given.
- **The library.** `uju.finance` (interest, cash flows, curves, options), `uju.life` (death rates, survival, life
  annuities and insurances), `uju.stats` (normal distribution, random numbers), `uju.dates` (months and dates as
  integers) and `uju.linalg` (Cholesky decomposition, linear systems). Each function has a docstring. Import them
  from their module; `from uju import *` does not bring them in.
- **Random numbers.** `random_uniform(seed, i, j, k)` and `random_normal(seed, i, j, k)` are fixed by their four
  integers. The numbers do not depend on the order of computation, on how a run is split, or on the machine
  (`random_normal` takes a logarithm, so its last bit can differ between the engine and the Python path).

## How variable dependencies are found

### 1. Collecting definitions

The analyzer collects the public `@property` definitions and `(self, t)` methods from the inheritance
hierarchy of `Model`. For each definition it keeps the source location, the return type, whether it is a
scalar, an array, or a record, and the AST. For a model that uses `@case`, it selects only the
definitions of the given product and builds an independent graph. The union graph without a product
choice is usable for exploring, but it mixes the logic of different products and cannot be built. A
model that declares products (`products` of `uju_spec`) therefore needs a product choice in
`[build] products` or `uju build --products`. Without one, `uju build` and `uju run` stop before the
analysis with `Choose [build] products (candidates: …)`, and `uju check` reports the same as an error and
ends with exit code 1.

### 2. Strong and weak dependencies

The AST visitor classifies direct `self` references as follows.

| Model code | Class | Meaning |
| --- | --- | --- |
| `self.x` | strong dependency | `x` is needed first to compute the current value |
| `self.x(t)` | strong dependency | `x` at the same time is needed first |
| `self.x(t - 1)`, `self.x(t + 1)` | weak dependency + time reference | included in the computation closure, but not ordered by the plain DAG alone |
| `self.x(0)` or a non-affine time expression | weak dependency | the variable is needed, but its time and layer are decided separately |

Strong dependencies are the constraints for the topological sort and for cycle errors. Weak dependencies
are also part of the upstream closure of an output, so nothing is left uncomputed. They are excluded from
the strong cycle check, so that a normal recursion such as `x(t - 1)` is not mistaken for a graph cycle,
and they serve as sorting hints where possible.

For example, when the only output is `reserve`, the analyzer starts at `reserve` and transitively
collects `benefit`, `rate`, and the model point and table values those variables read. Unrelated
variables are left out of the generated engine. The graph is also written to `index/*.graph.jsonl` and
`index/*.variables.jsonl` in the build folder, so the dashboard and other scripts use the same
analysis.

### 3. Time direction and computation layers

A time method is computed in a direction that follows from the form of its references.

- Reading its own past, `self.x(t - 1)`, forces forward: it runs from the low times upward.
- Reading its own future, `self.x(t + 1)`, makes it backward: it runs from the high times downward.
- A time method that depends on a backward variable at the same time inherits the backward property.
- With no time reference, or no reference to the future, it is normally placed in the forward loop.
- When an index is not `t ± integer` (`12 * (t // 12 + 1)`, `max(t, 5)`, an alias `nxt = t + 1`, the
  loop variable of `for s in range(t + 1, N)`), the analyzer computes the interval of `index - t`
  (`analysis.timeindex.TimeIndexScope`). A self read that is always later is backward, one that is
  always earlier is forward, and if the sign cannot be decided it is a validation error.

A definition that runs down from maturity, such as a prospective reserve, is backward. It needs a guard
that blocks the read in the last month, so that `t + 1` does not read outside the time array. If it does,
that policy is recorded as failed with an `IndexError`.

```python
    def pv_benefits(self, t: int) -> float:
        # Starts at 0 in the last month and discounts backward. It reads its own future (t + 1), so it
        # is backward.
        if t >= self.projection_months - 1:
            return 0.0
        return (self.pv_benefits(t + 1) + self.benefit(t + 1)) / (1 + self.rate(t))
```

A guard is a comparison of values and cannot be proven statically, so `uju check` does not block it. A
policy that actually reads outside is recorded as failed by the engine (see "Diagnosing time array
indexes" below).

A definition that reads both its own past and its own future is a validation error, because in either
direction some value would not be filled yet. Reading the opposite side of **another variable** is not
an error by itself. The computation layer of that variable is placed one step earlier, so that its whole
time loop finishes first. Whether an index can be on the opposite side is decided by the interval above,
and a `t` expression that cannot be proven (`self.x(self.duration(t) + 1)`) is treated as possibly on the
opposite side. If that variable in turn waits for the reader, so that the layers cannot be separated, the
build names the pair and stops.

An index without `t` (`self.discount(12)`, `self.pv_benefits(0)`, `self.in_force(self.elapsed_months)`) can
also be a time the loop has not reached yet. For an integer constant index, and for a read at a position
that runs on every call of the definition, the same rule places the target in an earlier layer. An index
read from a property value inside a branch or loop, or after an early return
(`if self.age(t) >= K: self.x(self.deferral)`), does not split layers. If the target stays in the same
loop, the engine checks the order at run time, and when the index is on the side the loop has not
computed yet, that policy is recorded as failed. `uju check` reports such reads with `[warning]`.

When a definition uses a scalar field of its own returned Record as an index (`rec.t_mark = t` followed by
`self.x(int(rec.t_mark))`), the analyzer derives the value of that field by induction. At each step the
field starts from 0 or from the value of its own previous step (`carry_into(rec, self.risk(t - 1))`), so
if no assignment in the body exceeds `t`, the field is always at most `t`. Such a read is classified as a
read of the past and gets no run-time check. If the Record is passed to an alias, a helper, or `setattr`,
or a field is assigned incrementally, the field value cannot be derived and the run-time check stays.

The same holds when a property reads a time method at a particular time, as in `self.x(0)`. The basic
single layer of `properties → time loops` cannot compute it, so the time loop of `x` finishes first and
the property is computed in the next layer. In this way the computation plan repeats the following
structure as often as needed.

```text
layer 0 properties → layer 0 forward loop → layer 0 backward loop
layer 1 properties → layer 1 forward loop → layer 1 backward loop
...
```

The policy and scenario dependence of each variable also starts from the direct references and
propagates through the whole graph of strong and weak dependencies. A variable that reads a variable
depending on `scenario_id` is therefore classified as scenario dependent, even without reading
`scenario_id` itself, and is computed inside the scenario loop. Policy rows and `policy_id` decide the
policy-dependent layout and the place of execution in the same way.

### 4. The Python computation path

`Model.compute(variables=...)` is the reference path. It computes with the IR interpreter
(`uju.ir.interpret`) without a build. It computes the properties in topological order, creates the time
axis for the time methods (its length is `calc_end_max`, or `projection_months` without it), and fills it
in the forward and backward directions. It computes each policy to its `calc_end` and does not stop at
the valuation date + `projection_months`. So when the model sets `calc_end_max` and `projection_months`
is shorter than the remaining term, a backward (present value) variable holds the value to maturity
here and the value up to the horizon in a run. `uju run` prints an `[info]` line when this applies;
`uju inspect policy` does not. One case is not cut in a run either: a layer that a later layer reads at a
time that can lie past the horizon (`self.x(self.term_months - 1)`) is computed to `calc_end`, so a
backward variable in that layer holds the value to maturity. Which layers those are depends on the
recorded variables, so the same variable can hold either value in two runs that record different
variables. The engine takes a time written with `t`, an integer, or the `calc_origin` property (minus an
integer) to be inside the horizon, so such a read does not extend the layer. An integer at or past the
valuation date + `projection_months` is outside it all the same, and the run reads 0 there without an
error: `self.x(10)` with `projection_months = 6`, for a policy valued four months or less after its
start. A time after `t` is outside it in the last months before the horizon: `self.x(t + 3)` reads 0 in
the last three. The engine goes by the name `t`, in a property too, where `t` is only a local name:
`sum(self.x(t) for t in range(self.term_months))` in a property adds up to the horizon, and the same sum
written with `k` adds up to `calc_end`. The layers that a layer computed to `calc_end` reads are not
extended either, so where it reads an earlier layer at `t`, its values past the horizon come from zeros.
`uju check` lists a recorded variable that reads a time after `t` or reads `self.projection_months` as
horizon-dependent, like a backward one, and lists the other cases as possibly horizon-dependent.
With `variables` (the same meaning as `--vars` in the CLI) it computes only the upstream of those
variables and returns a 0-dimensional `numpy.recarray`. The record has a field for each requested
variable and each definition it reads. A definition that was not computed has no field, so reading it
raises `AttributeError`. Without `variables` the record has every definition.

```python
model = Model(
    valuation_year=2026,
    valuation_month=1,
    projection_months=120,
    table_dirs=["data/tables"],
    policy_filepath="data/policies/pol.parquet",  # one policy file, not a folder
)
model.policy_id = 0  # row number in that file (0-based); changing it clears the policy-dependent cache
result = model.compute(["account_value", "reserve"])
print(result.reserve)
```

A policy is chosen with `policy_filepath=` of the constructor (one file) and `policy_id` (a row in that
file). `[run] policy_dir` is the setting with which `uju run` goes through a whole folder, so the
constructor does not accept it, and `self.policy` is read-only. To look at one policy directly from the
CLI, run `uv run uju inspect policy 0`. It uses the same interpreter to print the value of each variable
of `[[run.vars]]` at the valuation date, the tables that were looked up, and the first exception, and it
runs without a build (see "CLI" below).

This path is useful for writing a model, for interactive checks, and for comparing values with the
engine. The traceback of an exception points to the line in the model file. Large runs over many policies
and scenarios use the build path below.

## Build: the C engine

### Choosing what to build

The build starts from the union of the **output list** of the model and the recorded variables chosen for
this run (`[[run.vars]]`, `--vars`), and analyzes only the upstream closure that is needed. The
definitions are read into the IR (`uju.ir`) and compiled into a C engine artifact per product
(`uju.compiler`). The IR parser defines the forms (the grammar) allowed in a definition body. For any
other form the build prints the definition name, the line, and the reason, and stops. There is no hidden
fallback to Python.

The compile plan splits the definitions into three groups (`uju.compiler.plan`).

| Group | What | When it is computed |
| --- | --- | --- |
| Host definitions | independent of the scenario and of a form that is not moved to C: input reads (`table_lookup`, `policy_field`, and others), `try`, text functions, `calendar.monthrange`, text return values | per policy, the prep program computes them in C (the interpreter only when C cannot produce the same value) and passes on only the values the engine reads |
| Policy constants | the rest of what is independent of the scenario | once per policy, by the engine, as scalars |
| Lanes | scenario dependent | per batch of scenarios, by the engine, as vectors |

Host definitions are computed in C for each policy by the prep program that the build produces together
with the engine (`uju.compiler.prep`). Only where C cannot produce the same value as the interpreter
(division by zero, overflow, and so on) does the interpreter compute that definition for that policy
again. The only input the engine reads directly is a grid cell (`grid_cell`). The engine receives the five
run scalars (`projection_months`, `valuation_year`, `valuation_month`, `run_id`, `policy_id`) and
`scenario_id`; `policy_file_stem` and `run_param` are host values. **A recorded variable has to be computed
by the engine**, so if its body reads an input directly, the build stops with
`Recorded variable X is a definition computed by the host, so the engine cannot aggregate it`. Move the
input read into a property and let the recorded variable read that value. A read that depends on `t` and
not on the scenario, such as `grid_cell` with a fixed scenario, goes into another time method that the
recorded variable reads.

In a time loop, time is the outer loop, and inside it all time methods run in dependency order. For each
product the build prints three lines: `[product] kernel …, prep program …` with the two artifacts,
`N kernel definitions, M host definitions (K/L in the prep program)`, and the seconds spent on source
generation and on compiling.

### The output list: changing recorded variables does not compile again

The model contract declares the list of variables the model keeps ready.

```python
class Model(Uju):
    uju_spec = ModelSpec(outputs=("reserve", "pv_premiums", "pv_benefits"))
```

One artifact computes the closure of the whole list, and a run chooses which of them to record and at
which times (`[[run.vars]]`). A choice within the list, whether you change the variables or the times,
therefore uses the same build cache entry. If you choose a variable outside the list, uju builds once for
"the list plus the chosen variables" (it reports `outside the output list: X`) and uses the cache from
then on. In neither case do you run a separate compile command. A model without an output list is built
from the chosen variables alone. The number of scenarios (the total) is built in like an axis value. A
run with another number builds once for that number and then uses the cache. A run that changes only the
scenario range (`[run] scenarios`, `--scenarios`) does not build.

### Memory layout and iteration axes

The shape of each value follows from the analyzed return type (`uju.compiler.layout`).

- Property: a scalar, or the declared array or record shape.
- Time method: `(T, ...)` with a time axis in front, where `T` is `uju_spec.calc_end_max` of the model.
- Scenario-dependent time method or property: `(T, S, ...)` or `(S, ...)` with a scenario axis added.

The width `S` of the scenario axis is `[run] num_scenarios` and becomes the width of `lane_axis()` in the
model. The artifact is compiled for that width (`num_scenarios` in the build fingerprint), so a run
compares the width of the artifact with the width of this run. The prep program is built for the same
width, so C computes the definitions whose size depends on the number of scenarios (`lane_at`, `lane_put`,
`scenario_column`). When you run from a model folder, each width has its own build cache entry, so
changing the number of scenarios is one line of configuration (the first run compiles that width once).
**Memory is proportional to the width.** Scenario-dependent fields grow by a factor of `S`, so when you
raise the number of scenarios, look at the memory per worker too (the automatic value of `uju run -j`
takes this size into account).

A scenario table is a table whose first key level is the scenario axis. When a scenario read
(`scenario_column`, `grid_ref`) passes one key fewer than the number of key levels of the table, the first
level is read as the scenario axis. When it passes as many keys as levels, the table is read as one
without a scenario axis and all lanes see the same row. The name of the first level is not looked at, and
its values must be integers. Lane `s` is the `s`-th value of the first level. For `grid_ref`, the file
must hold one row per scenario for each combination of the other keys, and within a combination the rows
must be in ascending scenario order, the same number of rows apart for every combination. A file sorted by
the scenario and then the other keys, or by the other keys and then the scenario, is laid out that way.

A scenario table is read for the first `num_scenarios` scenarios. A table whose scenario axis has fewer
values than that, and more than 1, leaves **only the policies that actually read that table** as failed
(the engine stops at the place where `scenario_column` or `grid_cell` reads). Tables with different
numbers of scenarios for different purposes can sit in the same table folder, and a run computes as long
as it does not read them. Before the run, `uju run` and `uju check` count the tables whose scenario axis
the model reads by literal name, report each table that is too short with one `[warning]` line, and
continue. A read whose table name is decided at run time cannot be counted beforehand. The `detail` of a
failed policy holds the table name, the number of values, and the number of lanes.

```text
[warning] The scenario axis (scenario) of table 'rates_500' has 500 values, fewer than [run] num_scenarios = 1000 (read by: short_rate). A policy that reads that table is left as failed (it is computed if the table is not read).
```

Any other dimension whose width is a property of the run is declared by the model with
`run_axis("name", default)` and set by `[run.axes]`. Axis values are part of the build fingerprint too,
so each value compiles once.

Not every time field keeps the full length of the time axis. A time method that is read only a fixed
number of steps into the past (forward) or the future (backward) within the same loop keeps only that
many steps (the retention window). A field that a property reads, that is read across a loop boundary, or
that is read at a non-affine time keeps the whole range.

### The computation range: where the valuation date is on the axis

**Results of uju are always relative to the valuation date.** `time = 0` in `[[run.vars]]` is the
valuation date and `time = k` is k months after it, and row m of a `by_month` result is m months after
the valuation date too. This is what makes it possible to add up across policies as they are, even when
the valuation date is at a different position for each policy.

Where the time axis of a model starts differs from model to model. Many models start at **policy
inception**, and the valuation date is later by the elapsed months. That position is set by the **model contract** (`uju_spec = ModelSpec(…)`). The default is 0. A
model whose axis starts at the valuation date does not set it.

```python
from uju import Uju, ModelSpec

class Model(Uju):
    uju_spec = ModelSpec(
        calc_origin="months_since_issue",   # the valuation date on this axis = where the computation starts
        calc_end="term_months",             # where the computation ends (exclusive)
        calc_end_max=12 * sizes.MAX_TERM_YEARS,   # an upper bound no policy exceeds: the time axis length (integer)
    )
```

**It is written in the model, not in the configuration.** It is not a value but a *name* in the model
namespace. What the name refers to is decided only inside the model, and `uju.toml` is not committed to
git, so it does not come along when the model is cloned. The same rule applies to the model name and the
product list (`products`). There is no way around it through the configuration. The framework reads one
thing from the model class, `uju_spec`, and `ModelSpec` checks syntax and types **when it is created**. A
wrong declaration stops at the moment the model is imported.

**The position of the valuation date differs for each policy, so you write the name of a model property,
not a value.** The only syntax is `<name> | <name> + <integer> | <name> - <integer> | <integer>`
(`uju.timeaxis`). The expression ends up as engine code, so every extension of the syntax turns the
declaration into code, and a declaration has no way to point at the place that is wrong. If you need two
names, extend the model, not the syntax.

- The name **must be a `@property`.** The value has to exist before the time loop starts, so a time
  method cannot be used.
- The name must exist **for every product** (the same rule as for outputs). If only one product has it,
  the policies of the other products cannot determine their range, and the build stops.
- It is added to the computation list automatically, even when it is not upstream of an output.

The entries do different things.

| Entry | Read by | What changes |
| :--- | :--- | :--- |
| `calc_origin` | **aggregation** | Output times and `by_month` rows read that time as 0. |
| `calc_end` | **the time loop** | The upper bound per policy becomes tighter: nothing after the end of the policy is computed and thrown away. |
| `calc_end_max` | **arrays** | The length of the engine time arrays. An axis that starts at inception must set it. Without it the arrays have `projection_months` entries and long policies are cut off before maturity. |

`calc_end` is clamped to `min(max(end, 0), upper bound)` so that it never exceeds the size of the result
arrays, and a negative `calc_origin` is read as 0. A policy whose `calc_origin` is at or after its
`calc_end` (it matures in the valuation month, or matured before it) has no month left: all its values
are 0, and it is not a failed policy. Values at and after `calc_end` are 0 whatever the formulas give
there, so in a model whose values are already 0 after the end of a policy `calc_end` only reduces the
amount of computation. **Even with `calc_origin` set, the
head (from 0 on the axis to the valuation date) is still computed**, because cutting it would change
values. Formulas that build the monthly values of a policy walk the time axis arrays from 0 with their
own index (the age and the contract year at each month, for example), so the loop always starts at 0.

**`[run] projection_months` is the projection horizon from the valuation date.** The loop runs up to
`min(calc_end, valuation date + projection_months)`. `by_month` has `projection_months` rows, and the
rows after that end are 0. To compute everything up to maturity, use `projection_months ≥ calc_end_max`,
and a save time `time = k` needs `k < projection_months`. Outside the horizon the values are zeros that
were never computed, and a definition that reads a time out there (`self.x(t + 5)` in the last five
months before the horizon) reads such a zero. The
Python path (`uju inspect policy`, `Model.compute`, ujuboard) does not cut at the horizon; see "The
Python computation path".

The build log prints the range that was determined and the position of the valuation date, so check
there that it was read as you intended.

### What `uju build` does

```powershell
uv run uju build
```

1. It analyzes the model and the selected products and writes the JSONL graph and metadata.
2. It fixes the computation closure of the output variables, the forward and backward classification,
   and the computation layers.
3. It copies the Python files of the model package into the build folder (without `__pycache__`).
4. It generates a `main.py` that leaves the iteration over policies, scenarios, and run ids, the reading
   of the run inputs, the aggregation, and the saving to the engine runner (`uju.run.runner`). `main.py`
   holds only the facts of the build (literals) and the call of the runner.
5. It creates the C engine artifact and the host layout of each product in `engine/`
   (`uju.build.engine`).

The C compiler is `ziglang` (the clang of zig), a dependency of uju. It is installed together with uju,
and a `uju run` from a model folder builds with it on a cache miss. `uju doctor` reports a missing
installation with `[warning]`. Changing only the times of the recorded variables leaves the C source
unchanged, so nothing is compiled again. Adding or removing a variable compiles again. The compiled
artifact is also kept in `engine/` under the cache root (visible in `uju cache show`), so for the same
source it is copied even when the build folder differs.

Engine values are always byte-identical between identical artifacts. Against the interpreter
(`Model.compute`) most values are bit-identical, and the others differ by as much as the two
implementations of real powers, `exp` and `log` do (around 1e-15 relative; a value that is a small
difference of two larger numbers can differ by more in relative terms).

### Diagnosing time array indexes

The length of the engine time arrays is `uju_spec.calc_end_max` of the model, or `projection_months` if
it is not set. When a property or a time method reads a time method with a run-time index other than `t`,
as in `self.base(self.last)`, and that index is outside the time axis, the engine stops at that read and
records the policy in `failed_policies` of `shard.json` with an `IndexError`
(`the time of base() is outside the time axis`); the exit code is 3. The interpreter stops at the same
place. Array indexes follow the same rule.

- **Static: `uju check`.** A read whose index **surely** exceeds the length (`t + k` with k at least the
  length, an integer constant at least the length) exceeds it for every policy because `t ≥ 0`, so it is
  an `[error]` (exit code 1). Only the closure of the recorded variables is checked, and for each product
  only the bodies of that product.
- **Dynamic: the run.** A read that might exceed the length is checked by the engine for each policy.
  `uju inspect policy` traces such a policy with the interpreter.

## Schemas and utilities

To return several fields together, use a `Record` subclass. For a fixed-length array, use
`Annotated[Array[T], Shape(...)]`.

```python
from typing import Annotated

from uju import Array, Record, Shape, return_value


class Benefit(Record):
    amount: float
    months: int


class Model(Uju):
    def cashflows(
        self,
        t: int,
    ) -> Annotated[Array[float], Shape(120)]:
        values = return_value()
        values[0] = self.premium
        return values

    def benefit(self, t: int) -> Benefit:
        rec = return_value(Benefit)
        rec.amount = self.cashflows(t)[0]
        return rec
```

- `return_value()` and `return_value(MyRecord)`: return the storage for the return value of the current
  definition, filled with zeros. Call it without an argument for an array return and pass the class for a
  Record return. In the engine it points to the output slot that is already allocated, so call it once
  per definition and only in the form of the return annotation, and return the value on every path.
  Without `return` the engine would keep what was written to the slot and the Python path would return
  zeros. A Record cannot be created with its constructor (`Benefit()`) inside a definition. `uju check`
  stops on each of these.
- `self.policy_field(name, default=…)`: reads one field of the current policy. If the field is missing it
  returns `default`. If no default is given, or it is `float("nan")`, it stops (`default=None` is an
  ordinary default). An empty value in the file (null or NaN) is not a missing field: it reads as 0, or
  as empty text in a text column, and the default is not used. A column that holds no value and has no
  type in the file (a pandas column of `None`) follows the read: it is 0 for a `float`, `int` or `bool`
  declaration or a numeric default, and empty text otherwise. Text values are folded to upper case. How
  missing fields are handled is described in "Checking model point fields". Numeric fields (bool, integer, real, decimal) are read as float64 whatever their
  dtype. A bool field is 0.0 or 1.0, and a narrow integer such as int8 does not wrap. If you need an
  integer, read it through an `-> int` property. An integer field above 2^53 loses its last digits, so the
  check before a run reports it with `[warning]`. Store a field that is an identifier, such as a policy
  number, as a text field. The columns `name(1)` and `name(2)` of one array field are all numbers or all
  text, and a run stops on a policy file that mixes them.
- `carry_into(rec, self.benefit(t - 1))`: copies the values of the Record of the previous time into the
  storage of this time (the local variable received from `return_value(MyRecord)`). This is the idiom for
  a Record that persists across times. In the engine it becomes an in-place carry-over.

**The contract for strings.** A string is a value, so it can be used in properties, Record fields, and
policy columns. In the engine it is held as an **integer code** (a string dictionary built for each run)
and used in `==` and `!=` comparisons. The engine does not handle characters. Concatenation with `+` and
the slicing, length, and number conversion of the text helpers (`text_left`, `text_mid`, `num_to_text`,
and others) are computed by the host, once per policy before the engine, and passed on as codes. The IR does not accept
ordering comparisons of strings, string indexing, or string methods. A text field of a Record has a fixed
width (64 characters by default), and a value that does not fit stops with a `ValueError` instead of
being truncated.

`records.py` (Records), `enums.py` (IntEnums), and `sizes.py` (lengths of array axes) are the **standard
files of a model package, but they are not required.** The build does not look modules up by name; it
follows the objects that the definition bodies read. When a file is missing, `uju check` reports the items
that check that file as `[skip]`, and `uju format` skips it. If you define these things in another
module, re-export them from the standard file so that those items check them.

## Reading tables

The table API consists of the table methods of `Uju`. A definition of `class Model(Uju)` calls them as in
`self.table_lookup(…)`, and they read `<table name>.parquet`, found by searching `table_dirs` in order.
The interpreter and the engine read the same table pool. In the engine, table reads are computed per
policy by the host and passed on (the prep program reads them in C, `uju.compiler.prep`). The only thing
the engine reads directly is a grid cell (`grid_cell`).

The flat pool is kept in `pools/` under the cache root and is selected by the hash of all bytes of the
table files. If you change one cell of a table and save it again, the next run rebuilds the pool from the
changed table. A fresh copy of tables with the same content uses the same pool. The hashes are recorded
in `pools/signatures.json`, and a file whose size and modification time (nanoseconds) match the record is
not hashed again. If a table file changes during a run, the process that built the pool prints the names
of the changed tables with `[warning]`. Run again after the tables have been written completely.

```python
qx = self.table_lookup("mortality", self.sex, self.age, "qx")
name = self.table_lookup_text("products", self.plan, "name", default="")
last = self.table_cell("curve", self.table_row_count("curve"), "rate")
```

- `table_lookup(table, keys…, column)`: give the keys in the order of the key levels of the table, and
  select the value column with the last argument. With exactly as many arguments as keys, the first value
  column is read. If several rows have the same key, the first row is read.
- Text values are read with `table_lookup_text` and `table_cell_text`.
- `table_cell(table, row number, column)`: one cell by 1-based row number. Row 0 is the last row, and a
  negative number counts back from it. The number of rows is `table_row_count`, and the number of data
  columns (without keys) is `table_column_count`.
- A read that finds nothing stops. Pass `default=` only for reads that may be missing. The engine
  branches the same way.
- Table names, key values, and column names are not case sensitive.
- A calendar month grid is read with `grid_ref` and `grid_cell`, and a scenario lane vector with
  `scenario_column`.
- `global_value(name)` reads one setting of this run from the global table, which has one row per
  setting name and one column per run. The table is `[run] global_table_name` (a table name, not a path;
  default `run_settings`). The column is `uju_spec.run_column` with the run_id in place of `{id}`
  (default `run_{id}`, so run_id 7 reads `run_7`).

**The parquet file declares the keys.** Table reads take the keys from `index_columns` in the pandas
metadata of the parquet file. The columns written as the pandas index are the key levels, and the rest
are value columns. A plain parquet file without declared keys (written with the default `RangeIndex`) is
a table without keys and cannot be looked up by key, so write the key columns as the index.

```python
frame.set_index(["plan", "sex"]).to_parquet("tables/rates.parquet")
```

`uju data convert` does the same from the CLI. It reads CSV or xlsx and writes parquet with the columns
of `--keys` as the index. A policy file has no keys, so convert it without `--keys`. `uju data show`
prints the keys, columns, and dtypes of a parquet file.

```powershell
uv run uju data convert data/rates.csv --out data/tables --keys plan,sex   # a table: declares the keys
uv run uju data convert data/policies.xlsx --out data/policies            # policies: no keys
uv run uju data show data/tables/rates.parquet
```

When input state such as the policy, the scenario, or the table paths changes, `Uju` uses the downstream
side of the analysis graph to invalidate only the caches of the user variables that are affected.

## The work folder and finding the model

Commands use **the folder that has `uju.toml`** as the work folder. They walk up from the folder where
you run them, and `-C <dir>` names it directly. A command that needs `[run]` (`run`) prints where it
looked and stops if it finds none.

```text
myproject/                 <- work folder
  pyproject.toml
  uju.toml
  data/
  mymodel/
    __init__.py            <- exposes Model
    records.py
    enums.py
    sizes.py
```

**There is no way to pass the model package name.** No setting and no CLI argument exists for it. What
you choose is the model folder, in the order `--model`, then `[model] path` in `uju.toml`, then the work
folder. uju scans directly under the chosen folder statically with the AST (it does not import the
candidates) for a package that exposes `Model` at its top level, and there must be exactly one. The only
layout is flat; `src/` is not searched. If you have two models, put them in separate model folders and
choose with `--model` or `[model] path`.

## Configuration (`uju.toml`)

The **one** configuration file that people edit is `uju.toml` in the work folder. The general precedence
is **CLI arguments > `uju.toml` > code defaults**. `.env` is not read, and uju has one environment
variable of its own, `UJU_CACHE_DIR`, which places the cache.

```toml
[model]
# path = '\\server\models\1.2.0'   # version folder of a published model; when set, uju run runs it through the build cache

[build]
dir = 'dist/main'         # build folder for build and index (for run, use --build-dir)
# products = ["term"]
# The computation range (calc_origin, calc_end) is not set here but in the **model contract** (uju_spec = ModelSpec(…)).

[run]
valuation_year = 2026
valuation_month = 2
projection_months = 1200
global_table_name = "run_settings"
table_dirs = ['data/scenarios', 'data/tables']   # tables of earlier folders are used first
run_ids = [7]
num_scenarios = 1
policy_dir = 'data/policies'
out_dir = 'data/runs'
# group_by = ['plan_code']   # splits the sums of by_scenario and by_month by the values of a policy column

[[run.vars]]          # recorded variables: exactly one of time / times / range
name = "reserve"
time = 0                   # 0 is the **valuation date** (not 0 on the time axis of the model)

[[run.vars]]
name = "pv_premiums"
times = [0, 3, 6, 9, 12]

[[run.vars]]
name = "pv_benefits"
range = { start = 0, end = 120, step = 12 }
```

Recorded variables are run inputs, so they go into `[[run.vars]]` under `[run]`. The old name
`[[build.vars]]` is not accepted and stops; `uju config migrate` rewrites the block headers.
The keys of an entry are `name`, `time`, `times`, and `range`, and the keys of `range` are `start`, `end`,
and `step`. Any other key (a typo such as `stpe`) is reported as an undefined entry by
`uju config check`, `uju check`, and `uju run`, which stop with exit code 1. A variable can have several
entries (for example `time = 0` and a yearly `range`), and a time that they give more than once is saved
once, as with `--vars`.

Write path values in single quotes (TOML literal strings). Double quotes read `\` as an escape, so
Windows and UNC paths become parse errors.

Save `uju.toml` as UTF-8 without a BOM. If the file starts with a BOM or is saved as UTF-16, as with
"UTF-8 (BOM)" in Notepad or `Set-Content -Encoding UTF8` and `>` in PowerShell 5.1, the commands that
read the configuration (including `config migrate`) do not modify the file; they print the path and how
to save it, and stop with exit code 1.

Relative paths in `uju.toml` are **relative to the work folder**. Relative paths in CLI positional
arguments, in contrast, are relative to the current folder where you typed the command.

```powershell
uv run uju init             # create a new project (configuration only: uju config init)
uv run uju config show      # show the effective settings and where each value comes from (--json: the same as one JSON document)
uv run uju check            # check the configuration and the model contract; exit code 1 on a mismatch
uv run uju config migrate   # move to the latest structure while keeping existing values
```

Nothing reads an undefined entry (a misspelled key such as `num_scenario`), so the computation would use
the default instead of that value. Therefore not only `config check` and `check` but also the commands
that read the run inputs, `run`, `retry`, and `inspect policy`, report the entry and stop with exit
code 1. The decision uses the values read from TOML, as the run does, so the result is the same whether
you write a value as an inline table (`range = { ... }`) or as a sub-table under the entry.

`config migrate` compares the rewritten text with the original file. If even one defined value would be
lost or changed, it does not modify the file and stops with exit code 1. In that case, bring the reported
entries into the form of the template (`key = value` under `[run]`, `key = value` under a table header)
and run it again. If the original file cannot be read as TOML (a duplicate key, an unclosed array), there
are no values to compare, so nothing is rewritten and the command stops with the same
`Cannot read the config file` error as the other commands.

The single source for scalar settings is `uju.config.OPTIONS`, and the commented template is
`src/uju/config_template.toml`. `[[run.vars]]`, whose number of entries varies, is kept as a separate
structural block.

## CLI

```powershell
uv run uju init [APP_DIR]
uv run uju [-C WORK_DIR] config <init|migrate|show|check>
uv run uju [-C WORK_DIR] [--model MODEL_DIR] check [--json]
uv run uju [--model MODEL_DIR] format [--check]
uv run uju [-C WORK_DIR] [--model MODEL_DIR] build [BUILD_DIR] [--products NAME[,NAME]] [--vars NAME[,NAME]]
uv run uju [-C WORK_DIR] [--model MODEL_DIR] index [BUILD_DIR] [--products NAME[,NAME]]
uv run uju [-C WORK_DIR] [--model MODEL_DIR] run [--build-dir BUILD_DIR] [--vars NAME[,NAME]] [--cache-dir CACHE_DIR] [--no-build] [--out OUT_DIR] [--policies START:STOP] [--scenarios START:STOP] [-j [N]] [--chunk-size N] [--keep-parts]
uv run uju [-C WORK_DIR] [--model MODEL_DIR] retry OUT_DIR [--out OUT_DIR] [--cache-dir CACHE_DIR] [--no-build]
uv run uju [-C WORK_DIR] merge OUT_DIR [OUT_DIR ...] --out OUT_DIR [--policies START:STOP] [--scenarios START:STOP] [--json]
uv run uju compare OUT_DIR OUT_DIR [--rtol R] [--atol A] [--json]
uv run uju export OUT_DIR --out FILE [--force]
uv run uju data convert FILE[,FILE] --out TABLE_DIR [--keys NAME[,NAME]] [--sheet NAME] [--encoding NAME] [--force]
uv run uju data show PATH [--json]
uv run uju [-C WORK_DIR] [--model MODEL_DIR] inspect var NAME [--product NAME] [--vars NAME[,NAME]] [--json]
uv run uju [-C WORK_DIR] [--model MODEL_DIR] inspect policy POLICY[,POLICY] [--scenario N] [--run-id N] [--times START:STOP[:STEP]] [--product NAME] [--vars NAME[,NAME]] [--json]
uv run uju [--model MODEL_DIR] publish --out MODEL_ROOT [--check]
uv run uju cache <show|prune|clean|dir>
uv run uju doctor [--cache-dir CACHE_DIR] [--json]
uv run uju [-q|-v] <command>   # output level: for any command, before or after the subcommand
```

- `-q/--quiet` and `-v/--verbose`: global options that control the amount of output (like `-C`, before or
  after the subcommand). `-q` hides progress lines and the per-item `[ok]`, `[info]`, and `[skip]` lines,
  and still prints the closing `[done]` line and `[warning]`, `[error]`, and `[failed]`. Batch logs get
  shorter, but failures do not become silent. The answer of a command (the path of `cache dir`, the raw
  text of `config show`, the tables of `inspect` and `doctor`) and **`--json` documents and exit codes do
  not change.** Every `--json` document starts with `format_version` (now 1), which is raised when a key
  is removed or changes its meaning and not when one is added. `-v` prints more of the lines that are
  normally computed and discarded (the chosen cache entry, the memory budget of an explicit `-j`). Giving
  both is a usage error (exit code 2).

- `init`: creates a new model project in the standard layout. It is the command that **creates** the
  work folder, so it comes before `-C` and the work folder search. It also runs without an installation,
  as `uvx uju init my-model`. The folder name becomes the model package name. A folder name that is not
  an ASCII identifier, is a Python keyword (`class`), is the name of a module that can already be imported
  (`uju`, `pandas`, `json`), or is the name of an input or output folder (`data`, `build`, `out`) is
  refused with the reason.
- `config`: creates `uju.toml` (`init`), updates its structure while keeping the values (`migrate`),
  prints the resolved settings and their sources (`show`), or checks that the file matches the
  definitions (`check`; non-zero on a mismatch). `show --json` prints one document with `path`, `exists`,
  and `settings` (`"section.key"` → `value` and `source`: `file` or `default`). With `--raw`, the
  document has the raw file text as `text` in place of `settings`.
- `check`: checks the configuration file and the model contract (duplicates, unused and missing items,
  type suggestions) in one go. It also checks that the policy fields read by the closure of the recorded
  variables exist in the parquet files of `[run] policy_dir` (see "Checking model point fields" below).
  `--json` prints the same checks as one JSON document on stdout, with `passed`, `exit_code`, `model`, and
  the item list `items` (`name`, `status`, `message`, plus location fields). The exit code is the same,
  and the lines for people go to stderr. Common modeler mistakes are checked as items too. `[error]` gives
  exit code 1; `[info]` and `[warning]` give 0.
  - `run_inputs` `[error]`: for each missing one of `valuation_year`, `valuation_month`, and
    `projection_months` in `[run]`, the folders of `table_dirs`, `policy_dir` and the policy `*.parquet`
    files in it, and `[[run.vars]]`, one line says what to write where. A `check` right after `uju init`
    is not a pass but a to-do list (this is checked before the model is imported).
  - `return_types` `[error]`: a definition whose return type annotation is missing or unsupported
    (`-> list`). The supported forms are `int`, `float`, `bool`, `str`, `Annotated[Array[T], Shape(…)]`,
    and `Record` subclasses. This is checked before the analyzer is created.
  - `property_t` `[error]`: a free name `t` in a property body, which is a `NameError` at run time. Places
    in the body where `t` is bound (an assignment, an argument, a comprehension) are not counted.
  - `time_indices` `[error]`: a read of `t + k` where k is at least the time array length, and a constant
    index of at least the length. These surely exceed it ("Diagnosing time array indexes").
  - `horizon_dependency` `[error]`: a name in `[[run.vars]]` that is not in the model or is not a time
    method (a property, for example). The build stops with the same decision. Whether the body of a
    recorded variable reads an input directly and so becomes a host definition is decided by the compile
    plan of the build, so this item does not look at it; the build stops and says how to fix it.
  - `build_products` `[error]`: the model declares products, but `[build] products` is empty or names a
    product that the model does not have. The build stops before the analysis. For the empty case the
    message lists the candidates. When this item fails, the checks that run per product (`time_indices`,
    `policy_fields`, `product_files`, `table_reads`) are skipped.
  - `product_files` `[error]`: the product that the name of a policy file in `[run] policy_dir` maps to
    (`product_files` of the model contract) is not among the products to build (`[build] products`), or
    the file name is not in that mapping. In a run that whole file would stop. `uju run` also stops with
    the same message before it starts workers. A product to build without a policy file is `[info]`.
  - Some things stop at the moment the model is imported (`ModelContractError`, one `[failed]` line):
    shadowing a framework name, a public class attribute that is not a definition (`MAXR = 0.05`; put
    constants in `sizes.py` as module constants, and contract entries such as a `CALC_ORIGIN` with the
    name of a `ModelSpec` field into `uju_spec`), and dunders that the framework owns (`__init__` and
    others, `uju.frameworknames.FRAMEWORK_DUNDERS`).
- `format`: sorts the mixin variables and the entries of the standard files (`records.py`, `enums.py`,
  `sizes.py`) alphabetically. It changes files. `--check` only verifies and writes nothing. If files need
  sorting, it lists them and ends with exit code 1.
- `build`: analyzes the model and generates the copy, the run script, the C engine artifacts, and the
  index.
- `index`: builds **only the index**. It does not compile the engine and is therefore fast; consumers
  that need only the graph use it. `build` writes the same index.
- `run`: combines `[run]` with the arguments of this run and passes them to the generated `main.py` on
  stdin.
- `retry`: runs only the failed policies of an output folder again and repairs that folder. The model is
  chosen in the same order as for `run`, and the recorded variables are read from `shard.json` of that
  folder (see "Rerunning only the failed policies" below).
- `merge`: merges the output folders of split runs into one. `--json` prints one document after merging,
  with `inputs` (path, range, and number of failed policies per shard), the covered `policies` and
  `scenarios`, `failed_policy_count`, `out_dir`, `manifest`, and `exit_code` (3 for partial success, as
  for people). The list of failed policies is in `failed_policies` of `manifest`.
- `compare`: compares two output folders with **a tolerance rule per output** (the value gate; see
  "Comparing values" below). It opens neither the configuration nor the model. `--json` prints one
  document with the identity fields of the two shard records (`manifest`, `manifest_diff`) and, for each
  output, `rule`, `max_abs`, `max_rel`, `cells_outside`, `nan_mismatches`, and `worst` (the position of
  the largest difference).
- `export`: writes `by_policy`, `by_scenario`, and `by_month` of an output folder **as CSV or Excel**
  (see "Outputs as Excel or CSV" below). The extension of `--out FILE` selects the form (`.xlsx` is one
  workbook, `.csv` is one file per output). Only the outputs listed in the shard record are written, and
  the index (aggregation groups, `policy_id`, `scenario_id`, `month`) is written as columns. It opens
  neither the configuration nor the model.
- `data`: handles input data (the key declaration in "Reading tables" above). `convert` turns CSV or
  xlsx into parquet with the columns of `--keys` as the index and writes it to
  `--out TABLE_DIR/<stem>.parquet`. Without `--keys` the result is a table without keys (the form of a
  policy file). Values are read by the default rules of pandas. Numeric strings that were not read as
  numbers (`"1,000.0"`), values that lost their leading zeros (`007` read as 7) and words read as empty
  values (`NA`, `NULL`) are written as they were read and counted with `[warning]`. An existing file is
  not overwritten without `--force`. `show PATH` prints
  a table of the key levels, value columns, dtypes, number of rows, and number of duplicate keys of one
  parquet file (or a folder); `--json` gives a `files` list. Neither opens the configuration or the model.
- `inspect`: queries the model structure without running anything. **It works without a build.**
  `var` prints **one variable**: where it is defined (module:line, class, kind, return form, time
  direction, policy and scenario dependence, first docstring line); for a name split by `@case`, which
  definition applies for each product; the direct lists and the transitive closure sizes of its strong
  and weak dependencies and of its **reverse dependencies** (who reads it); and whether the current
  recorded variables (`--vars`, or `[[run.vars]]` if omitted) cause it to be computed. The graph has
  **the same edges** as the `graph.jsonl` that `uju index` writes (`uju.analysis.varinfo`). For a name
  that is not a model variable it prints close names and ends with exit code 1, and for a framework name
  (`uju.__all__`, a public member of `Uju`) it says that it is not a model variable. `--json` is one
  document with `definition`, `products`, `depends_on`, `used_by`, `closure`, and `computed`.
  `policy` **traces a failed policy with the interpreter** (`uju.run.policytrace`). For each global policy
  number (the number of `uju run --policies`, counted over the policy files joined in file name order; a
  comma-separated list), it prints the value of each recorded variable at the valuation date (time 0; the
  save times of `[[run.vars]]` are not used) or the first exception (kind, message, frames inside the
  model), exceptions of properties that only the engine computes, and the tables that were looked up
  (found or missing) with the lookups. A failure record (`failed_policies` in `shard.json`), the
  `policy_id=` of a worker log line, and the index of `by_policy` hold the row within one policy file
  instead: for a file other than the first, add the rows of the files before it. The first line of the
  output, `== policy N → FILE row R`, shows the row that is traced. `--run-id N` selects the run id to
  trace among `[run] run_ids`. The default is the first value, and a value that is not in the list is
  refused with the possible values and exit code 1. With `--times START:STOP[:STEP]`, **a table of monthly
  values** (rows = times, columns = variables) is printed below the values at the valuation date.
  `time = 0` is the valuation date, the range is 0-based and half-open like `--policies`, and its end is cut at
  `[run] projection_months`. The values come from the same function as the values at the valuation date
  (`--json` has `rows` per policy). The run inputs and the model are set by the configuration of the work
  folder that `-C` points to (`[run]`, `[model] path`) and are not overridden from the CLI. If there is
  any exception the exit code is 1, and `--json` prints a `policies` list with `values`, `errors`,
  `engine`, `engine_only_errors`, `tables`, and `lookups` per policy, and `exit_code`.
- `publish`: puts the model package **immutably** into `<__version__>/<package>/` under `--out` and
  leaves a `publish.json` with the fingerprint of each file (see "Publishing a model" below). **It does
  not build and does not read `uju.toml`.** The first run of that version compiles. If the same version
  folder already holds a publication, it stops, and there is no `--force`. To publish again, raise
  `__version__`.
- `cache`: shows (`show`) and cleans (`prune`, `clean`) the build cache and the table pool cache. `dir`
  writes only one line, the path of the chosen cache root, to stdout; scripts read it with
  `$(uju cache dir)`. `show` prints **which entry of the precedence list the cache root came from**,
  because a failure of this feature nearly always shows up as "it runs, but it stays slow". The engine
  artifact cache (`engine/`) is shown as well.
- `doctor`: checks in one go whether **this machine** is ready to run uju: the cache root, the headroom
  to MAX_PATH, the C compiler, and the automatic `-j` that memory allows (see "Is this machine ready"
  below). It opens neither the configuration nor the model, so it runs without a `uju.toml`.

**There are two inputs, and they are chosen separately.** The configuration belongs to the **work
folder** (the folder that has `uju.toml`), and every command finds the model in the same order.

- `-C/--directory WORK_DIR`: names the work folder directly. Without it, uju walks up from the current
  folder to find `uju.toml`. Relative paths in the configuration (`[run] table_dirs`, `[model] path`, and
  so on) are relative to this folder.
- `--model MODEL_DIR`: names the model folder (the folder that has the model package directly under it).
  It is relative to the current folder.
- The model order is `--model`, then `[model] path` in `uju.toml`, then the model package directly under
  the work folder (in the layout of `uju init`, the work folder is the model project). `run` puts
  `--build-dir` in front of these. `retry` does not accept `--build-dir`.
- `publish` and `format`, which handle the model **source**, do not look at `[model] path` and do not
  read `uju.toml`. `[model] path` is the model to run (usually an immutable published folder), while what
  you publish or change is the model project. They stop when given a published version folder (a folder
  that has `publish.json`).

Both options work before or after the subcommand (`uju -C mymodel build` = `uju build -C mymodel`), and
giving two different folders is a usage error (exit code 2).

```powershell
uv run uju check                                   # inside the model project: configuration and model in one folder
uv run uju -C runs\202609 run                      # configuration of the run folder, model from its [model] path
uv run uju -C runs\202609 --model my-model run     # the model under development with the same configuration
uv run uju --model my-model publish --out releases # the model only; uju.toml is not read
```

For a model that declares products (`products` of `uju_spec`), one of `--products` and `[build] products`
is required (without it `uju build` and `uju run` stop before the analysis). With several products,
separated by commas, one folder gets an artifact per product, and the product is chosen for each policy
file. The product of a policy file is set by its file name (`product_files` of the model contract).
`uju run` stops before starting workers if `[run] policy_dir` has a policy file of a product that is not
in the build.

The model package name is not passed in; it is detected in the model folder. For example, `uju check`
looks directly under the model folder found in the order above for the one package that exposes `Model`
and analyzes it.

**Viewing the graph in a browser is the job of another executable.** `ujuboard` has no configuration file
of its own; it reads the same `uju.toml` and opens the same model folder as `uju run` (`uv add ujuboard`).
uju starts no server, and uju does not know about the board. Both executables have `export`, but for
different things: `ujuboard export` writes variable values computed again with the interpreter, and
`uju export` writes the outputs of a `uju run`.

## The build folder

Everything in a build folder is **generated**. No file has to be prepared in advance, the folder is
created if it does not exist, and a rebuild overwrites the outputs of the same name. Run inputs are not
kept here.

```text
dist/main/
  build.done.json            completion marker; written last, after the build has written all outputs.
                             `uju run --build-dir` refuses a folder without it as a build that did not finish
  main.py                    the facts of the build (BUILD_INFO and literals) and the call of the engine runner
  engine/                    per product: the engine and the prep program (<product>-<digest>.so|dll and
                             <product>-prep-<digest>.so|dll), their C source when they were compiled
                             here and not copied from the cache, and the host layout (<product>.pickle)
  mymodel/                   copy of the model package
  index/                     descriptive outputs that the dashboard reads
    build.json               package name and product list: the single source for the naming rule
    <product>.graph.jsonl     graph nodes and strong and weak dependencies
    <product>.variables.jsonl source, location, variable kind, and detailed metadata
    records.jsonl            Record field information
    enums.jsonl              IntEnum member information
```

For a model that declares no products (no `products` in `uju_spec`), the artifact is named `model` and
the index files are `graph.jsonl` and `variables.jsonl` without a prefix.

`BUILD_INFO` at the top of `main.py` records the uju version and source fingerprint, the model package
with its version and fingerprint, the recorded variables, and the computation range (`calc_origin`,
`calc_end`, `calc_end_max`). It is the first place to look when you want to know under which conditions a
build was made. The computation range is kept because **the meaning of the outputs depends on it** (what
`time = 0` is).

**The run path does not open `index/`.** Neither `main.py` nor `uju run` nor `uju merge` has code that
reads these files; the consumer is the dashboard. So when you move a build folder to a batch server, one
folder shows what can be left behind. `graph.jsonl` is the lightweight graph for the dashboard,
`variables.jsonl` holds the source and the analysis details, and `records.jsonl` and `enums.jsonl` let
the UI and tools show the model structure without interpreting the Python package again. The package name
and the product list are in `build.json`, so consumers do not have to take file names apart.

**Engine artifacts are also kept under the cache root**
(`<cache root>/engine/<digest>.<so|dll>`, `uju.compiler.toolchain`). The digest comes from the C source,
the compile flags, and the compiler version. So when you change the recorded variables and change them
back, or build the same model into another build folder, the artifact is copied without compiling. A PC
that only runs reads the artifact and needs no compiler. A PC that runs from a model folder and builds on
a cache miss does need one.

## Is this machine ready (`uju doctor`)

```powershell
uv run uju doctor [--cache-dir CACHE_DIR] [--json]
```

The cause of "it runs, but it stays slow" or "it fails only on the node" is usually not the model but
**the state of the machine**. `uju doctor` checks it in one go: the python and uju versions (and the uju
source fingerprint), the versions of ziglang, which compiles the engine, and of numpy, which entry of the
precedence list the cache root came from and whether it is writable (including the table pool path),
whether the root would exceed Windows MAX_PATH, the automatic `-j` that the available memory allows, and
the free space on the volume of the cache root.

**It opens neither the configuration nor the model.** These are properties of the machine and must be
printed even without a `uju.toml`, which is why they are not part of `uju check`, where the configuration
is required. `--cache-dir` is at the top of the same precedence list as for `uju run` and `uju cache`, so
you can choose the cache root to check.

**It is a place to look, not a gate.** Only what makes the machine **surely** unable to work is an
`[error]` with exit code 1: a cache root that cannot be written to (nothing can be built), or an operating
system or a Python that the engine cannot be built for. Without a
compiler the PC cannot build but can still run a build folder, so that is a `[warning]`. Little memory or
a tight MAX_PATH margin are conditions that make things *slower*; they are reported with `[warning]` or
`[info]`, and the exit code is 0.

```text
[ok] python 3.12.12, C:\work\.venv\Scripts\python.exe
[ok] uju 0.40.0, source fingerprint 3f2a9c1e5b04d7a6
[ok] ziglang 0.16.0, numpy 2.4.4
[ok] Cache root: C:\uju\cache (UJU_CACHE_DIR), table pools C:\uju\cache\pools
[ok] Cache root length 12 characters; with 134 more characters inside an entry it stays within MAX_PATH (260)
[ok] 8 cores, 27.6 GiB available memory → the automatic -j is 8 (8 cores, 27.6 GiB available memory (~1.0 GiB per worker) → limited by cores)
[ok] Cache root volume free space 214.7 GB / 930.4 GB (C:\uju\cache)
[done] 7 checks: 7 ok, 0 info, 0 warning, 0 failed
```

`--json` prints the same as one JSON document on stdout, with `passed`, `exit_code`, the check list
`items` (`name`, `status`, `message`, plus location fields), and the collected `facts` (`python`, `uju`,
`uju_source_digest`, `ziglang`, `numpy`, `cache_root`, `cache_source`, `writable`, `table_pool_root`,
`cores`, `available_bytes`, `default_jobs`, `free_bytes`, and others). Scripts should select by the
**fixed name** of a check, not by the message text: `python`, `uju`, `compiler`, `cache_root`,
`cache_root_length`, `memory`, `disk`.

## Run configuration and results

**The one place for run inputs is `[run]` in the work folder `uju.toml`.**

**CLI arguments > `uju.toml [run]` > code defaults**

```toml
# <work folder>/uju.toml
[run]
valuation_year = 2026
valuation_month = 2
projection_months = 1200
table_dirs = ['data/scenarios', 'data/tables']
run_ids = [7]
policy_dir = 'data/policies'
```

```powershell
uv run uju run                                  # the model of [model] path, or else the model package directly under the work folder (fingerprint → cache)
uv run uju run --model \\server\models\1.2.0   # the model of that folder (fingerprint → cache)
uv run uju run --build-dir dist/main            # a folder made by uju build, as it is
```

The precedence for choosing the model is `--build-dir`, then `--model`, then `[model] path`, then the
model package directly under the work folder (the same detection as `uju check`; this is `uju run`
without arguments in a project made by `uju init`). The `Model:` line says which entry it came from. If
none of the four exists, uju says what to write and stops.

**Run inputs do not become a file.** `uju run` combines `[run]` with the arguments of this run into JSON
and passes it to `main.py` **on stdin**. Nothing is left in the build folder or in a temporary folder, so
a value meant only for this run (`--policies`, `--out`) cannot stay behind and become the default of the
next run. What a run covered is recorded on the output side, in `shard.json`.

To run a build folder on another machine, move `uju.toml` along with it and point to it with `-C`.

Relative paths in `[run]` are turned into absolute paths based on the work folder before they are passed
on. The `main.py` that receives them is a standalone script that does not know the work folder. `uju run`
starts `main.py` with the work folder as its cwd, and when `policy_dir` and `out_dir` are omitted, the
build folder being run is used.

Results are written under `out_dir`.

```text
out_dir/
  run.log                       log of the whole process
  retry.log                     log of that run, when uju retry repaired this folder
                                (retry.<run id>.log per run id when several run ids had failures)
  7/
    run.log                     log of run id 7
    *.by_policy.parquet
    *.by_scenario.parquet
    *.by_month.parquet
  shard.json                shard record of what this run covered (read by uju merge)
```

A run with `--jobs` has no `run.log` per run id. It keeps the log of each worker as
`worker-logs/<worker>.log` instead.

`tables_read` in `shard.json` lists the tables this run actually read (file name → content fingerprint).
A table folder can hold many tables of which the model reads only some, so at the end of a run one line
reports `N tables read / M tables in the table folders`. When split shards are merged, the lists are
merged into their union.

Both logs are written anew on every run. The result parquet files are updated by the same run, so no
logs pile up that describe old results.

### Outputs as Excel or CSV: `uju export OUT_DIR --out FILE`

Where no tool can open parquet, this writes the three outputs as Excel or CSV. The extension of `--out`
selects the form.

```powershell
uv run uju export out --out out/result.xlsx          # one workbook; sheets <run_id>.<policy file>.<output>
uv run uju export out --out out/csv/result.csv       # per output: result.<run_id>.<policy file>.<output>.csv
```

- **Only the outputs listed in the shard record (`shard.json`)** are written. An older parquet file left
  behind by an earlier run into the same `--out` is outside the record and is not read (the same
  principle as `uju compare`). If none of the listed files exists, nothing is written and the command
  stops.
- The index (aggregation group columns, `policy_id`, `scenario_id`, `month`) is written as columns. The
  `by_policy` row of a failed policy is empty, and the number of such rows is reported with `[info]`.
- There are no options to select a product or a range. Everything in the record is written. An existing
  file is not overwritten without `--force`.
- CSV is written as UTF-8 with a BOM, so Excel reads non-ASCII text directly. A sheet name outside the
  Excel rules (31 characters, none of `[]:*?/\`) is shortened and reported with `[info]`.

**Aggregation groups: `[run] group_by`.** `by_scenario` and `by_month` are one table per policy file.
When you name columns of the policy parquet, policies with the same value are added into one row (like
results per plan code). uju knows nothing about the column names, and with several columns each
combination of values is a group.

```toml
[run]
group_by = ["plan_code"]
```

The group values are then put in front of the index of the three parquet files: (columns…, `policy_id`)
for `by_policy`, and (columns…, `scenario_id` or `month`) for the others. You can read by group without
joining the policy file. The index of `by_policy` is `policy_id` (the policy number within that file)
even without groups, and the aggregated values do not change when no group is set. The group table is
built before `uju run` starts workers, by reading only those columns from all files of `policy_dir` (it
is global, so the row positions agree across split shards). uju computes the size of the aggregation
arrays per worker (number of groups × (number of scenarios × `by_scenario` cells + horizon × `by_month`
cells) × 8 bytes) and stops if it exceeds the available memory. A column that differs for every policy is
stopped by this gate; per-policy values are already in `by_policy`. Text values are folded to upper case,
and NaN is `None`. `uju check` checks the existence of the columns and the size by the same rule.

## Checking model point fields

`self.policy_field('name', default=value)` behaves as the default says when the policy parquet has no
such column.

| Default | Reading a missing field |
| :--- | :--- |
| a literal (`default=0`, `default=""`, `default=None`) | computes with that value |
| `default=float("nan")` | counts as no default. A policy that **actually reads** the field is recorded as failed with a `KeyError` that names the field |
| omitted | the same as above |

`float("nan")` is a form that generated models often use for a field without a default. If
a missing field were computed as NaN, a comparison such as `max(nan, …) != 0` would silently become true,
so it is not computed. A read inside a conditional branch fails only the policies that take that branch.
Data that never takes the branch, such as the policy files of another line of business, is computed even
without the field. The interpreter and the engine record the same policy as failed at the same place, and
the `detail` of the failure record (`failed_policies`) names the field. A read wrapped in `try/except`
(as some code does for a lookup) catches that exception and takes the value of the wrapping code
(NaN).

Before a run, the analyzer collects the fields read by the closure of the recorded variables together
with their defaults (including reads through a helper and `self.policy['X']` subscripts; for `@case`,
only the bodies of that product), and the build writes them into `main.py` as `POLICY_FIELDS`.
`uju check` compares them directly from the analyzer, and `uju run` from that literal, without importing
the model, with the parquet schema (metadata only) of `[run] policy_dir`. For each file, the missing
fields are reported with `[warning]` together with the attributes that read them, and the run continues.
One line corresponds to one outcome of reading a missing field. A field that is read with two different
defaults is counted on the failing side.

```text
[warning] 2 fields are not in policy file policies_ul.parquet (based on the closest product UL): effective_date (read by: effective_date), ceded_amount (read by: reinsurance_type); a read without a default (default=float('nan') or omitted) leaves a policy that actually reads the field as failed (24 columns in the file).
[warning] 1 field is not in policy file policies_ul.parquet (based on the closest product UL): plan_code (default 0, read by: plan_code); a policy that reads the field is computed with the default at the place of the read (24 columns in the file).
  → If a column name differs from the name the model reads, fix the policy file. If the data has no such field by design, list it in uju_spec = ModelSpec(optional_policy_fields=(…)) in the model to lower it to [info]. For a read without a default, policies that read the field still fail even when it is declared.
```

A field whose default is not known statically because the read goes through a helper is reported with a
third wording (`the field is computed with the default of that read, or is left as failed when the read
has none`). The `--json` item carries `on_read` (`fails`, `default`, `unknown`), `missing_fields` (field →
reading attributes), and `defaults` (field → how the default is written).

The set of fields is **per product**. Policy files come per product, and a run chooses the product for
each policy file and computes with the artifact of that product. A file is therefore correct when it has
all fields of **one** of the built products. For a file that has all fields of no product, the missing
fields of the closest product (the one with the fewest missing fields) are reported. Names are compared
by the lookup rule of `policy_field` itself (`uju.policyfields.has_policy_field`): case is ignored, and
the loader groups the columns `name(1)` and `name(2)` into one array field `name`, so a call site that
reads `name(i)` reads that field. A field that the data does not have by design is declared in the
**model contract**. It belongs in the model and not in the configuration for the same reason as the
computation range (which fields may be missing is a fact of the model, and `uju.toml` is not committed
to git).

```python
class Model(Uju):
    uju_spec = ModelSpec(optional_policy_fields=("bonus_rate", "rider_code"))   # reported only as [info] when missing
```

A read that builds the field name at run time (a concatenation of which only the stem is known, such as
`'fund_code(' + num_to_text(i, 0) + ')'`, or a name that comes from another attribute) is not known
statically, so it is only counted and reported with `[info]`. This check cannot report missing fields of
such reads. In the run they behave as their default says.

## Splitting and merging runs

This feature is for splitting a volume that exceeds the memory limit of one machine into shards, and for
running only the failed shards again. **It produces values on its own, without distribution, so it is in
the core.** It has no network dependency, and spreading work over several machines is the job of a
separate package on top of it.

```powershell
uv run uju run --policies 0:10000 --out out/a
uv run uju run --policies 10000:  --out out/b
uv run uju merge out/a out/b --out out/all
```

All ranges are **0-based and half-open, `[start, stop)`**, and an empty side is an open end.

- `--policies`: a range over the **global policy numbers obtained by concatenating the parquet files of
  `policy_dir` in file name order**. It cuts independently of file boundaries, so shards can be made the
  same size however the input is split into files.
- `--scenarios`: a range over `[0, num_scenarios)`.

The sum of the shards equals the full run because every aggregation is an addition and the denominator
of the divisions stays the global `num_scenarios`. When scenarios are split, the denominator is not
reduced; only the loop range becomes narrower. **Policy numbers and scenario numbers keep their absolute
values.** The model can read those numbers as values, so numbering each shard from 0 would change the
results. Only the positions in the result arrays are shifted per shard.

A run leaves the shard record `shard.json` in the output root. `uju merge` reads **only this file** to
decide what to merge and how. Before outputs are written, the previous record is deleted, and the record
is written last (the same for `uju merge --out`). A folder whose run died before the end has no record,
and merging stops.

- `by_scenario` and `by_month`: each shard holds partial sums, so they are all added. With aggregation
  groups, tables with the same multi-index are added, and shards whose group table in the record
  (`group_by`, `groups`) differs are not merged.
- `by_policy`: shards that cover the same policy range (split by scenario) are added, and shards with
  different policy ranges are concatenated in policy number order.

If the shards overlap or leave a gap in the full range, uju **does not merge and stops.** Merging with a
hole would silently make the numbers smaller. This is the most dangerous failure mode of split runs.

Each shard also records the content of its run inputs: the valuation year and month, the content
fingerprints of the table files, and the content fingerprints of the policy files the shard covered. If
only the failed shards are run again the next day and an assumption table or the valuation date changed
in between, uju does not merge and prints what differed. Run all shards again with the same inputs. The
table fingerprint does not include the folder path, so shards that opened the same tables under
different paths are merged.

A run that is not split also leaves a record covering the full range, so the merge rules have no
exception, and a merged result leaves a record too, so merging can be done in several stages.

A `by_policy` that was split only by policy is **exactly equal** to an unsplit run, because each row is
completed within one shard. `by_scenario` and `by_month`, which add across policies, are equal up to
floating-point rounding, because the order of addition differs.

### Comparing values: `uju compare A B`

This is the value gate that compares two output folders. The command decides for each output what counts
as equal, so the rule does not differ from person to person (`uju.run.compare`).

```powershell
uv run uju compare out/new out/ref              # the default rule of each output
uv run uju compare out/new out/ref --rtol 1e-9  # this tolerance for all three outputs
```

- `by_policy` must be **byte-identical** (the bits of the values, the positions of NaN, the index, and
  the dtypes). One policy row is a computation that is completed within one policy, so it is the same to
  the byte whether it ran from the cache or was repaired by a retry. In an output that was split by
  scenario and merged, a row is the sum of shards and differs by rounding (about 1e-13 relative with
  20,000 scenarios), so compare it with `--rtol`.
  The shard record does not say that an output was split by scenario and merged, so the default rule
  cannot tell this case. If all differing cells are within the relative tolerance, a line under the
  `[error]` line suggests `--rtol`.
- `by_scenario` and `by_month` use a **relative tolerance** of 1e-12. They are running sums, so two
  outputs of the same run that were split differently (`--jobs`, `--chunk-size`, `--policies`,
  `--scenarios`, a retry) differ by rounding, and the difference grows with the number of values added
  (policies × scenarios). Measured against a run in one piece, it was about 1e-15 to 1e-13 for thousands
  to hundreds of thousands of policies with one scenario, and about 1e-12 to 1e-10 with 20,000 scenarios
  (3 to 400 policies), which is outside the default rule. Compare such runs with a wider tolerance, for example
  `--rtol 1e-9`.
- `--rtol` and `--atol` switch all three outputs to that rule. The formula is that of numpy
  `assert_allclose` (`|A - B| <= atol + rtol × |B|`), and **B is the reference**. Cover aggregates whose
  sum is near 0 with `--atol`.
- If the index, the columns, or the number of rows differ, the outputs differ before any value is looked
  at, whatever the tolerance. NaN equals only NaN at the same position (the `by_policy` row of a failed
  policy).
- The identity fields of `shard.json` of the two folders (build, model, axes, parameters, ranges, number
  of failed policies) are **printed side by side but are not part of the verdict.** Comparing different
  builds is what this command is for. Differences that make it impossible to compare the same positions
  (policy or scenario range, number of scenarios, aggregation groups) stop the command before values are
  read.
- The exit code is 0 when everything is within the rule, and 1 when anything is outside it or cannot be
  compared (different range or width, missing file).

### The cores of one machine: `uju run --jobs N`

Within one machine, `uju run` does the splitting and merging above by itself.

```powershell
uv run uju run --jobs 8          # 8 workers take one shard at a time, compute, and merge at the end
uv run uju run --jobs            # without N: the smaller of the core count and what the available memory allows
uv run uju run --jobs 8 --chunk-size 4   # 4 policies per shard (default: workers × 12 shards)
```

- The range of the run is cut into small shards along **one axis**: the policy axis if there are at
  least as many policies as workers, and otherwise the scenario axis. Together with `--policies`, the
  split happens inside that range.
- Workers are **long-lived.** `main.py --worker` loads the model, the tables, and the engine once,
  receives shards one line at a time on stdin, and prints one result line per shard on stdout. The next
  shard is handed out as soon as a result arrives, so a slow worker just gets fewer shards and does not
  keep the others waiting. Once no shard is left to hand out, a shard that takes long on its own (twice
  the median of the finished shards) is also given to an idle worker; the first to finish is used and
  the other is terminated.
- Each shard is left as a complete run of its own in `out_dir/parts/<worker>/<shard>` (with its own
  `shard.json`). If all succeed, they are merged and then deleted (`--keep-parts` keeps them). If a
  worker dies, only that shard is lost and the others run to the end. uju then does not merge and keeps
  the shards, and prints two commands ready to paste: one that runs only the lost shards again, and
  `uju merge <out_dir>/parts --out <out_dir>` (`uju merge` accepts the `parts/` root as a whole). The
  rerun command includes the work folder of this run (`-C`), the `--model`, `--build-dir`,
  `--vars`, and `--cache-dir` that chose the target, and the range of the axis that was not split, so it
  computes the same shards wherever you paste it.
- Values have the properties of split runs. The tables of the split axis are bit-identical to a serial
  run, and the tables that add across it differ by rounding (shards are summed internally and then
  added in shard number order, so the same command twice is byte-identical, while changing `-j` or
  `--chunk-size` moves the shard boundaries and the rounding). The size of that difference and the
  tolerance to compare with are in "Comparing values".
- **Each worker carries the whole model, tables, and engine.** The engine state of one policy is
  proportional to the number of scenarios, and the automatic value computes this size from the
  `ENGINE_STATE` literal of the build. The real upper limit for N is not the cores but the available
  memory.
- Wall-clock time goes down with N, but total CPU time goes up, because the computations share memory
  bandwidth. When the gain flattens, it is better to use the remaining cores for another run id or
  another build.

The default target of `uju merge` is the full range. If the shards are meant to cover only part of it,
declare that with `--policies START:STOP` or `--scenarios START:STOP`. uju verifies that the shards cover
that range and writes the merge record for that range, so the result folder can itself be a shard of a
larger merge. `--jobs` uses the same rule internally when it splits below a user range.

### Rerunning only the failed policies: `uju retry OUT_DIR`

An exception in one policy does not kill the worker. The run skips that policy, records it in
`failed_policies` of `shard.json`, and continues. A record has `policy_id` (the row within the file),
`file`, `run_id`, `scenarios`, `error` (the kind and message of the exception; a failed table read names
the table), and `detail` (the definition, line, and time where it stopped). The tables the whole run read
are in `tables_read` of `shard.json`, and `uju inspect policy` shows the tables one policy asks for. A
failed policy is NaN in `by_policy` and is left out of the sums of `by_scenario` and `by_month`. If there
is even one failure, the exit code of `uju run` and `uju merge` is 3. `uju retry` runs **only those
policies** again after the cause is fixed (a corrected table, for example) and repairs the output folder
in its original path. Failed policies are scattered, so a `--policies` range cannot select them. The
target is an output folder and not a model, which is why this is a subcommand of its own and not an
option of `run`.

```powershell
uv run uju retry out/all                  # reruns only the failed_policies of out/all and repairs that folder
uv run uju retry out/all --out out/fixed  # leaves the target as it is and repairs a copy written there
```

- The build is found in the cache by the fingerprint of the model, the recorded variables, and the
  `[build]` settings (`--cache-dir` and `--no-build` mean the same as for `run`). The model is chosen in
  the same order as for `run` (`--model`, then `[model] path`, then the model package directly under the
  work folder). The recorded variables are read from `shard.json` of the folder to repair, not from
  `[[run.vars]]`.
- The retry has to reach the same build as the run that made the shard. If the model cannot be
  determined, or differs from the build and model in the record, uju stops before running. If the run
  that made the shard was given `--model`, give `retry` the same `--model`; otherwise make the work
  folder configuration the same as for that run (on a cluster: `uju -C <work folder> retry <shard folder>`).

- The record decides the targets. `failed_policies` is expanded into a list of rows per file and handed
  to the generated `main.py` as the run input `policy_rows`. Policy numbers stay the numbers within the
  file (they are not renumbered), so the result equals the full run even when the model reads the number
  as a value.
- The repair is applied to the **original output path**. The NaN rows of `by_policy` are replaced by
  values (nothing is added, so the result is byte-identical to a full run). The shares of those policies
  are added to `by_scenario` and `by_month` (with aggregation groups, only to the group entry of each
  policy; the order of addition differs, so these totals differ from a full run by rounding, as those of a
  split run do). The policies that succeeded are removed from the record, and those that failed again form
  the new record. The repaired files are collected first and then moved, with the record moved last, so if
  the process dies while moving, the next `uju retry` finishes the move before it starts.
- The run inputs come from `[run]` in `uju.toml` as usual. If they disagree with the record in the number
  of scenarios, the horizon, the axes, the parameters, the aggregation groups, the run ids, the list of
  policy files, the valuation date, the build, or the model, uju stops **before running**, by the same
  rules as `uju merge`. Values repaired with another build or another configuration are never mixed in.
  The contents of tables and policy files are not compared, because fixing the table or policy data that
  caused the failure and then computing again is what a retry is for.
- There are no shard or worker options (`--policies`, `--scenarios`, `--jobs`); a retry is one serial
  process. Failed policies usually number in the tens, so splitting costs more than computing. If there
  are thousands, there is one cause, and running the full range again is the right choice.
- The exit code is 0 when everything succeeded and 3 when policies failed again. A line
  `[done] Retried N: M succeeded, K failed again` and one line `FILE policy_id=N: DETAIL` for each policy
  that failed again are printed. A folder without failures is `[skip]`. The log of the retry run (elapsed
  time per policy, tracebacks of failures) is `retry.log`, or one `retry.<run id>.log` per run id when
  policies of several run ids were retried.
- The output of a retry is a **patch record** that carries `policy_rows`, which `uju merge` does not
  accept. The repaired folder is still a shard and is merged as it is, and you can also run `uju retry`
  on a merged folder (the failure list propagates through the merge).

## Publishing a model (`uju publish`)

The unit of deployment is **one model package folder**. The rest of the project root (`pyproject.toml`,
`uju.toml`, `data/`) belongs to the developer and the caller and does not come along. The package is
self-contained thanks to the contract: `Model` and its contract `uju_spec`, `records.py`, and `enums.py`
are all inside.

```powershell
uv run uju --model my-model publish --out \\server\models          # -> \\server\models\<version>\my_model\
uv run uju --model my-model publish --out \\server\models --check  # only the gates; writes nothing
```

- **The version is `__version__` in the package `__init__.py`.** Its form is free, but it must be usable
  as a folder name. Publishing does not change this value. Raise it, commit, and then publish, so that
  the deployed bytes equal the commit and can be traced back.
- **The three names that publishing writes are immutable.** If the version folder already has any of the
  package folder, `RELEASE.md`, and `publish.json`, publishing stops, and there is no `--force`. The
  version folder itself may already exist, and other files in it (a table folder, for example) are
  neither looked at nor touched. You can add the model to a version folder where tables were placed
  first. If a model package of another name is there, one version folder would hold two models, so
  publishing stops.
- The package is copied completely into a temporary folder in the publish root (`<version>.tmp-<pid>`),
  then the notes and the manifest are written, and last the package is put in place with `os.replace`.
  Another machine can never read a half-copied package, and a folder in which the package is visible
  always has the manifest. Of two simultaneous publications into the same version folder only one
  succeeds. On failure, only what this publication created is deleted. The copy uses the same exclusion
  rule as the build: `__pycache__` folders and `.pyc` files are left out of the copy.
- **Without release notes nothing is published.** The `## <version>` section is taken from `CHANGELOG.md`
  in the project root and written as `<version>/RELEASE.md`. The heading may have a description after the
  version (`## 1.2.0 (first release)`), and the section ends before the next `##` heading. A
  development version (`1.4.0.dev3`) without a section of its own uses the section of the planned
  version (`## 1.4.0`). `CHANGELOG.md` is outside the package, so editing it does not change the model
  fingerprint. `uju init` creates the file with a section for the first version, `0.1`.
- **`<version>/publish.json`** is the manifest. It holds the package name, the version, the sha256 of
  each file, the `model_digest` that combines these hashes, the sha256 of the notes, the uju that
  published, the time, and the git commit with its dirty state. It is outside the package, so it is not
  copied into build folders and is not part of the fingerprint. Dirty means uncommitted changes in the
  package folder or in `CHANGELOG.md`.
- The gates check `__version__`, the three names in the version folder, the release notes, the model
  import, duplicate attributes, and the names of the computation range. The table preflight belongs to
  the work folder and is not checked.
- **Publishing does not build and does not read the configuration.** It only puts the model source in
  place, so it behaves the same without a `uju.toml` or with a broken one. The keys of a build (products,
  run axes, number of scenarios, uju, platform) are set by the work folder and the machine that **run**
  the version, so nothing can be built in advance on the publishing machine.

The reading side is automatic. If the model folder has a manifest, `uju run` compares the file digests
and, on a mismatch, prints **which file** differs and stops. The first run of a combination (model, uju,
platform, products, run axes, number of scenarios) builds once (1 to 2 minutes), and later runs of the
same combination use the cache. If the model declares an output list, the whole list is built at once,
so changing the recorded variables within the list does not build again. Shards that differ only in the
scenario range do not build. For a job that several nodes share (ujucluster or another cluster submit
tool), the planning step builds once per job and the nodes share that build. `uju check` also treats the
manifest comparison as a gate. `BUILD_INFO` and `shard.json` carry `model_version` and `model_digest`, so
`uju merge` does not mix shards of different models, and an output folder alone tells which model made
it.

```text
\\server\models\
  1.2.0\
    publish.json         the manifest (written before the package)
    RELEASE.md           the section of that version from CHANGELOG.md
    my_model\            the package as it is (without __pycache__)
    tables\              entries that publishing does not touch (left as they are)
```

The work folder `uju.toml` points to the version folder: `[model] path = '\\server\models\1.2.0'`.

## Caches and changing inputs

A Python model object has two kinds of cache.

- The variable cache: `cached_property` values and the per-time results of methods.
- The table pool: the tables of `table_dirs` and the flat pool that the engine reads. It is rebuilt when
  the folder list changes.

When you change an input such as `policy`, `policy_id`, `scenario_id`, or `table_dirs`, not everything is
cleared. The downstream graph of `ModelAnalyzer` is used to clear only the variable caches that can be
affected. When a table path changes, the caches of the variables that read tables and of everything
downstream of them are cleared.

A built run reuses pre-allocated engine storage across the iteration over policies and scenarios, and
splits the time of computation and the lanes by the analyzed policy and scenario dependence. So do not
cache model attributes by hand or keep results in global arrays.

## The order for writing a model and diagnosing performance

1. Write the variables with explicit return types, following the `@property` or `(self, t)` rule.
2. Run `uv run uju check` first to find duplicates and problems with the standard files and types. What
   is missing is your to-do list.
3. Check the values for a small input with `Model.compute(variables=...)` or in the dashboard.
4. Set `[[run.vars]]` in `uju.toml` and run `uv run uju run`. It finds the model of the work folder in
   the cache by fingerprint and builds it if it is missing. Compare sample values with the Python
   reference path.
5. To look at a build folder directly, `uv run uju build` creates it in `build/default`. Look at the
   number of computed variables and of kernel and host definitions in the build log, and check in
   `index/*.graph.jsonl`, `index/*.variables.jsonl`, or the dashboard that only the upstream you expected
   is included. Run that folder as it is with `uv run uju run --build-dir build/default`.

If the speedup is smaller than expected, check the following.

- Whether a time method reads a policy field or a table directly and has become a host definition (the
  number of host definitions in the build log).
- Whether scenario dependence propagates more widely than necessary, so that more is computed inside the
  scenario loop.
- Whether the output variables pull in too wide an upstream closure.
- Whether return types and shapes are much larger than the actual values, so that data and time fields
  take a lot of memory.
- Whether anything is computed after the end of the policy. `calc_end` of `uju_spec` narrows the loop
  bound per policy.

## Public API

```python
from uju import (
    Uju,
    Array,
    ModelSpec,
    Record,
    Shape,
    at,
    carry_into,
    case,
    exact_int,
    lane_at,
    lane_axis,
    lane_put,
    num_to_text,
    policy_field,
    put,
    return_value,
    round_away,
    round_half_away,
    round_toward_zero,
    run_axis,
    text_array,
    text_at,
    text_left,
    text_length,
    text_mid,
    text_right,
    text_to_num,
)
```

The library modules `uju.finance`, `uju.life`, `uju.stats`, `uju.dates` and `uju.linalg` are public too. Their
functions are imported from the module, not from `uju`.

`set_lane_axis` and `set_axes`, which set the widths, are not top-level public names. They are not for
the model: the runner (`uju.run.runner`) and the board import them from `uju.lanes` and `uju.axes` and
call them with the values of `[run] num_scenarios` and `[run.axes]` before importing the model.

To trace the implementation further, read the modules in this order to follow the whole flow:
`ModelAnalyzer` in `uju.analysis.analyzer`, `uju.ir.parse` (definitions into the IR), `uju.compiler.plan`
(the compile plan), `uju.run.runner` (the runner), `Uju` in `uju.core`, and `UjuMeta` in `uju.meta`. The
settings are defined in `OPTIONS` of `uju.config`, and the syntax of the computation range is in
`uju.timeaxis`.
