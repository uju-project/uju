# How uju works

uju turns a Python class into a program. This page follows a model from its source to a finished run:
what uju reads, what it decides, and what it compiles. [Why it is fast](performance.md) explains what
the compiled program does to be quick.

## A model is a class

A model is a Python package that exposes a class named `Model`, derived from `Uju`. Each variable of the
model is one definition in that class.

| You write | It means |
| --- | --- |
| `@property def x(self) -> float` | A value that does not depend on time. Computed once per policy (and per scenario, if it depends on the scenario). |
| `def x(self, t: int) -> float` | A value for each month `t`. `t = 0` is the valuation date. |

A definition reads other definitions as `self.x` or `self.x(t)`. That is the whole interface: there are
no registration calls, no lists of formulas, and no calculation order to keep up to date.

## From source to a run

```text
model source ──▶ analysis ──▶ selection ──▶ plan ──▶ C source ──▶ engine ──▶ run
 (Python class)   (graph)     (closure)    (layers,   (one function  (compiled   (policies ×
                                            loops,     per            shared      scenarios ×
                                            tiers)     definition)    library)    run ids)
```

1. **The class is created.** A metaclass turns each `@property` into a cached property and wraps each
   time method in a per-time cache. This is what you get when you use the model as a plain Python object.
2. **The source is analyzed.** uju reads the source of every definition, without running it, and
   collects what it refers to: `self.x`, `self.x(t)`, `self.x(t - 1)`, `self.x(t + 1)`, table reads,
   policy fields, scenario reads. Those references are the edges of the dependency graph.
3. **Only what is needed is selected.** Starting from the outputs you asked for, uju walks the graph
   upstream and keeps only the definitions those outputs need. Everything else is left out of the
   program.
4. **The order is planned.** From the time references uju decides which definitions run forward in time,
   which run backward, and which must finish before others can start (layers below).
5. **The definitions are compiled.** Each selected definition is read into a typed intermediate form and
   written out as one C function. The C compiler that ships with uju (the clang of zig, installed as the
   `ziglang` package) compiles them into a shared library: the engine.
6. **The engine runs.** A small generated script loads the policies, the tables, and the engine, loops
   over policies, scenarios and run ids, adds up the results, and writes parquet files.

The engine is cached. The next run of the same model with the same layout skips steps 2 to 5.

## Dependencies

The analyzer sorts every `self` reference into one of two kinds.

| In the model | Kind | Meaning |
| --- | --- | --- |
| `self.x`, `self.x(t)` | strong | `x` at the same time must be computed first. |
| `self.x(t - 1)`, `self.x(t + 1)` | weak, with a time offset | `x` is needed, and the offset decides the direction of the loop. |
| `self.x(0)`, `self.x(self.term_months - 1)` | weak | `x` is needed at a time the loop may not have reached yet. |

Strong dependencies give the order within one time step. A cycle of strong dependencies (`a` reads `b`
and `b` reads `a` at the same `t`) cannot be ordered, and `uju check` reports it. Weak dependencies are
not cycles: `in_force(t)` reading `in_force(t - 1)` is ordinary recursion.

## Time direction

A time method is computed in the direction its own references demand.

- Reading its own past, `self.x(t - 1)`, makes it **forward**: it runs from `t = 0` upward.
- Reading its own future, `self.x(t + 1)`, makes it **backward**: it runs from the last month downward.
- A method that reads a backward method at the same time is backward too.
- Reading both its own past and its own future is an error, because in either direction one of the two
  would not be filled yet.

An index does not have to be `t ± 1`. For forms such as `12 * (t // 12 + 1)`, `max(t, 5)` or a loop
variable `for s in range(t + 1, n)`, uju works out the possible range of `index - t`. If the index is
always later than `t`, the read is backward; if always earlier, forward. If the sign cannot be decided,
`uju check` reports it.

## Layers

Sometimes a value at one time needs another variable at a time that its loop has not reached yet: a
property that reads `self.x(0)`, or a forward method that reads a backward one. uju then splits the
computation into layers, so that the loop that produces the value finishes first.

```text
layer 0 properties → layer 0 forward loop → layer 0 backward loop
layer 1 properties → layer 1 forward loop → layer 1 backward loop
...
```

You never write the layers. They follow from the references, and the build log prints them. If two
definitions wait for each other so that no layer order exists, the build names the pair and stops.

## What depends on the policy and the scenario

uju also works out, for every definition, whether its value can change with the policy and with the
scenario. A definition that reads `self.scenario_id` or a scenario table depends on the scenario, and so
does every definition that reads it, directly or through others. This dependence decides where each
definition is computed.

| Tier | What | Computed |
| --- | --- | --- |
| Host definitions | Reads of inputs (policy fields, tables, global values), text functions, `calendar.monthrange`, `try` | Once per policy, by a C program built next to the engine. |
| Policy constants | The rest of what does not depend on the scenario | Once per policy, by the engine, as plain numbers. |
| Lanes | What depends on the scenario | By the engine, for a batch of scenarios at once, as vectors. |

So a value that is the same for every scenario is computed once, not once per scenario. The build log
prints how many definitions landed in each tier.

## Two ways to compute

The same class can be computed in two ways, and the two are tested against each other.

- **The engine** is what `uju run` uses. It is compiled and fast, and it computes every policy and
  scenario.
- **The Python path** computes one policy by interpreting the definitions. `uju inspect policy`,
  `Model.compute` and ujuboard use it. It is slow, it needs no build, and an exception points to the
  line in your model.

Two runs of the same build on the same machine give byte-identical results; between operating systems
the last bit of some values can differ (see [Performance](performance.md)). The engine and the Python
path use two implementations of the real power, `exp` and `log`, which can differ in the last bit. Most
values are bit-identical and the others agree to about 1e-15 relative; a value that is a small difference
of two larger numbers can differ by more in relative terms.

The two can differ in how a division by zero shows. The engine fails the policy on an integer division by
zero and computes a real one as inf or NaN. The Python path follows Python and NumPy: dividing by a
Python number that is zero raises `ZeroDivisionError`, and dividing by a NumPy number that is zero, such
as a policy field, gives a value with a `RuntimeWarning`: inf or NaN for real numbers, and 0 for integer
`//` and `%`. So a policy that failed in a run can show values in `uju inspect policy`, and one that a
run computed as inf can stop there. [`math` functions](reference/functions.md#python-built-ins-and-modules)
outside their domain differ in the same way. The outputs of a run always follow the engine.

The two also end at different times when the projection horizon is short. A run stops at the valuation
date + `projection_months`; the Python path computes each policy to its `calc_end`. When the model sets
`calc_end_max` and `projection_months` is shorter than the remaining term of a policy, a backward
(present value) variable holds the value up to the horizon in a run and the value to maturity on the
Python path. `uju run` prints an `[info]` line when this applies; `uju inspect policy` and ujuboard do
not. To compare the two, set `projection_months` to at least `calc_end_max`.

One case is not cut in a run either. A [layer](#layers) that a later layer reads at a time that can lie
past the horizon, as in `self.x(self.term_months - 1)`, is computed to `calc_end`, because a zero there
would be a wrong value. A backward variable in that layer then holds the value to maturity. Which layers
those are depends on the recorded variables, so the same variable can hold either value in two runs that
record different variables.

The engine takes a time written with `t`, an integer, or the `calc_origin` property (minus an integer) to
be inside the horizon, so such a read does not extend the layer. An integer at or past the valuation date
+ `projection_months` is outside it all the same, and the run reads 0 there without an error:
`self.x(10)` with `projection_months = 6`, for a policy valued four months or less after its start.
A time after `t` is outside it in the last months before the horizon: `self.x(t + 3)` reads 0 in the last
three. The engine goes by the name `t`, in a property too, where `t` is only a local name:
`sum(self.x(t) for t in range(self.term_months))` in a property adds up to the horizon, and the same sum
written with `k` adds up to `calc_end`. The layers that a layer computed to `calc_end` reads are not
extended either, so where it reads an earlier layer at `t`, its values past the horizon come from zeros.

`uju check` lists a recorded variable that reads a time after `t` or reads `self.projection_months` as
horizon-dependent, like a backward one, and lists the other cases as possibly horizon-dependent.

Both count a bool as 0 or 1 where it is used as a number, so `(self.a > 0) + (self.b > 0)` is 2 when both
hold. Reading a definition straight from a model object, as in `model.count`, is neither of the two: it
runs the body as plain Python, where two comparisons of policy fields are NumPy bools that add up to 1
and cannot be subtracted, and where `np.array(["A", "B"])` cuts a longer text written into it later. Use
`Model.compute` to get the values a run gives.

## Builds and the cache

A build is identified by a fingerprint of everything that changes the program: the model source, the uju
version, the platform, the products, the recorded variables, the run axes, and the number of scenarios.
`uju run` looks the fingerprint up in the cache and builds only on a miss, which takes a few seconds for
a small model and a minute or two for a large one.

- If the model declares an output list (`ModelSpec(outputs=...)`), one build computes all of them, and
  choosing which of them to record does not compile again.
- Changing only the times at which a variable is recorded does not compile again.
- Running a different range of policies or scenarios does not build again.
- The compiled library is also kept by a digest of its C source, so building the same model into another
  folder copies it instead of compiling.

## Running at scale

`uju run --jobs N` splits a run over the cores of one machine. `uju run --policies` and `--scenarios`
cut a run into pieces that you can run anywhere, and `uju merge` adds them back together; every result
is a sum, so the pieces add up to the full run. Split by policy, per-policy results are the same bit for
bit, and totals across policies differ by rounding because the order of addition changes.
[ujucluster](ujucluster.md) does the splitting across machines for you. See
[Running and results](guide/running.md).
