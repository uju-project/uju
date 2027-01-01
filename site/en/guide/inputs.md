# Tables and inputs

A run reads four kinds of input: policies, tables, scenario tables and run settings. All of them are
parquet files or entries in `uju.toml`. This page shows how each is laid out and how a model reads it.

## Policies

Policies are parquet files in `[run] policy_dir`, one row per policy. A policy file has no key columns.

```python
import pandas as pd

pd.DataFrame(
    {
        "issue_age": [30, 45, 60],
        "face_amount": [100_000.0, 200_000.0, 50_000.0],
        "premium": [1000.0, 5000.0, 2500.0],
        "plan": ["a", "b", "a"],
    }
).to_parquet("data/policies/policies.parquet")
```

- The model reads a column with a `policy_field` declaration or `self.policy_field(name, default=...)`.
- Numbers are read as 64-bit floats whatever their type in the file; an `int` declaration checks that the
  value is a whole number. Text is folded to upper case. Store identifiers such as policy numbers as text.
- An empty value (null or NaN) reads as 0, or as empty text in a text column. A column that holds no
  value and has no type in the file (a pandas column of `None`) follows the read: 0 for a `float`, `int`
  or `bool` declaration or a numeric `default=`, empty text otherwise. A `default=` is used only when
  the column is missing, so check for empty values before the run if 0 is not what they mean.
- Column names ignore case. Columns `fund(1)`, `fund(2)`, ... are read together as one array field
  `fund`. The number in the parentheses is the index of the element, so the array is one longer than the
  largest number, and an element without a column, here `fund[0]`, is 0. The columns of one array field
  are all numbers or all text; a run stops on a field that holds both.
- A run numbers policies across all files of the folder, in file name order. `uju run --policies
  0:10000` takes the first ten thousand of that numbering, whatever the file boundaries.
- Before a run, uju compares the fields the model reads with the columns of each file and warns about
  missing ones.

## Tables

A table is a parquet file whose **index holds the key columns**. The rest are value columns.

```python
frame = pd.DataFrame({"age": [20, 21, 22], "qx": [0.0005, 0.00055, 0.0006]})
frame.set_index("age").to_parquet("data/tables/mortality.parquet")
```

A file written without an index (the default `RangeIndex`) has no keys and cannot be looked up by key.
`uju data convert` does the same from CSV or Excel:

```console
uv run uju data convert rates.csv --out data/tables --keys plan,sex
uv run uju data show data/tables/rates.parquet
```

`uju data show` prints the key levels, value columns, types, row count and number of duplicate keys.

### Reading a table

```python
qx = self.table_lookup("mortality", self.issue_age, "qx")
rate = self.table_lookup("rates", self.plan, self.sex)          # first value column
name = self.table_lookup_text("plans", self.plan, "name", default="")
last = self.table_cell("curve", self.table_row_count("curve"), "rate")
```

- Give the keys in the order of the key levels. One more argument names the value column; without it
  the first value column is read.
- Table names, key values and column names ignore case.
- If several rows have the same key, the first row is read. A blank cell reads as 0.
- A lookup that finds nothing stops the policy with an error that names the table and the keys. Pass
  `default=` only where a missing row is expected.
- `table_cell` reads by row number, counting from 1. Row 0 is the last row, and negative numbers count
  back from it.

### Where tables are found

`[run] table_dirs` is a list of folders. A table name is looked up in them in order, so a table in an
earlier folder hides one of the same name in a later folder, also when the two file names differ only in
case. This is how a run overrides a few tables of a shared folder:

```toml
[run]
table_dirs = ['data/override', '\\server\tables\2026-12']
```

Inside one folder, two files whose names differ only in case are the same table name. A folder that holds
such a pair stops the run with an error that names both files; keep one of them.

uju packs the tables into a pool that is cached by a hash of the files. Changing a table and saving it
makes the next run pack the pool again. `shard.json` of each result lists the tables the run actually
read, with a hash of each.

## The global table

Settings that change per run, such as an expense rate or a flag, can live in one table with one row per
setting and one column per run id.

| name (index) | run_1 | run_2 |
| --- | --- | --- |
| expense_rate | 0.012 | 0.015 |
| lapse_shock | 1.0 | 1.5 |

```python
    @property
    def expense_rate(self) -> float:
        return self.global_value("expense_rate", default=0.0)
```

The table is `run_settings` unless `[run] global_table_name` names another, and the column is `run_{id}`
unless the model sets `ModelSpec(run_column=...)`. The type of the default decides the type of the value.

## Run parameters

A run parameter is a scalar that the person running the model sets in `uju.toml` without changing the
model.

```python
    @property
    def year_end_month(self) -> int:
        return self.run_param("year_end_month", 12)
```

```toml
[run.params]
year_end_month = 6
```

The call is the declaration: the name and the default must be literals, and the default decides the type.
A name in `[run.params]` that the model does not declare stops the run. Changing a value does not build
again.

## Scenario tables

A scenario table holds a value per scenario and month. The **first key level is the scenario number**, an
integer, and the **columns are consecutive months** written as `YYYYMM`.

| scenario | currency | 202612 | 202701 | 202702 | ... |
| --- | --- | --- | --- | --- | --- |
| 1 | usd | 0.031 | 0.032 | 0.030 | ... |
| 2 | usd | 0.028 | 0.027 | 0.029 | ... |
| ... | | | | | |

```python
rows = []
for s in range(1, 1001):
    rows.append({"scenario": s, "currency": "usd", **{m: rate(s, m) for m in months}})
pd.DataFrame(rows).set_index(["scenario", "currency"]).to_parquet("data/scenarios/short_rates.parquet")
```

Scenario `s` of a run (`self.scenario_id`, from 0) is the `s`-th value of the first key level. The name
of that level is not looked at.

There are two ways to read it.

- **`grid_ref` and `grid_cell`** read one cell per scenario and month. A property makes a reference to
  the rows once per policy, and the time method reads through it. The table is not copied. The file must
  hold one row per scenario for each combination of the other keys, and within a combination the rows must
  be in ascending scenario order, the same number of rows apart for every combination. A file sorted by
  the scenario and then the other keys, or by the other keys and then the scenario, is laid out that way.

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

- **`scenario_column`** returns the values of all scenarios at one month, as an array over the scenario
  axis. The last two arguments are the year and the month (`scenario_column_date` takes them as one
  `YYYYMM` number).

    ```python
    @property
    def first_rates(self) -> Annotated[Array[float], Shape(sizes.SCENARIO_LANES)]:
        out = return_value()
        out[:] = self.scenario_column("short_rates", "usd", self.valuation_year, self.valuation_month)
        return out
    ```

A table with exactly as many keys as you pass has no scenario axis: every scenario reads the same row.
For such a table, pass `0` as the scenario number to `grid_cell`, so the reading definition does not
become scenario-dependent. For a table with a scenario axis, the scenario number counts from 0 like
`self.scenario_id`; it is not the value written in the first key level. A number outside the scenarios of
the table stops the policy.

### The number of scenarios

`[run] num_scenarios` is the number of scenarios a run computes. A table with more scenarios is read for
the first ones only. A table with fewer fails only the policies that actually read it; tables for
different purposes can share a folder. Before the run, `uju check` and `uju run` warn about each table
that is too short.

The number of scenarios is part of the build, so a new number builds once. To run only some scenarios,
keep `num_scenarios` and give a range: `uju run --scenarios 0:100`. Such a run is one piece of the full
run: `by_policy` and `by_month` are still divided by `num_scenarios`, so they are not averages over the
scenarios that ran. For averages over fewer scenarios, set `num_scenarios` to that number.

## Results are averages and sums

With several scenarios, the three result files combine them like this:

| File | One row per | Holds |
| --- | --- | --- |
| `*.by_policy.parquet` | policy | each recorded value, averaged over scenarios |
| `*.by_scenario.parquet` | scenario | each recorded value, summed over policies |
| `*.by_month.parquet` | month | each recorded time series, summed over policies and averaged over scenarios |

See [Running and results](running.md).
