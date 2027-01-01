# Checking and debugging

uju gives you four ways to look at a model before and after it runs: `uju check` reads it without
running, `uju inspect` looks at one variable or one policy, `Model.compute` runs it from Python, and
[ujuboard](../ujuboard.md) shows all of it in the browser.

## `uju check`: before anything runs

```console
uv run uju check
```

`uju check` reads `uju.toml` and the model source and reports what would go wrong, without building or
running. Each item is `[ok]`, `[info]`, `[warning]` or `[error]`; any error gives exit code 1. Right after
`uju init` its errors are your to-do list.

| Item | What it catches |
| --- | --- |
| settings | entries that are missing, misspelled or of the wrong type in `uju.toml` |
| run inputs | missing valuation date or horizon, table and policy folders that do not exist, no `[[run.vars]]` |
| return types | a definition without a return type, or with one that is not supported |
| duplicates | the same name defined twice, in one class or across mixins |
| time indexes | a read such as `self.x(t + k)` or `self.x(k)` that is outside the time axis for every policy |
| a stray `t` | a property that uses `t`, which would be a `NameError` |
| recorded variables | a name in `[[run.vars]]` that is not a time method of the model |
| products | a model with products but none chosen in `[build] products` |
| policy fields | fields the model reads that the policy files do not have |
| tables | tables the model reads by name that are missing, or whose keys do not match the call |
| scenario tables | scenario tables with fewer scenarios than `num_scenarios` |

`uju check --json` writes the same as one JSON document, for scripts.

Some mistakes stop the model before `check` can look at it, when the class is created: a public class
attribute that is not a definition, a name that the framework reserves, or a `@case` without a product.
Those print one `[failed]` line that says what to change.

## `uju inspect var`: one variable

```console
uv run uju inspect var reserve
```

It prints where `reserve` is defined, its return form, its time direction, whether it depends on the
policy and the scenario, what it reads, what reads it, and the size of its closure. No build is needed.
For a misspelled name it suggests close ones.

## `uju inspect policy`: one policy, step by step {#inspect-policy}

```console
uv run uju inspect policy 12 --times 0:24
uv run uju inspect policy 12,345 --scenario 3
```

It computes the policies on the Python path and prints the value of each recorded variable at the
valuation date (time 0), a table of monthly values with `--times`, every table lookup with whether it was
found, and the first exception with the frames in your model. The save times of `[[run.vars]]` are not
used: for a variable recorded at `time = 36`, pass `--times 36:37` to see that month. Use it first when a
run reports a failed policy or a number looks wrong.

The number is the position of the policy over all files of the policy folder joined in file name order,
from 0, as in `uju run --policies`. A failure record, a log line (`policy_id=`) and the index of
`by_policy` give the row within one file instead. The two agree for the first file; for a later file add
the rows of the files before it. The first line of the output, `== policy 4 → b.parquet row 1`, shows
which row is traced.

## `Model.compute`: from Python

```python
from my_model import Model

model = Model(
    valuation_year=2026,
    valuation_month=12,
    projection_months=240,
    table_dirs=["data/tables"],
    policy_filepath="data/policies/policies.parquet",
)
model.policy_id = 0
result = model.compute(["reserve"])
print(result.reserve[:12])
```

`compute` computes the variables you name and what they need, with the same interpreter as `uju inspect
policy`, and returns a NumPy record. You can set a breakpoint in a definition and step through it.
Changing `policy_id`, `scenario_id` or `table_dirs` clears only the cached values that depend on it.

## `uju doctor`: the machine

```console
uv run uju doctor
```

When a model runs but stays slow, or fails only on one machine, the cause is often the machine: a cache
folder that cannot be written to, a path too long for Windows, a missing compiler, little memory or disk.
`uju doctor` checks those without a model or settings file.

## Messages you will meet

| Message | What to do |
| --- | --- |
| `Choose [build] products (candidates: ...)` | The model declares products. Name the ones to build in `[build] products`. |
| `Recorded variable X is a definition computed by the host, so the engine cannot aggregate it` | `X` reads a table or policy field directly, handles text, has a `try`, or calls `calendar.monthrange`. Move that part to a property and let `X` read the property. The line under the message says which. |
| `the time of x() is outside the time axis` | A read such as `x(t + 1)` in the last month of the time axis, or `x(n)` with `n` at or past its length. Add a guard. |
| `lookup failed keys=(...)` | A table has no row for those keys. Fix the table, or pass `default=` if a missing row is expected. |
| `N fields are not in policy file ...` | The policy file lacks columns the model reads. Fix the file, or list the fields in `ModelSpec(optional_policy_fields=...)` if they are absent by design. |
| `outside the output list: X` | `X` is not in `ModelSpec(outputs=...)`, so uju builds once for the list plus `X`. Add `X` to the list to avoid it. |

The build also stops on a definition that uses a form it cannot compile. The message names the
definition, the line, the form and the reason; [Model grammar](../reference/grammar.md) lists what is
accepted.
