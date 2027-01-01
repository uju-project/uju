# Quickstart

This page runs a small term life model from start to finish. It takes about a minute.

## Get the example

The example is in the repository under `examples/term-life`.

```console
git clone https://github.com/uju-project/uju uju
cd uju/examples/term-life
uv sync
```

The folder holds five things.

| File | What it is |
| --- | --- |
| `term_life/__init__.py` | The model: one class, eleven definitions. |
| `uju.toml` | Settings: valuation date, where the inputs are, what to save. |
| `make_data.py` | Writes the sample inputs. |
| `pyproject.toml` | The project's dependencies. |
| `README.md` | A short guide to the example. |

## Make the inputs

```console
uv run python make_data.py
```

This writes two parquet files.

- `data/tables/mortality.parquet` is a table. Its index is the key column `age` and it has one
  value column, `qx`.
- `data/policies/policies.parquet` holds three policies, one row each, with the columns `age`,
  `term_months`, `face_amount` and `premium`.

## Read the model

```python
class Model(Uju):
    @property
    def age(self) -> int:
        return int(self.policy_field("age", default=0))

    @property
    def qx_m(self) -> float:
        annual = self.table_lookup("mortality", self.age, "qx")
        return 1.0 - (1.0 - annual) ** (1.0 / 12.0)

    def in_force(self, t: int) -> float:
        if t == 0:
            return 1.0
        if t >= self.term_months:
            return 0.0
        return self.in_force(t - 1) * (1.0 - self.qx_m)

    def reserve(self, t: int) -> float:
        if t >= self.projection_months - 1:
            return self.net_cash_flow(t)
        return self.net_cash_flow(t) + self.reserve(t + 1) * self.discount_m
```

- A `@property` is a value that does not depend on time. `age` reads a column of the policy, and
  `qx_m` looks up a table.
- A method of `t` is a value for each month, where `t = 0` is the valuation date.
- `in_force` reads its own past, `t - 1`. `reserve` reads its own future, `t + 1`. You do not say
  which way to loop: uju sees it in the source.

## Check

```console
uv run uju check
```

`uju check` analyzes the model and the settings without running anything. It tells you about
duplicate definitions, inputs that are missing and settings that do not fit the model.

## Run

```console
uv run uju run
```

The first run compiles the model, which takes a few seconds. Later runs reuse the compiled engine
until the model changes. Results go to `out/`.

```python
import pandas as pd

print(pd.read_parquet("out/1/policies.by_policy.parquet")[["reserve"]])
```

| File | One row per | Holds |
| --- | --- | --- |
| `policies.by_policy.parquet` | policy | each saved value, averaged over scenarios |
| `policies.by_scenario.parquet` | scenario | each saved value, summed over policies |
| `policies.by_month.parquet` | month | the time series of each saved variable, averaged over scenarios and summed over policies |

What gets saved is the `[[run.vars]]` list in `uju.toml`.

```toml
[[run.vars]]
name = "reserve"
time = 0

[[run.vars]]
name = "net_cash_flow"
range = { start = 0, end = 228, step = 12 }
```

## Look inside one policy

```console
uv run uju inspect policy 0
```

`uju inspect policy` computes one policy in plain Python, without the compiled engine, and prints
the value of each recorded variable at the valuation date (time 0) and the tables it read. For another
month, such as a variable recorded at `time = 12`, add `--times 12:13`. Use it when a number looks wrong.

## Next

- [Writing a model](guide/model.md) covers properties, time methods, tables, scenarios and products.
- [How uju works](how-it-works.md) and [Why it is fast](performance.md) explain what happens to the class.
- [Functions](reference/functions.md) lists everything a definition can call.
- [ujuboard](ujuboard.md) shows the same model in the browser.
